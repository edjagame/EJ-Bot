"""Per-guild queue state: what's playing, what's next, and the loop mode."""

from __future__ import annotations

from enum import StrEnum

from ejbot.services.music.sources import Track

MAX_QUEUE = 500  # pending tracks per guild


class LoopMode(StrEnum):
    OFF = "off"
    TRACK = "track"
    QUEUE = "queue"


class Outcome(StrEnum):
    """How the current track ended."""

    FINISHED = "finished"
    SKIPPED = "skipped"
    FAILED = "failed"


class GuildQueue:
    def __init__(self) -> None:
        self.pending: list[Track] = []
        self.current: Track | None = None
        self.loop = LoopMode.OFF

    def add(self, tracks: list[Track]) -> int:
        """Append as many tracks as fit. Returns how many were added."""
        room = MAX_QUEUE - len(self.pending)
        added = tracks[: max(room, 0)]
        self.pending.extend(added)
        return len(added)

    def next(self, outcome: Outcome | None) -> Track | None:
        """Finish the current track and make the next one current.

        Loop `track` repeats only a track that played to the end; loop `queue` sends
        the current track to the back unless it failed, so a broken video can't
        loop forever.
        """
        done = self.current
        self.current = None
        if done is not None and outcome is not None:
            if self.loop is LoopMode.TRACK and outcome is Outcome.FINISHED:
                self.current = done
                return done
            if self.loop is LoopMode.QUEUE and outcome is not Outcome.FAILED:
                self.pending.append(done)
        if self.pending:
            self.current = self.pending.pop(0)
        return self.current

    def remove(self, position: int) -> Track:
        """Remove the pending track at a 1-based position."""
        if not 1 <= position <= len(self.pending):
            raise IndexError(position)
        return self.pending.pop(position - 1)

    def clear(self) -> int:
        count = len(self.pending)
        self.pending.clear()
        return count
