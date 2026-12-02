"""Custody engine: seals, containers and the facts they can attest to.

The engine replays an append-only journal into runtime state.  Every public
operation validates against the room configuration *before* appending, so a
rejected command leaves no partial facts behind.

Domain rules encoded here:

* A witness seal has its own number; once broken it is spent forever and only
  a brand-new number can be applied.
* An inner box is sealed first and only a sealed box may be loaded into an
  outer carton.  Opening the carton breaks only the carton seal: an inner box
  with its own intact seal stays an unopened unit.
* A licence may still say "original carton", but a broken seal ends the
  original-seal guarantee; resealing starts a new, separate custody segment
  and never restores the old evidence.
* A legal hold ("do not touch this original seal") blocks every opening until
  released; an outbound card cannot override it.
* Release can only cite custody segments that are genuinely continuous.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from .ledger import Journal, StoredEvent
from .room import Room

SERVICES = {"single_initial", "whole_batch", "ordinary_proof"}
AUTH_MODES = {"open", "unopened"}


class CustodyError(ValueError):
    """A command violates the custody rules."""


@dataclass
class SealRec:
    seal_id: str
    container: str
    case_id: str
    status: str = "applied"  # applied | broken
    applied_seq: int = 0
    broken_seq: int | None = None


@dataclass
class ContainerRec:
    container_id: str
    kind: str
    case_id: str | None = None
    seal: str | None = None
    pieces: list[str] = field(default_factory=list)      # pieces (boxes hold pieces; cartons hold loose pieces)
    boxes: list[str] = field(default_factory=list)       # inner boxes (cartons only)
    location: str = "cabinet"                             # cabinet | <carton id>
    original_members: list[str] = field(default_factory=list)


@dataclass
class PieceRec:
    code: str
    location: str = "cabinet"   # cabinet | box | carton | held
    container: str | None = None
    holder: str | None = None
    history: list[tuple[int, str, dict]] = field(default_factory=list)


@dataclass
class CaseRec:
    case_id: str
    owner: str
    service: str
    pieces: list[str]
    note: str
    status: str = "open"        # open | refused | closed
    plan: dict | None = None
    holds: set[str] = field(default_factory=set)
    guarantees: dict = field(default_factory=dict)


@dataclass
class HoldRec:
    hold_id: str
    case_id: str
    instruction: str
    active: bool = True


@dataclass
class AuthRec:
    auth_id: str
    case_id: str
    owner: str
    target: str
    mode: str
    to_party: str
    consumed: bool = False


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CustodyEngine:
    def __init__(self, room: Room, journal: Journal, clock: Callable[[], str] = _utcnow) -> None:
        self.room = room
        self.journal = journal
        self.clock = clock
        self.seals: dict[str, SealRec] = {}
        self.containers: dict[str, ContainerRec] = {
            cid: ContainerRec(cid, kind) for cid, kind in room.containers.items()
        }
        self.pieces: dict[str, PieceRec] = {code: PieceRec(code) for code in room.pieces}
        self.cases: dict[str, CaseRec] = {}
        self.holds: dict[str, HoldRec] = {}
        self.auths: dict[str, AuthRec] = {}
        for stored in journal.events:
            self._apply(stored.seq, stored.payload)

    # ------------------------------------------------------------------ #
    # Event replay
    # ------------------------------------------------------------------ #
    def _append(self, payload: dict) -> StoredEvent:
        payload = {"at": self.clock(), **payload}
        stored = self.journal.append(payload)
        self._apply(stored.seq, stored.payload)
        return stored

    def _apply(self, seq: int, event: dict) -> None:
        kind = event["type"]
        handler = getattr(self, f"_on_{kind}")
        handler(seq, event)

    def _record(self, piece: str, seq: int, kind: str, detail: dict) -> None:
        self.pieces[piece].history.append((seq, kind, detail))

    def _on_commission_registered(self, seq: int, event: dict) -> None:
        self.cases[event["case_id"]] = CaseRec(
            event["case_id"], event["owner"], event["service"],
            list(event["pieces"]), event.get("note", ""),
        )

    def _on_commission_refused(self, seq: int, event: dict) -> None:
        self.cases[event["case_id"]].status = "refused"

    def _on_plan_committed(self, seq: int, event: dict) -> None:
        case = self.cases[event["case_id"]]
        case.plan = event["plan"]
        case.guarantees = event["guarantees"]

    def _on_seal_applied(self, seq: int, event: dict) -> None:
        seal = SealRec(event["seal_id"], event["container"], event["case_id"], applied_seq=seq)
        self.seals[event["seal_id"]] = seal
        container = self.containers[event["container"]]
        container.seal = event["seal_id"]
        container.case_id = event["case_id"]

    def _on_pieces_boxed(self, seq: int, event: dict) -> None:
        box = self.containers[event["box"]]
        box.pieces = list(event["pieces"])
        if not box.original_members:
            box.original_members = list(event["pieces"])
        for piece in event["pieces"]:
            rec = self.pieces[piece]
            rec.location = "box"
            rec.container = event["box"]
            self._record(piece, seq, "boxed", {"box": event["box"], "seal": box.seal})

    def _on_loose_boxed(self, seq: int, event: dict) -> None:
        carton = self.containers[event["carton"]]
        for piece in event["pieces"]:
            carton.pieces.append(piece)
            rec = self.pieces[piece]
            rec.location = "carton"
            rec.container = event["carton"]
            self._record(piece, seq, "loose_boxed",
                         {"carton": event["carton"], "seal": carton.seal})
        carton.original_members = sorted(set(carton.original_members) | set(event["pieces"]))

    def _on_box_loaded(self, seq: int, event: dict) -> None:
        carton = self.containers[event["carton"]]
        box = self.containers[event["box"]]
        carton.boxes.append(event["box"])
        box.location = event["carton"]
        carton.original_members = sorted(set(carton.original_members) | {event["box"]})
        for piece in box.pieces:
            self._record(piece, seq, "loaded",
                         {"carton": event["carton"], "box": event["box"], "seal": carton.seal})

    def _on_authorization_granted(self, seq: int, event: dict) -> None:
        self.auths[event["auth_id"]] = AuthRec(
            event["auth_id"], event["case_id"], event["owner"],
            event["target"], event["mode"], event.get("to_party", event["owner"]),
        )

    def _on_hold_placed(self, seq: int, event: dict) -> None:
        hold = HoldRec(event["hold_id"], event["case_id"], event["instruction"])
        self.holds[event["hold_id"]] = hold
        self.cases[event["case_id"]].holds.add(event["hold_id"])

    def _on_hold_released(self, seq: int, event: dict) -> None:
        hold = self.holds[event["hold_id"]]
        hold.active = False
        self.cases[hold.case_id].holds.discard(event["hold_id"])

    def _break_seal(self, seal_id: str, seq: int) -> None:
        seal = self.seals[seal_id]
        seal.status = "broken"
        seal.broken_seq = seq
        self.containers[seal.container].seal = None

    def _on_carton_opened(self, seq: int, event: dict) -> None:
        self._break_seal(event["seal_id"], seq)
        carton = self.containers[event["carton"]]
        for piece in self._pieces_inside(carton):
            self._record(piece, seq, "carton_open",
                         {"carton": event["carton"], "seal": event["seal_id"]})

    def _on_box_opened(self, seq: int, event: dict) -> None:
        self._break_seal(event["seal_id"], seq)
        box = self.containers[event["box"]]
        for piece in box.pieces:
            self._record(piece, seq, "box_open", {"box": event["box"], "seal": event["seal_id"]})

    def _on_seal_reapplied(self, seq: int, event: dict) -> None:
        seal = SealRec(event["seal_id"], event["container"], event["case_id"], applied_seq=seq)
        self.seals[event["seal_id"]] = seal
        container = self.containers[event["container"]]
        old = container.seal
        container.seal = event["seal_id"]
        for piece in self._pieces_inside(container):
            self._record(piece, seq, "resealed", {
                "container": event["container"],
                "seal": event["seal_id"],
                "replaced": event["replaced_seal"],
            })
        if old is not None:  # defensive: reapplying means the old one was broken
            raise CustodyError("cannot reapply over an intact seal")

    def _on_piece_handover(self, seq: int, event: dict) -> None:
        rec = self.pieces[event["piece"]]
        rec.location = "held"
        rec.container = None
        rec.holder = event["to_party"]
        self._record(event["piece"], seq, "handover", {"to_party": event["to_party"]})

    def _on_unopened_authenticated(self, seq: int, event: dict) -> None:
        return  # receipt fact; state does not move

    def _on_case_closed(self, seq: int, event: dict) -> None:
        case = self.cases[event["case_id"]]
        case.status = "closed"
        for container in self.containers.values():
            if container.case_id == case.case_id:
                container.case_id = None

    # ------------------------------------------------------------------ #
    # Intake: commissions and refusals
    # ------------------------------------------------------------------ #
    def register_commission(self, case_id: str, owner: str, service: str,
                            pieces: list[str], note: str = "") -> StoredEvent:
        if case_id in self.cases:
            raise CustodyError(f"case {case_id} already exists; reruns need a new case number")
        if service not in SERVICES:
            raise CustodyError(f"unknown service {service}")
        if not pieces:
            raise CustodyError("commission needs at least one piece")
        if len(pieces) != len(set(pieces)):
            raise CustodyError("duplicate pieces in commission")
        for piece in pieces:
            if piece not in self.room.pieces:
                raise CustodyError(f"piece {piece} is not registered in {self.room.room_id}")
        return self._append({
            "type": "commission_registered",
            "case_id": case_id, "owner": owner, "service": service,
            "pieces": list(pieces), "note": note,
        })

    def refuse_commission(self, case_id: str, reason: str) -> StoredEvent:
        case = self._open_case(case_id)
        if case.plan is not None:
            raise CustodyError(f"case {case_id} is already sealed and cannot be refused")
        return self._append({"type": "commission_refused", "case_id": case_id, "reason": reason})

    # ------------------------------------------------------------------ #
    # Plan validation and atomic commit
    # ------------------------------------------------------------------ #
    def _validate_plan(self, plan: dict) -> tuple[CaseRec, list[dict], list[str], dict]:
        case_id = plan.get("case_id")
        if not isinstance(case_id, str):
            raise CustodyError("plan needs a case_id")
        case = self._open_case(case_id)
        if case.plan is not None:
            raise CustodyError(f"case {case_id} already has a packing tree")
        sealings = plan.get("sealings")
        if not isinstance(sealings, list) or not sealings:
            raise CustodyError("plan needs a non-empty sealings list")

        sealed_boxes: set[str] = set()
        covered: set[str] = set()
        seals_used: list[str] = []
        guarantees: dict = {"whole_batch": None, "initial_seal": {}}
        seen_containers: set[str] = set()

        for step in sealings:
            container = step["container"]
            if container not in self.containers:
                raise CustodyError(f"container {container} does not exist in this room")
            if container in seen_containers:
                raise CustodyError(f"container {container} sealed twice in one plan")
            seen_containers.add(container)
            rec = self.containers[container]
            if rec.case_id is not None and rec.case_id != case_id:
                raise CustodyError(f"container {container} is committed to open case {rec.case_id}")

            seal = step["seal"]
            self._check_fresh_seal(seal)
            seals_used.append(seal)

            if "pieces" in step:  # inner box
                if rec.kind != "box":
                    raise CustodyError(f"{container} is a carton; boxes carry 'pieces'")
                box_pieces = step["pieces"]
                if not box_pieces:
                    raise CustodyError(f"box {container} cannot be sealed empty")
                self._check_pieces(case, box_pieces, covered)
                covered.update(box_pieces)
                sealed_boxes.add(container)
                for piece in box_pieces:
                    guarantees["initial_seal"][piece] = {
                        "box": container, "seal": seal, "alive": True, "broken_at": None,
                    }
            else:  # outer carton
                if rec.kind != "carton":
                    raise CustodyError(f"{container} is a box; cartons carry 'boxes'/'loose'")
                member_boxes = step.get("boxes", [])
                loose = step.get("loose", [])
                for box in member_boxes:
                    if box not in self.containers or self.containers[box].kind != "box":
                        raise CustodyError(f"{box} is not an inner box")
                    if box not in sealed_boxes:
                        raise CustodyError(
                            f"box {box} must carry its own valid seal before entering {container}")
                self._check_pieces(case, loose, covered)
                covered.update(loose)

        if not covered:
            raise CustodyError("plan packs no pieces")
        if not covered.issubset(set(case.pieces)):  # pragma: no cover - guarded per step
            raise CustodyError("plan packs pieces outside the commission")
        unpacked = sorted(set(case.pieces) - covered)

        if len(seals_used) != len(set(seals_used)):
            raise CustodyError("a seal number appears twice in the plan")

        # The shift budget counts every witness seal handed out, including
        # seals already broken: spent numbers never return to the pool.
        issued_in_open_cases = {
            seal_id for seal_id, rec in self.seals.items()
            if self.cases[rec.case_id].status == "open"
        }
        if len(issued_in_open_cases) + len(seals_used) > self.room.seal_budget:
            raise CustodyError(
                f"shift only holds {self.room.seal_budget} independently verifiable seals; "
                f"{len(issued_in_open_cases)} already issued, plan asks for {len(seals_used)}")

        carton_steps = [s for s in sealings if "pieces" not in s]
        if carton_steps:
            carton_step = carton_steps[0]
            carton_pieces = set(carton_step.get("loose", []))
            for box in carton_step.get("boxes", []):
                box_step = next(s for s in sealings if s["container"] == box)
                carton_pieces.update(box_step["pieces"])
            if carton_pieces == set(case.pieces):
                guarantees["whole_batch"] = {
                    "carton": carton_step["container"],
                    "seal": carton_step["seal"],
                    "alive": True,
                    "broken_at": None,
                }
        return case, sealings, seals_used, guarantees, sorted(unpacked)

    def _check_fresh_seal(self, seal: str) -> None:
        if seal not in self.room.available_seals:
            raise CustodyError(f"seal {seal} is not part of this room's seal stock")
        if seal in self.seals:
            raise CustodyError(
                f"seal {seal} was already witnessed on {self.seals[seal].container}; "
                "a broken seal can never be reissued")

    def _check_pieces(self, case: CaseRec, pieces: list[str], covered: set[str]) -> None:
        if len(pieces) != len(set(pieces)):
            raise CustodyError("piece repeated inside the plan")
        for piece in pieces:
            if piece not in self.room.pieces:
                raise CustodyError(f"piece {piece} is not registered in {self.room.room_id}")
            if piece not in case.pieces:
                raise CustodyError(f"piece {piece} is not part of case {case.case_id}")
            if piece in covered:
                raise CustodyError(f"piece {piece} is packed twice")

    def preview_plan(self, plan: dict) -> dict:
        """Dry-run a plan and list which commitments it can and cannot keep."""
        errors: list[str] = []
        try:
            case, sealings, seals_used, guarantees, unpacked = self._validate_plan(plan)
        except CustodyError as error:
            return {"ok": False, "errors": [str(error)], "conflicts": [],
                    "seal_count": 0, "seal_budget": self.room.seal_budget,
                    "left_in_cabinet": [],
                    "guarantees_offered": [], "guarantees_refused": []}

        conflicts = self._conflicts(case, guarantees)
        offered, refused = self._guarantee_verdict(case, guarantees)
        return {
            "ok": not conflicts,
            "errors": errors,
            "seal_count": len(seals_used),
            "seal_budget": self.room.seal_budget,
            "left_in_cabinet": unpacked,
            "conflicts": conflicts,
            "guarantees_offered": offered,
            "guarantees_refused": refused,
        }

    def _conflicts(self, case: CaseRec, guarantees: dict) -> list[dict]:
        conflicts: list[dict] = []
        wants_whole = guarantees["whole_batch"] is not None
        for other in self.cases.values():
            if other.case_id == case.case_id or other.status != "open":
                continue
            overlap = sorted(set(case.pieces) & set(other.pieces))
            if not overlap:
                continue
            other_whole = (other.plan is not None
                           and other.guarantees.get("whole_batch") is not None)
            if wants_whole or other_whole:
                conflicts.append({
                    "with_case": other.case_id,
                    "pieces": overlap,
                    "reason": "whole-carton guarantee cannot share a piece with a separate order",
                })
        return conflicts

    def _guarantee_verdict(self, case: CaseRec,
                          guarantees: dict) -> tuple[list[dict], list[dict]]:
        offered: list[dict] = []
        refused: list[dict] = []
        if guarantees["whole_batch"]:
            offered.append({"guarantee": "whole_batch", "pieces": list(case.pieces),
                            "carton": guarantees["whole_batch"]["carton"]})
        for piece, detail in guarantees["initial_seal"].items():
            offered.append({"guarantee": "initial_seal", "piece": piece,
                            "box": detail["box"], "seal": detail["seal"]})
        covered_by_box = set(guarantees["initial_seal"])
        # Pieces left in the cabinet (or carried only as loose carton content)
        # have no independently verifiable inner-box proof.
        unattested = set(case.pieces) - covered_by_box
        if not guarantees["whole_batch"]:
            for piece in sorted(unattested):
                refused.append({"guarantee": "initial_seal", "piece": piece,
                                "reason": "no independently sealed inner box in the plan"})
        if not guarantees["whole_batch"] and case.service == "whole_batch":
            refused.append({"guarantee": "whole_batch",
                            "reason": "plan has no intact outer carton holding every piece"})
        return offered, refused

    def commit_plan(self, plan: dict) -> list[StoredEvent]:
        case, sealings, seals_used, guarantees, unpacked = self._validate_plan(plan)
        conflicts = self._conflicts(case, guarantees)
        if conflicts:
            raise CustodyError(f"plan conflicts with open commissions: {conflicts}")
        committed: list[StoredEvent] = []
        # All validation passed: append the packing tree in physical order.
        for step in sealings:
            if "pieces" in step:
                committed.append(self._append({
                    "type": "seal_applied", "seal_id": step["seal"],
                    "container": step["container"], "case_id": case.case_id}))
                committed.append(self._append({
                    "type": "pieces_boxed", "box": step["container"],
                    "pieces": step["pieces"], "case_id": case.case_id}))
        for step in sealings:
            if "pieces" in step:
                continue
            committed.append(self._append({
                "type": "seal_applied", "seal_id": step["seal"],
                "container": step["container"], "case_id": case.case_id}))
            for box in step.get("boxes", []):
                committed.append(self._append({
                    "type": "box_loaded", "carton": step["container"], "box": box,
                    "case_id": case.case_id}))
            if step.get("loose"):
                committed.append(self._append({
                    "type": "loose_boxed", "carton": step["container"],
                    "pieces": step["loose"], "case_id": case.case_id}))
        committed.append(self._append({
            "type": "plan_committed", "case_id": case.case_id,
            "plan": plan, "seal_ids": seals_used, "guarantees": guarantees}))
        return committed

    # ------------------------------------------------------------------ #
    # Authorization and legal holds
    # ------------------------------------------------------------------ #
    def grant_authorization(self, auth_id: str, case_id: str, target: str,
                            mode: str, to_party: str | None = None) -> StoredEvent:
        case = self._open_case(case_id)
        if auth_id in self.auths:
            raise CustodyError(f"authorization {auth_id} already exists")
        if mode not in AUTH_MODES:
            raise CustodyError(f"authorization mode must be one of {sorted(AUTH_MODES)}")
        if target not in self.containers and target not in self.pieces:
            raise CustodyError(f"authorization target {target} does not exist")
        return self._append({
            "type": "authorization_granted", "auth_id": auth_id, "case_id": case_id,
            "owner": case.owner, "present": True, "target": target, "mode": mode,
            "to_party": to_party or case.owner,
        })

    def place_hold(self, hold_id: str, case_id: str, instruction: str) -> StoredEvent:
        self._open_case(case_id)
        if hold_id in self.holds:
            raise CustodyError(f"hold {hold_id} already exists")
        return self._append({"type": "hold_placed", "hold_id": hold_id,
                             "case_id": case_id, "instruction": instruction})

    def release_hold(self, hold_id: str) -> StoredEvent:
        if hold_id not in self.holds or not self.holds[hold_id].active:
            raise CustodyError(f"hold {hold_id} is not active")
        return self._append({"type": "hold_released", "hold_id": hold_id,
                             "case_id": self.holds[hold_id].case_id})

    def _active_hold_on(self, case_ids: set[str]) -> HoldRec | None:
        for hold in self.holds.values():
            if hold.active and hold.case_id in case_ids:
                return hold
        return None

    def _cases_touching(self, container_id: str) -> set[str]:
        result = set()
        for case in self.cases.values():
            if case.plan is None:
                continue
            for step in case.plan["sealings"]:
                if step["container"] == container_id:
                    result.add(case.case_id)
                if step.get("boxes") and container_id in step["boxes"]:
                    result.add(case.case_id)
        return result

    def _use_auth(self, auth_id: str, case_id: str, targets: set[str], mode: str) -> AuthRec:
        if auth_id not in self.auths:
            raise CustodyError(f"authorization {auth_id} does not exist")
        auth = self.auths[auth_id]
        if auth.consumed:
            raise CustodyError(f"authorization {auth_id} was already used")
        if auth.case_id != case_id:
            raise CustodyError(f"authorization {auth_id} belongs to another case")
        if auth.mode != mode:
            raise CustodyError(f"authorization {auth_id} permits {auth.mode}, not {mode}")
        if auth.target not in targets:
            raise CustodyError(f"authorization {auth_id} target {auth.target} cannot open this")
        auth.consumed = True
        return auth

    # ------------------------------------------------------------------ #
    # Opening, resealing and handover
    # ------------------------------------------------------------------ #
    def _open_case(self, case_id: str) -> CaseRec:
        if case_id not in self.cases:
            raise CustodyError(f"case {case_id} is not registered")
        case = self.cases[case_id]
        if case.status != "open":
            raise CustodyError(f"case {case_id} is {case.status}")
        return case

    def _pieces_inside(self, container: ContainerRec) -> list[str]:
        if container.kind == "box":
            return list(container.pieces)
        pieces = list(container.pieces)
        for box_id in container.boxes:
            pieces.extend(self.containers[box_id].pieces)
        return pieces

    def open_carton(self, carton_id: str, case_id: str, actor: str, auth_id: str) -> StoredEvent:
        case = self._open_case(case_id)
        carton = self._require_container(carton_id, "carton")
        hold = self._active_hold_on(self._cases_touching(carton_id))
        if hold is not None:
            raise CustodyError(
                f"hold {hold.hold_id} ({hold.instruction}) must be resolved first; "
                "an outbound card cannot override it")
        if carton.seal is None:
            raise CustodyError(f"carton {carton_id} is already open")
        self._use_auth(auth_id, case_id, {carton_id}, "open")
        seal_id = carton.seal
        return self._append({"type": "carton_opened", "carton": carton_id, "seal_id": seal_id,
                             "case_id": case_id, "actor": actor, "auth_id": auth_id})

    def open_box(self, box_id: str, case_id: str, actor: str, auth_id: str) -> StoredEvent:
        case = self._open_case(case_id)
        box = self._require_container(box_id, "box")
        hold = self._active_hold_on(self._cases_touching(box_id))
        if hold is not None:
            raise CustodyError(
                f"hold {hold.hold_id} ({hold.instruction}) must be resolved first; "
                "an outbound card cannot override it")
        if box.seal is None:
            raise CustodyError(f"box {box_id} has no intact seal")
        if box.location != "cabinet":
            outer = self.containers[box.location]
            if outer.seal is not None:
                raise CustodyError(
                    f"box {box_id} sits inside sealed carton {outer.container_id}; "
                    "open the carton first")
        targets = {box_id, *box.pieces}
        self._use_auth(auth_id, case_id, targets, "open")
        seal_id = box.seal
        return self._append({"type": "box_opened", "box": box_id, "seal_id": seal_id,
                             "case_id": case_id, "actor": actor, "auth_id": auth_id})

    def reseal(self, container_id: str, new_seal: str, case_id: str, actor: str) -> StoredEvent:
        self._open_case(case_id)
        container = self.containers[container_id]
        if container.seal is not None:
            raise CustodyError(f"container {container_id} is still sealed; open it first")
        self._check_fresh_seal(new_seal)
        old_seals = [
            stored for stored in self.journal.events
            if stored.payload.get("case_id") == case_id and (
                (stored.payload.get("type") == "carton_opened"
                 and stored.payload.get("carton") == container_id)
                or (stored.payload.get("type") == "box_opened"
                    and stored.payload.get("box") == container_id))
        ]
        replaced = old_seals[-1].payload["seal_id"] if old_seals else None
        return self._append({"type": "seal_reapplied", "container": container_id,
                             "seal_id": new_seal, "replaced_seal": replaced,
                             "case_id": case_id, "actor": actor})

    def _require_container(self, container_id: str, kind: str) -> ContainerRec:
        if container_id not in self.containers:
            raise CustodyError(f"container {container_id} does not exist")
        container = self.containers[container_id]
        if container.kind != kind:
            raise CustodyError(f"{container_id} is a {container.kind}, not a {kind}")
        return container

    def _reachable(self, piece: str) -> tuple[bool, str]:
        rec = self.pieces[piece]
        if rec.location == "held":
            return False, "piece already handed out"
        if rec.location == "cabinet":
            return True, "cabinet"
        if rec.location == "box":
            box = self.containers[rec.container]
            if box.seal is not None:
                return False, f"sealed box {box.container_id} must be opened"
            return True, f"open box {box.container_id}"
        carton = self.containers[rec.container]
        if carton.seal is not None:
            return False, f"sealed carton {carton.container_id} must be opened"
        return True, f"open carton {carton.container_id}"

    def handover(self, piece: str, case_id: str, actor: str,
                 auth_id: str, to_party: str | None = None) -> StoredEvent:
        case = self._open_case(case_id)
        if piece not in case.pieces:
            raise CustodyError(f"piece {piece} is not part of case {case_id}")
        hold = self._active_hold_on({case_id})
        if hold is not None:
            raise CustodyError(f"hold {hold.hold_id} blocks handover until resolved")
        reachable, why = self._reachable(piece)
        if not reachable:
            raise CustodyError(f"piece {piece} is not reachable: {why}")
        auth = self._use_auth(auth_id, case_id, {piece}, "open")
        return self._append({"type": "piece_handover", "piece": piece, "case_id": case_id,
                             "actor": actor, "auth_id": auth_id,
                             "to_party": to_party or auth.to_party})

    def deliver_unopened(self, case_id: str, piece: str, actor: str,
                         auth_id: str, to_party: str | None = None) -> list[StoredEvent]:
        """Deliver for authentication without breaking the seal attesting the piece."""
        case = self._open_case(case_id)
        hold = self._active_hold_on({case_id})
        if hold is not None:
            raise CustodyError(f"hold {hold.hold_id} blocks delivery until resolved")
        basis = self._attesting_segment(case_id, piece)
        if basis is None:
            raise CustodyError(
                f"no continuous sealed custody segment attests {piece}; "
                "it cannot leave as an original-sealed unit")
        # The owner may have authorized either the piece itself or the sealed
        # box/carton whose intact seal is doing the attestation.
        targets = {piece, basis.get("box"), basis.get("carton")} - {None}
        auth = self._use_auth(auth_id, case_id, targets, "unopened")
        events = [self._append({
            "type": "unopened_authenticated", "case_id": case_id, "piece": piece,
            "basis": basis, "actor": actor, "auth_id": auth_id})]
        events.append(self._append({
            "type": "piece_handover", "piece": piece, "case_id": case_id,
            "actor": actor, "auth_id": auth_id,
            "to_party": to_party or auth.to_party}))
        return events

    def close_case(self, case_id: str) -> StoredEvent:
        self._open_case(case_id)
        if any(h.active for h in self.holds.values() if h.case_id == case_id):
            raise CustodyError("case still has an active hold")
        return self._append({"type": "case_closed", "case_id": case_id})

    # ------------------------------------------------------------------ #
    # Chain-of-custody reasoning
    # ------------------------------------------------------------------ #
    def _attesting_segment(self, case_id: str, piece: str) -> dict | None:
        case = self.cases[case_id]
        initial = case.guarantees.get("initial_seal", {}).get(piece)
        if initial and self._initial_seal_alive(initial):
            return {"guarantee": "initial_seal", "box": initial["box"], "seal": initial["seal"]}
        whole = case.guarantees.get("whole_batch")
        if whole and self._whole_batch_alive(whole):
            return {"guarantee": "whole_batch", "carton": whole["carton"],
                    "seal": whole["seal"]}
        return None

    def _initial_seal_alive(self, detail: dict) -> bool:
        box = self.containers[detail["box"]]
        seal = self.seals[detail["seal"]]
        # The original seal must still be on the box and the membership set
        # must be exactly the set packed when the guarantee was granted.
        return (box.seal == detail["seal"] and seal.status == "applied"
                and self.pieces_in_container(detail["box"]) == box.original_members)

    def _whole_batch_alive(self, detail: dict) -> bool:
        carton = self.containers[detail["carton"]]
        seal = self.seals[detail["seal"]]
        members = sorted(carton.pieces + [p for b in carton.boxes
                                          for p in self.containers[b].pieces])
        return (carton.seal == detail["seal"] and seal.status == "applied"
                and members == sorted(carton.original_members))

    def pieces_in_container(self, container_id: str) -> list[str]:
        return self._pieces_inside(self.containers[container_id])

    def trace_piece(self, piece: str) -> dict:
        """Every custody segment a release can cite, oldest first."""
        if piece not in self.pieces:
            raise CustodyError(f"piece {piece} is not registered")
        rec = self.pieces[piece]
        segments: list[dict] = []
        box_seg: dict | None = None
        carton_seg: dict | None = None
        for seq, kind, detail in rec.history:
            if kind == "boxed":
                box_seg = {"basis": "box_seal", "container": detail["box"],
                           "seal": detail["seal"], "from_event": seq,
                           "to_event": None, "broken": False}
                segments.append(box_seg)
            elif kind == "loose_boxed":
                carton_seg = {"basis": "carton_seal", "container": detail["carton"],
                              "seal": detail["seal"], "from_event": seq,
                              "to_event": None, "broken": False}
                segments.append(carton_seg)
            elif kind == "loaded":
                carton_seg = {"basis": "carton_seal", "container": detail["carton"],
                              "seal": detail["seal"], "from_event": seq,
                              "to_event": None, "broken": False}
                segments.append(carton_seg)
            elif kind == "carton_open":
                if carton_seg is not None:
                    carton_seg["to_event"] = seq
                    carton_seg["broken"] = True
                    carton_seg = None
                segments.append({"basis": "open_carton", "container": detail["carton"],
                                 "from_event": seq, "to_event": None})
            elif kind == "box_open":
                if box_seg is not None:
                    box_seg["to_event"] = seq
                    box_seg["broken"] = True
                    box_seg = None
                segments.append({"basis": "open_box", "container": detail["box"],
                                 "from_event": seq, "to_event": None})
            elif kind == "resealed":
                segments.append({"basis": "reseal", "container": detail["container"],
                                 "seal": detail["seal"], "replaced": detail["replaced"],
                                 "from_event": seq, "to_event": None,
                                 "broken": self.seals[detail["seal"]].status == "broken"})
            elif kind == "handover":
                for seg in segments:
                    if seg["to_event"] is None and seg["basis"] != "handover":
                        seg["to_event"] = seq
                segments.append({"basis": "handover", "holder": detail["to_party"],
                                 "from_event": seq, "to_event": None})
        current = {"location": rec.location, "container": rec.container, "holder": rec.holder}
        return {"piece": piece, "segments": segments, "current": current}

    def guarantee_status(self, case_id: str) -> dict:
        case = self.cases[case_id]
        result = {"whole_batch": None, "initial_seal": {}}
        whole = case.guarantees.get("whole_batch")
        if whole is not None:
            alive = self._whole_batch_alive(whole)
            result["whole_batch"] = {**whole, "alive": alive,
                                     "broken_at": None if alive else self.seals[whole["seal"]].broken_seq}
        for piece, detail in case.guarantees.get("initial_seal", {}).items():
            alive = self._initial_seal_alive(detail)
            result["initial_seal"][piece] = {
                **detail, "alive": alive,
                "broken_at": None if alive else self.seals[detail["seal"]].broken_seq}
        return result

    def original_release_check(self, case_id: str, piece: str) -> dict:
        """What release can honestly promise for one piece, and on which facts."""
        case = self.cases[case_id]
        basis = self._attesting_segment(case_id, piece)
        reachable, why = self._reachable(piece)
        hold = self._active_hold_on({case_id})
        return {
            "case_id": case_id,
            "piece": piece,
            "unopened_release_possible": basis is not None and hold is None,
            "open_release_possible": reachable and hold is None,
            "attesting_basis": basis,
            "physical_access": why,
            "blocked_by_hold": None if hold is None
            else {"hold_id": hold.hold_id, "instruction": hold.instruction},
        }

    def case_report(self, case_id: str) -> dict:
        """Read-only view usable from any other owner's counter: cross-case lookup."""
        if case_id not in self.cases:
            raise CustodyError(f"case {case_id} is not registered")
        case = self.cases[case_id]
        return {
            "case_id": case_id,
            "status": case.status,
            "service": case.service,
            "owner": case.owner,
            "pieces": list(case.pieces),
            "active_holds": [h.hold_id for h in self.holds.values()
                             if h.active and h.case_id == case_id],
            "guarantees": self.guarantee_status(case_id),
            "release_checks": {piece: self.original_release_check(case_id, piece)
                               for piece in case.pieces},
            "traces": {piece: self.trace_piece(piece) for piece in case.pieces},
        }
