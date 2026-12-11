"""Web tools: search with DuckDuckGo, and fetch a public page as text."""

import asyncio
import ipaddress
import logging
import re
import socket
from html.parser import HTMLParser
from typing import Any

import aiohttp
from ddgs import DDGS
from yarl import URL

from ejbot.services.chat.tools import Tool, ToolError

log = logging.getLogger(__name__)

SEARCH_RESULTS = 5
MAX_QUERY = 300
MAX_PAGE_BYTES = 1_000_000
MAX_PAGE_TEXT = 8000  # characters handed to the model
MAX_REDIRECTS = 5
FETCH_TIMEOUT = aiohttp.ClientTimeout(total=15)
USER_AGENT = "Mozilla/5.0 (compatible; ej-bot)"


# --- web_search ---


async def web_search(query: str) -> str:
    query = query.strip()[:MAX_QUERY]
    if not query:
        raise ToolError("the query is empty.")
    # DuckDuckGo fails now and then (often as "No results found"), so give it a second try.
    results: list[dict[str, Any]] = []
    for attempt in range(2):
        try:
            results = await asyncio.to_thread(_ddg_text, query)
            break
        except Exception as e:
            log.info("Search for %r failed (attempt %d): %r", query, attempt + 1, e)
            if attempt and "no results" not in str(e).lower():
                raise ToolError("the search failed. Try a different query, or answer without it.") from e
    if not results:
        return "No results."
    return "\n\n".join(_format_result(i, r) for i, r in enumerate(results, 1))


def _ddg_text(query: str) -> list[dict[str, Any]]:
    return DDGS().text(query, max_results=SEARCH_RESULTS)


def _format_result(n: int, result: dict[str, Any]) -> str:
    return f"{n}. {result.get('title', '')}\n{result.get('href', '')}\n{result.get('body', '')}"


# --- fetch_url ---


class PublicResolver(aiohttp.ThreadedResolver):
    """Refuses hosts that resolve to private, loopback or other non-public addresses.

    Checked at connect time, so a DNS answer can't change between the check and the request.
    """

    async def resolve(self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET):
        results = await super().resolve(host, port, family)
        for r in results:
            if not ipaddress.ip_address(r["host"]).is_global:
                raise OSError(f"{host} is not a public address")
        return results


def make_fetch_session() -> aiohttp.ClientSession:
    """A session for fetching untrusted URLs. Only reaches public addresses."""
    connector = aiohttp.TCPConnector(resolver=PublicResolver(), limit=4)
    return aiohttp.ClientSession(connector=connector, headers={"User-Agent": USER_AGENT})


def check_url(url: URL) -> None:
    """Reject URLs the fetcher must not follow. Hostnames are checked again when resolved."""
    if url.scheme not in ("http", "https") or not url.host:
        raise ToolError("only http and https URLs can be fetched.")
    try:
        ip = ipaddress.ip_address(url.host)
    except ValueError:
        return  # a hostname: PublicResolver checks it
    # aiohttp connects to IP literals without asking the resolver.
    if not ip.is_global:
        raise ToolError("that address is not public.")


async def fetch_url(session: aiohttp.ClientSession, url: str) -> str:
    try:
        target = URL(url.strip())
    except ValueError as e:
        raise ToolError("that is not a valid URL.") from e

    try:
        # Redirects are followed by hand so every hop is checked.
        for _ in range(MAX_REDIRECTS + 1):
            check_url(target)
            async with session.get(target, allow_redirects=False, timeout=FETCH_TIMEOUT) as resp:
                if resp.status in (301, 302, 303, 307, 308) and "Location" in resp.headers:
                    target = resp.url.join(URL(resp.headers["Location"]))
                    continue
                if resp.status != 200:
                    raise ToolError(f"the page returned HTTP {resp.status}.")
                kind = resp.content_type
                if kind not in ("text/html", "text/plain", "application/xhtml+xml"):
                    raise ToolError(f"can't read {kind or 'unknown'} content.")
                raw = await resp.content.read(MAX_PAGE_BYTES)
                text = raw.decode(resp.charset or "utf-8", errors="replace")
                break
        else:
            raise ToolError("too many redirects.")
    except (aiohttp.ClientError, TimeoutError, LookupError) as e:
        log.info("Fetching %s failed: %r", url, e)
        raise ToolError("couldn't load that page.") from e

    if kind != "text/plain":
        text = html_to_text(text)
    if len(text) > MAX_PAGE_TEXT:
        text = text[:MAX_PAGE_TEXT] + "\n[truncated]"
    return text or "The page has no readable text."


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "head"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skipping = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "title":
            self._in_title = True
        elif tag in self.SKIP:
            self._skipping += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self.SKIP:
            self._skipping = max(0, self._skipping - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    title = " ".join(parser.title.split())
    return f"{title}\n\n{text}" if title else text


def web_tools(session: aiohttp.ClientSession) -> list[Tool]:
    async def fetch(url: str) -> str:
        return await fetch_url(session, url)

    return [
        Tool(
            name="web_search",
            description="Search the web. Returns titles, URLs and snippets of the top results.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string", "description": "The search query."}},
                "required": ["query"],
            },
            handler=web_search,
        ),
        Tool(
            name="fetch_url",
            description="Read the text of a web page, e.g. a search result, to get details.",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string", "description": "An http or https URL."}},
                "required": ["url"],
            },
            handler=fetch,
        ),
    ]
