"""Time-bounded telnet access to the Tenda 4G09 modem."""

from __future__ import annotations

import asyncio

from tenda_4g09 import LTEServingCell
from tenda_4g09.telnet.connector import DEFAULT_LOGIN, DEFAULT_PASSWD
from tenda_4g09.telnet.executor import TelnetATClient
from tenda_4g09.telnet.response_parser import extract_response

SERVING_CELL_COMMAND = 'AT+QENG="servingcell"'
TELNET_TIMEOUT = 20


async def _execute(host: str, port: int, command: str) -> str:
    """Run a single AT command, giving up after TELNET_TIMEOUT seconds."""

    client = TelnetATClient(host, port)
    try:
        async with asyncio.timeout(TELNET_TIMEOUT):
            await client.connect_and_login(DEFAULT_LOGIN, DEFAULT_PASSWD)
            return await client.execute_at(command)
    except TimeoutError as err:
        raise TimeoutError(
            f"No telnet response within {TELNET_TIMEOUT} seconds"
        ) from err
    finally:
        if client.writer:
            client.writer.close()


def read_serving_cell(host: str, port: int) -> LTEServingCell:
    """Read serving cell information synchronously."""

    response = asyncio.run(_execute(host, port, SERVING_CELL_COMMAND))
    return LTEServingCell.from_qeng(extract_response(response, SERVING_CELL_COMMAND))
