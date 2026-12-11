"""OpenRouter chat completions over the bot's shared aiohttp session."""

import logging
from typing import Any

import aiohttp

log = logging.getLogger(__name__)

API_URL = "https://openrouter.ai/api/v1/chat/completions"
TIMEOUT = aiohttp.ClientTimeout(total=90)


class ChatError(Exception):
    """The model couldn't answer. The message is meant for the user."""


class OpenRouterClient:
    def __init__(self, session: aiohttp.ClientSession, api_key: str, model: str) -> None:
        self.session = session
        self.api_key = api_key
        self.model = model

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> dict[str, Any]:
        """Send the conversation and return the assistant message."""
        body: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
            if tool_choice:
                body["tool_choice"] = tool_choice
        headers = {"Authorization": f"Bearer {self.api_key}"}

        try:
            async with self.session.post(API_URL, json=body, headers=headers, timeout=TIMEOUT) as resp:
                if resp.status != 200:
                    detail = (await resp.text())[:500]
                    log.warning("OpenRouter returned %s: %s", resp.status, detail)
                    raise ChatError(_status_message(resp.status))
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("OpenRouter request failed: %r", e)
            raise ChatError("Couldn't reach the AI. Try again in a bit.") from e

        # Errors from the upstream provider can arrive with a 200.
        if error := data.get("error"):
            log.warning("OpenRouter error in body: %s", error)
            code = error.get("code") if isinstance(error, dict) else None
            raise ChatError(_status_message(code if isinstance(code, int) else 502))
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0].get("message"), dict):
            log.warning("OpenRouter response without a message: %s", str(data)[:500])
            raise ChatError("The AI sent back an empty response. Try again.")
        log.debug("Answered by %s", data.get("model"))
        return choices[0]["message"]


def _status_message(status: int) -> str:
    if status == 429:
        return "The free AI quota is used up or rate-limited. Try again later."
    if status in (401, 403):
        return "The bot's OpenRouter key was rejected. Tell the bot owner."
    if status == 402:
        return "The bot's OpenRouter account has a problem. Tell the bot owner."
    return "The AI is unavailable right now. Try again in a bit."
