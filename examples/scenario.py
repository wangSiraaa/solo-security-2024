"""Executable narrative for every rule in the sample-room brief.

Run with:  python3 -m examples.scenario   (from the repository root)

The script uses in-memory journals with a fixed clock so the printed facts are
deterministic.  Each section mirrors one paragraph of the brief and prints the
verdict the clerk actually gets, including the refusals.
"""

from changebook.custody import CustodyEngine, CustodyError
from changebook.ledger import Journal
from changebook.room import Room, Piece

ROOM = Room(
    room_id="sample-hall-A",
    pieces={
        "P1": Piece("P1", "plastic_demo", "buyer-jia"),
        "P2": Piece("P2", "plastic_demo", "buyer-yi"),
        "P3": Piece("P3", "plastic_demo", "buyer-bing"),
    },
    containers={"BX-1": "box", "BX-2": "box", "BX-3": "box",
                "CT-1": "carton", "CT-2": "carton"},
    available_seals=frozenset({"WS-01", "WS-02", "WS-03", "WS-04", "WS-05"}),
    seal_budget=2,
)

TICKS = [f"2026-12-02T09:{minute:02d}:00+00:00" for minute in range(60)]


class Clock:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> str:
        value = TICKS[min(self.n, len(TICKS) - 1)]
        self.n += 1
        return value


def heading(title: str) -> None:
    print(f"\n=== {title} ===")


def show(label: str, value: object) -> None:
    print(f"  {label}: {value}")


def expect_failure(label: str, fn) -> None:
    try:
        fn()
    except CustodyError as error:
        show(f"REFUSED {label}", str(error))
        return
    raise AssertionError(f"{label} should have been refused")


def section_ordinary_proof() -> None:
    heading("1. Ordinary single-piece proof order: boxed with a witness seal, owner present")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-ORD", "buyer-ding", "ordinary_proof", ["P1"])
    plan = {"case_id": "CASE-ORD",
            "sealings": [{"container": "BX-1", "seal": "WS-01", "pieces": ["P1"]}]}
    show("plan preview", engine.preview_plan(plan)["guarantees_offered"])
    engine.commit_plan(plan)
    engine.grant_authorization("A-OPEN", "CASE-ORD", "BX-1", "open")
    engine.open_box("BX-1", "CASE-ORD", "clerk-wang", "A-OPEN")
    engine.grant_authorization("A-HAND", "CASE-ORD", "P1", "open")
    engine.handover("P1", "CASE-ORD", "clerk-wang", "A-HAND")
    show("P1 holder", engine.pieces["P1"].holder)
    show("WS-01 status", engine.seals["WS-01"].status)
    expect_failure("reusing the spent seal",
                   lambda: engine.reseal("BX-1", "WS-01", "CASE-ORD", "clerk-wang"))


def section_rewritten_history() -> None:
    heading("2. Rewritten history: outer seal opened in transit, no separate seal on the box")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-TAMP", "buyer-ding", "ordinary_proof", ["P1"])
    # The piece rode loose inside the carton: no independent inner-box seal exists.
    plan = {"case_id": "CASE-TAMP",
            "sealings": [{"container": "CT-1", "seal": "WS-01", "loose": ["P1"]}]}
    engine.commit_plan(plan)
    engine.grant_authorization("A-CARTON", "CASE-TAMP", "CT-1", "open")
    engine.open_carton("CT-1", "CASE-TAMP", "transit-clerk", "A-CARTON")
    engine.reseal("CT-1", "WS-02", "CASE-TAMP", "clerk-wang")
    check = engine.original_release_check("CASE-TAMP", "P1")
    show("can it leave as original-sealed single unit?", check["unopened_release_possible"])
    show("attesting basis after the break", check["attesting_basis"])
    trace = engine.trace_piece("P1")
    show("custody segments", [segment["basis"] for segment in trace["segments"]])
    show("licence still says original carton, but guarantee alive?",
         engine.guarantee_status("CASE-TAMP")["whole_batch"]["alive"])


