"""A tool registry for function calling. Tool failures become text for the model."""

import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


class ToolError(Exception):
    """A tool couldn't do its job. The message is shown to the model."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema for the arguments
    handler: Callable[..., Awaitable[str]]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolBox:
    def __init__(self, tools: list[Tool]) -> None:
        self.tools = {t.name: t for t in tools}

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self.tools.values()]

    async def call(self, name: str | None, raw_args: str | dict | None) -> str:
        """Run a tool. Never raises: errors are returned as text for the model to read."""
        tool = self.tools.get(name or "")
        if tool is None:
            return f"Error: there is no tool named {name!r}. Available: {', '.join(self.tools)}."

        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else raw_args or {}
        except json.JSONDecodeError:
            return "Error: the arguments were not valid JSON."
        if not isinstance(args, dict):
            return "Error: the arguments must be a JSON object."
        try:
            inspect.signature(tool.handler).bind(**args)
        except TypeError as e:
            return f"Error: bad arguments for {name}: {e}."

        try:
            return await tool.handler(**args)
        except ToolError as e:
            return f"Error: {e}"
        except Exception:
            log.exception("Tool %s failed with %r", name, args)
            return f"Error: {name} failed unexpectedly."
