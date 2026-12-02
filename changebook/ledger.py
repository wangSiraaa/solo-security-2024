"""Append-only, hash-chained custody journal.

Every fact the sample room relies on (which seal was consumed, what was in a
box, who opened what and when a piece changed hands) is one immutable event.
Each event stores the hash of its predecessor, so deleting or rewriting
history breaks the chain and is detected on load.
"""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path


class TamperError(ValueError):
    """Raised when the journal no longer hashes together."""


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(prev_hash: str, payload: dict) -> str:
    return hashlib.sha256((prev_hash + canonical(payload)).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StoredEvent:
    seq: int
    prev_hash: str
    hash: str
    payload: dict


class Journal:
    """In-memory append-only journal used by tests and scenarios."""

    GENESIS = "0" * 64

    def __init__(self) -> None:
        self._events: list[StoredEvent] = []

    @property
    def events(self) -> list[StoredEvent]:
        return self._events

    def append(self, payload: dict) -> StoredEvent:
        prev_hash = self._events[-1].hash if self._events else self.GENESIS
        stored = StoredEvent(
            seq=len(self._events) + 1,
            prev_hash=prev_hash,
            hash=digest(prev_hash, payload),
            payload=payload,
        )
        self._events.append(stored)
        return stored

    def head(self) -> str:
        return self._events[-1].hash if self._events else self.GENESIS

    def verify(self) -> None:
        prev_hash = self.GENESIS
        for stored in self._events:
            if stored.prev_hash != prev_hash or stored.hash != digest(prev_hash, stored.payload):
                raise TamperError(f"event {stored.seq} fails hash chain")
            prev_hash = stored.hash


class FileJournal(Journal):
    """Journal persisted as one JSON object per line."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = Path(path)
        if self.path.exists():
            for line_number, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                record = json.loads(line)
                stored = StoredEvent(
                    seq=record["seq"],
                    prev_hash=record["prev_hash"],
                    hash=record["hash"],
                    payload=record["event"],
                )
                if stored.seq != len(self._events) + 1:
                    raise TamperError(f"line {line_number}: event sequence gap")
                self._events.append(stored)
            self.verify()

    def append(self, payload: dict) -> StoredEvent:
        stored = super().append(payload)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(
                {
                    "seq": stored.seq,
                    "prev_hash": stored.prev_hash,
                    "hash": stored.hash,
                    "event": stored.payload,
                },
                ensure_ascii=False,
            ) + "\n")
        return stored
