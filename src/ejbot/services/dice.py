"""Dice notation: parse an expression, roll it, format the result."""

import random
import re
from dataclasses import dataclass

MAX_DICE = 100  # per expression, across all its terms
MAX_SIDES = 1000
MAX_REPEATS = 20
MAX_LENGTH = 100  # characters of input
REPLY_LIMIT = 2000  # Discord's message limit

_REPEAT = re.compile(r"(\d+)\s*x\s*(.*)", re.ASCII | re.DOTALL)
_DICE = re.compile(r"(\d*)d(\d+)(?:k([hl])(\d+))?", re.ASCII)
_NUMBER = re.compile(r"\d+", re.ASCII)


class DiceError(ValueError):
    """The expression can't be rolled. The message is meant for the user."""


class DiceSyntaxError(DiceError):
    """The expression isn't valid dice notation."""


@dataclass(frozen=True)
class _Term:
    sign: int
    count: int  # for a constant, its value
    sides: int | None = None  # None marks a constant
    keep: int | None = None
    keep_highest: bool = True


@dataclass(frozen=True)
class TermResult:
    sign: int
    value: int  # unsigned sum of the kept dice, or the constant
    rolls: tuple[int, ...] = ()  # empty for a constant
    dropped: frozenset[int] = frozenset()  # indexes into rolls


@dataclass(frozen=True)
class RollResult:
    terms: tuple[TermResult, ...]

    @property
    def total(self) -> int:
        return sum(t.sign * t.value for t in self.terms)


@dataclass(frozen=True)
class Roll:
    expression: str  # normalised, without the repeat prefix
    results: tuple[RollResult, ...]  # one per repeat


def parse_and_roll(text: str, rng: random.Random | None = None) -> Roll:
    """Roll e.g. "2d6+3", "4d6kh3" or "6x 4d6kh3"."""
    if len(text) > MAX_LENGTH:
        raise DiceError(f"That expression is too long (max {MAX_LENGTH} characters).")

    body = text.strip().lower()
    repeats = 1
    if match := _REPEAT.fullmatch(body):
        repeats, body = int(match[1]), match[2]
        if not 1 <= repeats <= MAX_REPEATS:
            raise DiceError(f"Repeats must be between 1 and {MAX_REPEATS}.")

    # Splitting on the operators gives [term, sign, term, sign, term, ...].
    parts = re.split(r"\s*([+-])\s*", body)
    signs = ["+", *parts[1::2]]
    terms = [_parse_term(sign, term, text) for sign, term in zip(signs, parts[0::2])]

    if not any(t.sides for t in terms):
        raise DiceSyntaxError(f"There are no dice in '{text}'.")
    if sum(t.count for t in terms if t.sides) > MAX_DICE:
        raise DiceError(f"Too many dice (max {MAX_DICE} per roll).")

    rng = rng or random.SystemRandom()
    expression = "".join(s + t for s, t in zip(signs, parts[0::2]))[1:]
    results = tuple(RollResult(tuple(_roll_term(t, rng) for t in terms)) for _ in range(repeats))
    return Roll(expression, results)


def _parse_term(sign: str, term: str, text: str) -> _Term:
    direction = -1 if sign == "-" else 1
    if _NUMBER.fullmatch(term):
        return _Term(direction, int(term))

    match = _DICE.fullmatch(term)
    if match is None:
        raise DiceSyntaxError(f"Couldn't read '{text}'.")

    count = int(match[1] or 1)
    sides = int(match[2])
    keep = int(match[4]) if match[4] else None
    if count < 1:
        raise DiceError("Roll at least one die.")
    if not 1 <= sides <= MAX_SIDES:
        raise DiceError(f"Dice need between 1 and {MAX_SIDES} sides.")
    if keep is not None and not 1 <= keep <= count:
        raise DiceError(f"Can't keep {keep} of {count} dice.")
    return _Term(direction, count, sides, keep, match[3] != "l")


def _roll_term(term: _Term, rng: random.Random) -> TermResult:
    if term.sides is None:
        return TermResult(term.sign, term.count)

    rolls = tuple(rng.randint(1, term.sides) for _ in range(term.count))
    dropped: frozenset[int] = frozenset()
    if term.keep is not None:
        ranked = sorted(range(term.count), key=rolls.__getitem__, reverse=term.keep_highest)
        dropped = frozenset(ranked[term.keep :])
    value = sum(r for i, r in enumerate(rolls) if i not in dropped)
    return TermResult(term.sign, value, rolls, dropped)


def format_roll(roll: Roll) -> str:
    """One line per repeat, e.g. "2d6+3 → [4, 2] + 3 = 9". Dropped dice are struck out.

    If that won't fit in one Discord message, only the totals are shown.
    """
    full = "\n".join(f"{roll.expression} → {_breakdown(r)} = {r.total}" for r in roll.results)
    if len(full) <= REPLY_LIMIT:
        return full
    totals = ", ".join(str(r.total) for r in roll.results)
    return f"{roll.expression} → {totals}"


def _breakdown(result: RollResult) -> str:
    out = []
    for i, term in enumerate(result.terms):
        if i:
            out.append("-" if term.sign < 0 else "+")
        if term.rolls:
            dice = (f"~~{r}~~" if j in term.dropped else str(r) for j, r in enumerate(term.rolls))
            out.append(f"[{', '.join(dice)}]")
        else:
            out.append(str(term.value))
    return " ".join(out)
