import asyncio
import random
from unittest.mock import AsyncMock, Mock

import pytest

from ejbot.cogs.dice import Dice
from ejbot.errors import UserError
from ejbot.services.dice import (
    REPLY_LIMIT,
    DiceError,
    DiceSyntaxError,
    format_roll,
    parse_and_roll,
)


class FixedRng(random.Random):
    """Returns the given values in order."""

    def __init__(self, *values):
        super().__init__()
        self.values = iter(values)

    def randint(self, a, b):
        return next(self.values)


def test_modifier_and_format():
    roll = parse_and_roll("2d6+3", FixedRng(4, 2))
    assert roll.results[0].total == 9
    assert format_roll(roll) == "2d6+3 → [4, 2] + 3 = 9"


def test_multiple_terms_and_subtraction():
    roll = parse_and_roll(" D8 + 2d6 - 1d4 - 1 ", FixedRng(5, 3, 4, 2))
    assert roll.expression == "d8+2d6-1d4-1"
    assert roll.results[0].total == 5 + 7 - 2 - 1


@pytest.mark.parametrize(
    ("expr", "total", "text"),
    [
        ("4d6kh3+3", 17, "[3, ~~1~~, 6, 5] + 3"),
        ("4d6kl1", 1, "[~~3~~, 1, ~~6~~, ~~5~~]"),
    ],
)
def test_keep(expr, total, text):
    roll = parse_and_roll(expr, FixedRng(3, 1, 6, 5))
    assert roll.results[0].total == total
    assert format_roll(roll) == f"{expr} → {text} = {total}"


def test_keep_drops_only_one_of_tied_dice():
    assert parse_and_roll("3d6kh2", FixedRng(4, 4, 4)).results[0].total == 8


def test_repeat():
    roll = parse_and_roll("6x 4d6kh3", random.Random(1))
    assert len(roll.results) == 6
    assert len(format_roll(roll).splitlines()) == 6


def test_rolls_stay_in_range():
    rolls = parse_and_roll("100d6", random.Random(1)).results[0].terms[0].rolls
    assert len(rolls) == 100
    assert set(rolls) == set(range(1, 7))


@pytest.mark.parametrize(
    "expr", ["", "1dx", "abc", "5", "2d6+", "-1d6", "1d6 2", "2d6k3", "1d6*2", "6x", "@everyone"]
)
def test_syntax_errors(expr):
    with pytest.raises(DiceSyntaxError):
        parse_and_roll(expr)


@pytest.mark.parametrize(
    "expr",
    ["101d6", "60d6+41d6", "1d1001", "1d0", "0d6", "4d6kh5", "4d6kh0", "21x d6", "0x d6", "1" * 5000],
)
def test_limits(expr):
    with pytest.raises(DiceError):
        parse_and_roll(expr)


def test_limits_are_inclusive():
    parse_and_roll("20x 100d1000")


def test_long_reply_falls_back_to_totals():
    text = format_roll(parse_and_roll("20x 100d1000", random.Random(1)))
    assert len(text) <= REPLY_LIMIT
    assert text.startswith("100d1000 → ")
    assert text.count(",") == 19


def run_command(**kwargs):
    ctx = Mock(clean_prefix="e!", reply=AsyncMock())
    asyncio.run(Dice.roll.callback(Dice(Mock()), ctx, **kwargs))
    return ctx.reply


def test_command_defaults_to_d20():
    assert run_command().call_args.args[0].startswith("1d20 → [")


def test_command_invalid_input_gets_hint():
    with pytest.raises(UserError, match=r"Couldn't read '1dx'\. Try `e!roll 2d6\+3`"):
        run_command(expression="1dx")