def section_legal_hold() -> None:
    heading("3. Legal hold: a lodged 'do not touch this original seal' blocks the outbound card")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-HOLD", "buyer-ding", "ordinary_proof", ["P1"])
    plan = {"case_id": "CASE-HOLD",
            "sealings": [{"container": "BX-1", "seal": "WS-01", "pieces": ["P1"]}]}
    engine.commit_plan(plan)
    engine.place_hold("HOLD-1", "CASE-HOLD", "暂不准动这一原封")
    engine.grant_authorization("A-OPEN", "CASE-HOLD", "BX-1", "open")
    expect_failure("opening while hold active",
                   lambda: engine.open_box("BX-1", "CASE-HOLD", "clerk-wang", "A-OPEN"))
    expect_failure("handover while hold active",
                   lambda: (engine.grant_authorization("A-HAND", "CASE-HOLD", "P1", "open"),
                            engine.handover("P1", "CASE-HOLD", "clerk-wang", "A-HAND")))
    engine.release_hold("HOLD-1")
    engine.open_box("BX-1", "CASE-HOLD", "clerk-wang", "A-OPEN")
    show("opening after release succeeds; WS-01", engine.seals["WS-01"].status)


def section_outer_vs_inner() -> None:
    heading("4. Outer carton opened; the separately sealed inner box stays an unopened unit")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-NEST", "buyer-jia", "single_initial", ["P1", "P2"])
    plan = {"case_id": "CASE-NEST", "sealings": [
        {"container": "BX-1", "seal": "WS-01", "pieces": ["P1"]},
        {"container": "CT-1", "seal": "WS-02", "boxes": ["BX-1"], "loose": ["P2"]},
    ]}
    engine.commit_plan(plan)
    engine.grant_authorization("A-CARTON", "CASE-NEST", "CT-1", "open")
    engine.open_carton("CT-1", "CASE-NEST", "clerk-wang", "A-CARTON")
    show("carton seal broken", engine.seals["WS-02"].status)
    show("inner-box seal still intact", engine.seals["WS-01"].status)
    show("P1 initial-seal guarantee alive",
         engine.guarantee_status("CASE-NEST")["initial_seal"]["P1"]["alive"])
    show("whole-batch guarantee alive",
         engine.guarantee_status("CASE-NEST")["whole_batch"]["alive"])
    show("P1 still deliverable unopened",
         engine.original_release_check("CASE-NEST", "P1")["unopened_release_possible"])
    expect_failure("loading an unsealed box into a carton", lambda: _unsealed_box_load())


def _unsealed_box_load() -> None:
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-BAD", "buyer-jia", "single_initial", ["P1"])
    # BX-1 carries no seal of its own before being loaded.
    engine.commit_plan({"case_id": "CASE-BAD", "sealings": [
        {"container": "CT-1", "seal": "WS-01", "boxes": ["BX-1"]},
    ]})


def section_two_seal_shift() -> None:
    heading("5. The two-seal shift: four commitments on the desk, only two verifiable seals")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    # Both commissions land on the desk at shift start.
    engine.register_commission("CASE-JIA", "buyer-jia", "whole_batch",
                               ["P1", "P2", "P3"], "whole-group authentication, original packing")
    engine.register_commission("CASE-YI", "buyer-yi", "single_initial",
                               ["P1", "P2", "P3"], "take one inner box out mid-shift")

    whole_plan = {"case_id": "CASE-JIA", "sealings": [
        {"container": "CT-1", "seal": "WS-01", "loose": ["P1", "P2", "P3"]}]}
    split_plan = {"case_id": "CASE-YI", "sealings": [
        {"container": "BX-1", "seal": "WS-01", "pieces": ["P1"]},
        {"container": "BX-2", "seal": "WS-02", "pieces": ["P2"]}]}

    show("whole-carton plan preview", engine.preview_plan(whole_plan)["guarantees_offered"])
    split_preview = engine.preview_plan(split_plan)
    show("split plan offered", split_preview["guarantees_offered"])
    show("split plan refused", split_preview["guarantees_refused"])

    # The developer chooses the split commitment: yi's removable box plus P2's
    # own initial-seal proof.  The whole-group and P3's independent seal cannot
    # both be honoured, so they are recorded as not taken.
    engine.commit_plan(split_plan)
    engine.refuse_commission("CASE-JIA",
                             "whole-carton guarantee conflicts with separate inner-box orders; "
                             "only two verifiable seals this shift")
    show("CASE-JIA status", engine.cases["CASE-JIA"].status)
    show("CASE-YI whole-batch guarantee", engine.guarantee_status("CASE-YI")["whole_batch"])

    # Halfway through the shift yi arrives with the contract and takes P1.
    engine.grant_authorization("A-BOX", "CASE-YI", "BX-1", "open")
    engine.open_box("BX-1", "CASE-YI", "clerk-wang", "A-BOX")
    engine.grant_authorization("A-P1", "CASE-YI", "P1", "open", to_party="buyer-yi")
    engine.handover("P1", "CASE-YI", "clerk-wang", "A-P1", to_party="buyer-yi")
    show("who can now read a piece sample", engine.pieces["P1"].holder)

    # Later jia arrives with the original number and inspects the counter from
    # another person's case number: cross-case lookup.
    report = engine.case_report("CASE-YI")
    show("P1 initial-seal still alive?", report["guarantees"]["initial_seal"]["P1"]["alive"])
    show("P2 initial-seal still alive?", report["guarantees"]["initial_seal"]["P2"]["alive"])
    jia_report = engine.case_report("CASE-JIA")
    show("jia's whole-group guarantee available?", jia_report["status"] == "open")
    show("seals spent on the shift", sorted(engine.seals))

    expect_failure("a third independently sealed box (budget exhausted)", lambda: _third_seal(engine))


