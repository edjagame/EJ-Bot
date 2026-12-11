"""Minecraft Java server status, via the server list ping."""

import asyncio
import logging
from dataclasses import dataclass

from mcstatus import JavaServer

log = logging.getLogger(__name__)

TIMEOUT = 5.0  # seconds, for the whole lookup and ping


@dataclass(frozen=True)
class ServerStatus:
    online: int
    max: int
    players: tuple[str, ...]  # the server's sample, which may be partial (vanilla caps it at 12)


async def fetch_status(address: str) -> ServerStatus | None:
    """Ping the server. None means it's offline or unreachable.

    A reverse proxy in front of a stopped server usually accepts the connection and
    then drops it, so a reset or garbled reply counts as offline, not as an error.
    """
    try:
        async with asyncio.timeout(TIMEOUT):
            server = await JavaServer.async_lookup(address, timeout=TIMEOUT)
            status = await server.async_status(tries=1)
    except (OSError, ValueError, TypeError, KeyError) as e:  # TimeoutError is an OSError
        log.debug("Minecraft ping to %s failed: %r", address, e)
        return None
    names = tuple(p.name for p in status.players.sample or ())
    return ServerStatus(status.players.online, status.players.max, names)
