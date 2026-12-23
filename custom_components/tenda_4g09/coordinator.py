"""Data coordinator for Tenda 4G09."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import threading
from typing import TypeVar

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
import homeassistant.util.dt as dt_util

from tenda_4g09 import *

from .const import DOMAIN
from .telnet import read_serving_cell

_LOGGER = logging.getLogger(__name__)

_T = TypeVar("_T")


@dataclass(frozen=True)
class TendaData:
    """Data returned by the Tenda 4G09 router."""

    status: RouterStatus
    data_limit: DataLimitSetting
    wan_connected: bool
    online_clients: list[OnlineClient]
    serving_cell_info: LTEServingCell | None


class TendaCoordinator(DataUpdateCoordinator[TendaData]):
    """Coordinator for Tenda 4G09."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: Tenda4G09,
        update_interval: int,
    ) -> None:
        """Initialize coordinator."""

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval),
        )

        self.client = client
        self._client_lock = threading.Lock()
        self._last_reconnect: datetime | None = None
        self._reconnect_cooldown = timedelta(minutes=5)

    def _should_reconnect(self) -> bool:
        """Return whether an automatic reconnect should be attempted."""
        if self._last_reconnect is None:
            return True

        return (dt_util.utcnow() - self._last_reconnect) >= self._reconnect_cooldown

    async def _async_update_data(self) -> TendaData:
        """Fetch data from the router."""
        try:
            return await self.hass.async_add_executor_job(self._get_data)
        except Exception as err:
            raise UpdateFailed(f"Error communicating with Tenda 4G09: {err}") from err

    def _reset_session(self) -> None:
        """Forget the current session, so the next request logs in again."""

        self.client.auth.logged_out()
        self.client._session.cookies.clear()
        self.client._session.close()

    def _run_with_session(self, func: Callable[[], _T]) -> _T:
        """Run func while logged in, retrying once with a new session."""

        with self._client_lock:
            had_session = self.client.logged_in

            try:
                if not had_session:
                    self.client.login()
                return func()
            except Exception as err:
                self._reset_session()
                if not had_session:
                    raise
                _LOGGER.debug("Request failed, retrying with a new session: %s", err)

            try:
                self.client.login()
                return func()
            except Exception:
                self._reset_session()
                raise

    def _get_data(self) -> TendaData:
        """Fetch all required data synchronously."""

        return self._run_with_session(self._fetch_data)

    def _fetch_data(self) -> TendaData:
        """Fetch all required data using the current session."""

        status: RouterStatus = self.client.get_status()
        wan_connected: bool = self.client.is_mobile_data_connected(status)
        data_limit: DataLimitSetting = self.client.get_data_limit_setting()
        online_clients: list[OnlineClient] = self.client.get_online_clients()
        serving_cell_info = self._get_serving_cell_info()

        if not wan_connected and self._should_reconnect():
            _LOGGER.warning("LTE connection is inactive, attempting reconnect")
            try:
                self.client.mobile_data_connect()
            except Exception:
                _LOGGER.exception("Unable to reconnect mobile data")
            else:
                self._last_reconnect = dt_util.utcnow()

        return TendaData(
            status=status,
            data_limit=data_limit,
            wan_connected=wan_connected,
            online_clients=online_clients,
            serving_cell_info=serving_cell_info,
        )

    def _get_serving_cell_info(self) -> LTEServingCell | None:
        """Return serving cell information, or None if it can't be read now."""

        try:
            telnet = self.client.get_telnet_client(self.client.host_ip)
            if telnet.telnet_enabled:
                return read_serving_cell(telnet.ip, telnet.port)
        except ValueError as err:
            _LOGGER.warning("Invalid serving cell information: %s", err)
            return None
        except Exception as err:
            _LOGGER.warning(
                "Unable to retrieve serving cell information via telnet: %s", err
            )

        self.client.reset_stored()
        return None

    async def async_reconnect(self) -> None:
        """Reconnect the LTE/WAN connection."""

        try:
            await self.hass.async_add_executor_job(self._reconnect)
        except Exception as err:
            _LOGGER.error("Failed to reconnect Tenda 4G09 WAN: %s", err)
            raise

        await self.async_request_refresh()

    def _reconnect(self) -> None:
        """Reconnect the LTE/WAN connection synchronously."""

        self._run_with_session(self.client.mobile_data_connect)
