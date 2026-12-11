import asyncio
from types import SimpleNamespace

from ejbot.cogs.minecraft import OFFLINE_COLOUR, ONLINE_COLOUR, build_embed
from ejbot.services import minecraft
from ejbot.services.minecraft import ServerStatus, fetch_status


def fields(embed):
    return {f.name: f.value for f in embed.fields}


def test_offline_embed():
    embed = build_embed("mc.example.com", None)
    assert embed.title == "mc.example.com"
    assert embed.colour == OFFLINE_COLOUR
    assert fields(embed) == {"Status": "🔴 Offline"}


def test_online_embed_lists_players_and_escapes_names():
    embed = build_embed("mc.example.com", ServerStatus(2, 20, ("Steve", "cool_guy_")))
    assert embed.colour == ONLINE_COLOUR
    f = fields(embed)
    assert f["Status"] == "🟢 Online"
    assert f["Players"] == "2/20"
    assert f["Online now"] == "Steve\ncool\\_guy\\_"


def test_online_embed_with_partial_or_hidden_sample():
    assert fields(build_embed("x", ServerStatus(14, 20, ("A", "B"))))["Online now"] == "A\nB\nand 12 more"
    assert fields(build_embed("x", ServerStatus(3, 20, ())))["Online now"] == "3 hidden"


def test_online_embed_with_nobody_on():
    assert "Online now" not in fields(build_embed("x", ServerStatus(0, 20, ())))


def test_proxy_dropping_the_connection_counts_as_offline():
    # What a reverse proxy does when the server behind it is stopped.
    async def run():
        async def drop(reader, writer):
            writer.transport.abort()

        server = await asyncio.start_server(drop, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            return await fetch_status(f"127.0.0.1:{port}")

    assert asyncio.run(run()) is None


def test_fetch_status_reads_players(monkeypatch):
    response = SimpleNamespace(
        players=SimpleNamespace(online=2, max=20, sample=[SimpleNamespace(name="Steve"), SimpleNamespace(name="Alex")])
    )

    class FakeServer:
        @classmethod
        async def async_lookup(cls, address, timeout):
            return cls()

        async def async_status(self, tries):
            return response

    monkeypatch.setattr(minecraft, "JavaServer", FakeServer)
    assert asyncio.run(fetch_status("x")) == ServerStatus(2, 20, ("Steve", "Alex"))
