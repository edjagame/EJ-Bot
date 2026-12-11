import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from yarl import URL

from ejbot.bot import EjBot
from ejbot.cogs.chat import Chat
from ejbot.errors import UserError
from ejbot.services.chat import harness
from ejbot.services.chat.client import ChatError, OpenRouterClient
from ejbot.services.chat.search import check_url, html_to_text
from ejbot.services.chat.tools import Tool, ToolBox, ToolError
from test_bot import make_settings

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


class FakeClient:
    """Returns the scripted replies in order and records each request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    async def complete(self, messages, tools=None, tool_choice=None):
        self.requests.append({"messages": list(messages), "tools": tools, "tool_choice": tool_choice})
        return self.replies.pop(0)


def tool_call(name, args, call_id="c1"):
    raw = args if isinstance(args, str) else json.dumps(args)
    return {"content": None, "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}]}


def echo_toolbox():
    async def echo(text: str) -> str:
        return f"echo: {text}"

    async def broken() -> str:
        raise ToolError("nope")

    return ToolBox([
        Tool("echo", "Echo text.", {"type": "object", "properties": {"text": {"type": "string"}}}, echo),
        Tool("broken", "Always fails.", {"type": "object", "properties": {}}, broken),
    ])


def run_harness(client, history=None, max_steps=4):
    history = history or [{"role": "user", "content": "ej: hi"}]
    return asyncio.run(harness.run(client, echo_toolbox(), history, now=NOW, max_steps=max_steps))


# --- harness ---


def test_plain_answer():
    client = FakeClient({"content": "hello"})
    assert run_harness(client) == "hello"
    first = client.requests[0]
    assert first["messages"][0]["role"] == "system"
    assert "2026" in first["messages"][0]["content"]
    assert {t["function"]["name"] for t in first["tools"]} == {"echo", "broken"}


def test_tool_call_then_answer():
    client = FakeClient(tool_call("echo", {"text": "x"}), {"content": "done"})
    assert run_harness(client) == "done"
    second = client.requests[1]["messages"]
    assert second[-2]["tool_calls"][0]["function"]["name"] == "echo"
    assert second[-1] == {"role": "tool", "tool_call_id": "c1", "content": "echo: x"}
    # Tools must be declared on every request.
    assert client.requests[1]["tools"]


@pytest.mark.parametrize(
    "name, args, expected",
    [
        ("echo", "{not json", "not valid JSON"),
        ("echo", "[1]", "must be a JSON object"),
        ("echo", {"wrong": 1}, "bad arguments"),
        ("missing", {}, "no tool named"),
        ("broken", {}, "Error: nope"),
    ],
)
def test_tool_errors_go_back_to_the_model(name, args, expected):
    client = FakeClient(tool_call(name, args), {"content": "ok"})
    assert run_harness(client) == "ok"
    assert expected in client.requests[1]["messages"][-1]["content"]


def test_step_limit_forces_an_answer():
    client = FakeClient(*[tool_call("echo", {"text": "again"}) for _ in range(2)], {"content": "final"})
    assert run_harness(client, max_steps=2) == "final"
    assert len(client.requests) == 3
    assert client.requests[-1]["tool_choice"] == "none"


def test_think_blocks_and_empty_answers():
    assert run_harness(FakeClient({"content": "<think>hmm</think>\nYes."})) == "Yes."
    assert run_harness(FakeClient({"content": ""})) == harness.EMPTY_ANSWER


# --- split_message ---


def test_short_message_is_one_chunk():
    assert harness.split_message("hi\nthere") == ["hi\nthere"]


def test_split_respects_limit_and_keeps_text():
    text = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    chunks = harness.split_message(text, limit=500)
    assert all(len(c) <= 500 for c in chunks)
    assert "\n".join(chunks) == text


def test_split_reopens_code_blocks():
    text = "intro\n```py\n" + "\n".join(f"print({i})" for i in range(100)) + "\n```\nbye"
    chunks = harness.split_message(text, limit=200)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)
    for c in chunks:
        assert c.count("```") % 2 == 0
    assert chunks[1].startswith("```py")


def test_split_wraps_long_lines():
    chunks = harness.split_message("a" * 5000)
    assert all(len(c) <= 2000 for c in chunks)
    assert "".join(chunks) == "a" * 5000


# --- client ---


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    async def text(self):
        return json.dumps(self.body)

    async def json(self, content_type=None):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def complete_with(status, body):
    session = MagicMock()
    session.post.return_value = FakeResponse(status, body)
    client = OpenRouterClient(session, "key", "openrouter/free")
    return asyncio.run(client.complete([{"role": "user", "content": "hi"}]))


def test_client_returns_message():
    assert complete_with(200, {"choices": [{"message": {"content": "hey"}}]}) == {"content": "hey"}


@pytest.mark.parametrize(
    "status, body, expected",
    [
        (429, {}, "quota"),
        (401, {}, "key was rejected"),
        (200, {"error": {"code": 429, "message": "upstream"}}, "quota"),
        (200, {"choices": []}, "empty response"),
    ],
)
def test_client_errors(status, body, expected):
    with pytest.raises(ChatError, match=expected):
        complete_with(status, body)


# --- web tools ---


@pytest.mark.parametrize(
    "url",
    ["ftp://example.com", "http://127.0.0.1/", "http://10.0.0.5/admin", "http://[::1]/", "http://169.254.169.254/", "file:///etc/passwd"],
)
def test_check_url_blocks_non_public(url):
    with pytest.raises(ToolError):
        check_url(URL(url))


def test_check_url_allows_public():
    check_url(URL("https://example.com/page"))
    check_url(URL("http://93.184.216.34/"))


def test_html_to_text():
    html = "<html><head><title>T</title><style>x{}</style></head><body><p>One</p><script>bad()</script><p>Two &amp; three</p></body></html>"
    assert html_to_text(html) == "T\n\nOne\nTwo & three"


# --- cog ---


def make_cog(**settings):
    bot = EjBot(make_settings(openrouter_api_key="k", **settings))
    bot.http_session = MagicMock()
    cog = Chat(bot)

    async def load_and_close_fetcher():
        await cog.cog_load()
        await cog.cog_unload()  # these tests never fetch

    asyncio.run(load_and_close_fetcher())
    return bot, cog


def test_cog_disabled_without_key():
    bot = EjBot(make_settings())
    bot.http_session = MagicMock()
    cog = Chat(bot)
    asyncio.run(cog.cog_load())
    assert cog.client is None


def test_blank_key_is_none():
    assert make_settings(openrouter_api_key="").openrouter_api_key is None


def test_daily_quota():
    _, cog = make_cog(chat_user_daily_limit=2)
    cog._take_quota(5)
    cog._take_quota(5)
    with pytest.raises(UserError):
        cog._take_quota(5)
    cog._refund_quota(5)
    cog._take_quota(5)
    # The owner (id 2) is exempt.
    for _ in range(5):
        cog._take_quota(2)


def fake_ctx(reference=None):
    return SimpleNamespace(interaction=None, message=SimpleNamespace(reference=reference), channel=MagicMock())


def test_history_continues_remembered_thread():
    _, cog = make_cog()
    thread = [{"role": "user", "content": "a: q"}, {"role": "assistant", "content": "ans"}]
    cog._remember(99, thread)
    history = asyncio.run(cog._history(fake_ctx(SimpleNamespace(message_id=99, resolved=None))))
    assert history == thread
    history.append({"role": "user", "content": "more"})
    assert len(cog._threads[99]) == 2  # the stored thread isn't mutated


def test_history_uses_replied_message_as_context():
    bot, cog = make_cog()
    message = MagicMock(spec=["content", "author"])
    message.content = "the sky is green"
    message.author = SimpleNamespace(id=7, display_name="sam")
    ctx = fake_ctx(SimpleNamespace(message_id=1, resolved=None))
    ctx.channel.fetch_message = AsyncMock(return_value=message)
    history = asyncio.run(cog._history(ctx))
    assert history == [{"role": "user", "content": "sam: the sky is green"}]


def test_history_empty_without_reply():
    _, cog = make_cog()
    assert asyncio.run(cog._history(fake_ctx())) == []


def test_thread_cache_is_bounded(monkeypatch):
    monkeypatch.setattr("ejbot.cogs.chat.MAX_THREADS", 3)
    _, cog = make_cog()
    for i in range(5):
        cog._remember(i, [])
    assert list(cog._threads) == [2, 3, 4]


def test_search_retries_then_formats(monkeypatch):
    from ejbot.services.chat import search

    calls = []

    def flaky(query):
        calls.append(query)
        if len(calls) == 1:
            raise Exception("No results found.")
        return [{"title": "T", "href": "https://x.test", "body": "B"}]

    monkeypatch.setattr(search, "_ddg_text", flaky)
    assert asyncio.run(search.web_search("q")) == "1. T\nhttps://x.test\nB"
    assert len(calls) == 2


def test_search_gives_up_after_two_failures(monkeypatch):
    from ejbot.services.chat import search

    def down(query):
        raise Exception("timeout")

    monkeypatch.setattr(search, "_ddg_text", down)
    with pytest.raises(ToolError):
        asyncio.run(search.web_search("q"))