def _third_seal(engine: CustodyEngine) -> None:
    engine.register_commission("CASE-BING", "buyer-bing", "single_initial", ["P3"])
    engine.commit_plan({"case_id": "CASE-BING", "sealings": [
        {"container": "BX-3", "seal": "WS-03", "pieces": ["P3"]}]})


def section_incompatible_timing() -> None:
    heading("6. Whole-carton first: a single-piece order cannot break the whole-group evidence")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-JIA2", "buyer-jia", "whole_batch",
                               ["P1", "P2", "P3"])
    engine.commit_plan({"case_id": "CASE-JIA2", "sealings": [
        {"container": "CT-1", "seal": "WS-01", "loose": ["P1", "P2", "P3"]}]})
    engine.register_commission("CASE-YI2", "buyer-yi", "single_initial", ["P1"])
    preview = engine.preview_plan({"case_id": "CASE-YI2", "sealings": [
        {"container": "BX-1", "seal": "WS-02", "pieces": ["P1"]}]})
    show("conflicts reported", preview["conflicts"])
    expect_failure("committing the conflicting single-piece plan",
                   lambda: engine.commit_plan({"case_id": "CASE-YI2", "sealings": [
                       {"container": "BX-1", "seal": "WS-02", "pieces": ["P1"]}]}))
    engine.refuse_commission("CASE-YI2", "not taken this shift: whole-carton evidence stands")
    show("refused order recorded", engine.cases["CASE-YI2"].status)


def section_rerun() -> None:
    heading("7. Rerun: new packing tree, a genuinely broken record, new authorization; no re-sticker")
    engine = CustodyEngine(ROOM, Journal(), Clock())
    engine.register_commission("CASE-OLD", "buyer-jia", "ordinary_proof", ["P1"])
    engine.commit_plan({"case_id": "CASE-OLD", "sealings": [
        {"container": "BX-1", "seal": "WS-01", "pieces": ["P1"]}]})
    engine.grant_authorization("A-OLD", "CASE-OLD", "BX-1", "open")
    engine.open_box("BX-1", "CASE-OLD", "clerk-wang", "A-OLD")
    engine.grant_authorization("A-OLD-H", "CASE-OLD", "P1", "open")
    engine.handover("P1", "CASE-OLD", "clerk-wang", "A-OLD-H")
    engine.close_case("CASE-OLD")

    expect_failure("reusing the old case number", lambda: engine.register_commission(
        "CASE-OLD", "buyer-jia", "ordinary_proof", ["P2"]))
    engine.register_commission("CASE-NEW", "buyer-jia", "ordinary_proof", ["P2"])
    expect_failure("reusing the old seal number on the new tree",
                   lambda: engine.commit_plan({"case_id": "CASE-NEW", "sealings": [
                       {"container": "BX-2", "seal": "WS-01", "pieces": ["P2"]}]}))
    engine.commit_plan({"case_id": "CASE-NEW", "sealings": [
        {"container": "BX-2", "seal": "WS-02", "pieces": ["P2"]}]})
    engine.grant_authorization("A-NEW", "CASE-NEW", "BX-2", "unopened")
    events = engine.deliver_unopened("CASE-NEW", "P2", "clerk-wang", "A-NEW")
    show("unopened delivery events", [event.payload["type"] for event in events])
    show("old broken record still in the journal",
         [event.payload["type"] for event in engine.journal.events
          if event.payload.get("seal_id") == "WS-01"])
    engine.journal.verify()
    show("hash chain after rerun", "intact")


def main() -> None:
    section_ordinary_proof()
    section_rewritten_history()
    section_legal_hold()
    section_outer_vs_inner()
    section_two_seal_shift()
    section_incompatible_timing()
    section_rerun()
    print("\nAll narrative sections completed.")


if __name__ == "__main__":
    main()
