"""Read-only sample-room configuration: pieces, containers and the seal stock.

The small verification hall only accepts plastic demonstration pieces.  A seal
in ``available`` may still be unspent; once it appears in the journal it can
never be reissued.  ``seal_budget`` is the number of independently verifiable
seals the current shift can spend (the shift that owns only two).
"""

from dataclasses import dataclass
from pathlib import Path
import json


@dataclass(frozen=True)
class Piece:
    code: str
    kind: str
    owner: str


@dataclass(frozen=True)
class Room:
    room_id: str
    pieces: dict[str, Piece]
    containers: dict[str, str]  # container id -> "box" | "carton"
    available_seals: frozenset[str]
    seal_budget: int


def load(path: Path) -> Room:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    pieces = {}
    for record in data["pieces"]:
        piece = Piece(record["code"], record["kind"], record["owner"])
        if piece.kind != "plastic_demo":
            raise ValueError(f"{piece.code}: hall only accepts plastic_demo pieces")
        pieces[piece.code] = piece
    containers = dict(data["containers"])
    valid_kinds = {"box", "carton"}
    if any(kind not in valid_kinds for kind in containers.values()):
        raise ValueError("container kind must be 'box' or 'carton'")
    available = frozenset(data["available_seals"])
    if len(available) != len(data["available_seals"]):
        raise ValueError("duplicate seal numbers in available_seals")
    return Room(
        room_id=data["room_id"],
        pieces=pieces,
        containers=containers,
        available_seals=available,
        seal_budget=int(data.get("seal_budget", len(available))),
    )
