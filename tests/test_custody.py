"""Regression tests for the custody rules."""

import tempfile
import unittest
from pathlib import Path

from changebook.custody import CustodyEngine, CustodyError
from changebook.ledger import FileJournal, Journal, TamperError
from changebook.room import Room, Piece


def make_room(budget: int = 2) -> Room:
    return Room(
        room_id="test-room",
        pieces={
            "P1": Piece("P1", "plastic_demo", "jia"),
            "P2": Piece("P2", "plastic_demo", "yi"),
            "P3": Piece("P3", "plastic_demo", "bing"),
        },
        containers={"BX-1": "box", "BX-2": "box", "BX-3": "box",
                    "CT-1": "carton", "CT-2": "carton"},
        available_seals=frozenset({"S1", "S2", "S3", "S4"}),
        seal_budget=budget,
    )


def engine(budget: int = 2) -> CustodyEngine:
    return CustodyEngine(make_room(budget), Journal(), clock=lambda: "2026-12-02T00:00:00+00:00")


class SealLifecycleTests(unittest.TestCase):
    def test_broken_seal_can_never_be_reissued(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "C1", "BX-1", "open")
        e.open_box("BX-1", "C1", "clerk", "A1")
        with self.assertRaisesRegex(CustodyError, "already witnessed"):
            e.reseal("BX-1", "S1", "C1", "clerk")
        e.reseal("BX-1", "S2", "C1", "clerk")
        self.assertEqual(e.seals["S2"].status, "applied")
        self.assertEqual(e.seals["S1"].status, "broken")

    def test_seal_reapply_requires_open_container(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        with self.assertRaisesRegex(CustodyError, "still sealed"):
            e.reseal("BX-1", "S2", "C1", "clerk")

    def test_unknown_seal_stock_rejected(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        with self.assertRaisesRegex(CustodyError, "seal stock"):
            e.commit_plan({"case_id": "C1", "sealings": [
                {"container": "BX-1", "seal": "NOPE", "pieces": ["P1"]}]})


class PackingTreeTests(unittest.TestCase):
    def test_inner_box_must_be_sealed_before_loading(self):
        e = engine()
        e.register_commission("C1", "jia", "single_initial", ["P1"])
        with self.assertRaisesRegex(CustodyError, "own valid seal"):
            e.commit_plan({"case_id": "C1", "sealings": [
                {"container": "CT-1", "seal": "S1", "boxes": ["BX-1"]}]})

    def test_plan_must_not_pack_same_piece_twice(self):
        e = engine()
        e.register_commission("C1", "jia", "single_initial", ["P1"])
        with self.assertRaisesRegex(CustodyError, "packed twice"):
            e.commit_plan({"case_id": "C1", "sealings": [
                {"container": "BX-1", "seal": "S1", "pieces": ["P1"]},
                {"container": "BX-2", "seal": "S2", "pieces": ["P1"]}]})

    def test_only_plastic_demo_pieces_accepted(self):
        import json
        import tempfile
        from pathlib import Path
        from changebook.room import load
        data = {
            "room_id": "r",
            "available_seals": ["S1"],
            "seal_budget": 1,
            "pieces": [{"code": "X", "kind": "metal", "owner": "jia"}],
            "containers": {"BX-1": "box"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "room.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "plastic_demo"):
                load(path)

    def test_nested_commit_records_physical_order(self):
        e = engine()
        e.register_commission("C1", "jia", "single_initial", ["P1", "P2"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]},
            {"container": "CT-1", "seal": "S2", "boxes": ["BX-1"], "loose": ["P2"]}]})
        kinds = [event.payload["type"] for event in e.journal.events]
        self.assertLess(kinds.index("seal_applied"), kinds.index("pieces_boxed"))
        self.assertLess(kinds.index("pieces_boxed"), kinds.index("box_loaded"))
        self.assertEqual(e.containers["BX-1"].location, "CT-1")


class OuterInnerTests(unittest.TestCase):
    def _nested(self):
        e = engine()
        e.register_commission("C1", "jia", "single_initial", ["P1", "P2"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]},
            {"container": "CT-1", "seal": "S2", "boxes": ["BX-1"], "loose": ["P2"]}]})
        return e

    def test_opening_carton_does_not_open_inner_box(self):
        e = self._nested()
        e.grant_authorization("A1", "C1", "CT-1", "open")
        e.open_carton("CT-1", "C1", "clerk", "A1")
        self.assertEqual(e.seals["S2"].status, "broken")
        self.assertEqual(e.seals["S1"].status, "applied")
        status = e.guarantee_status("C1")
        self.assertTrue(status["initial_seal"]["P1"]["alive"])
        self.assertFalse(status["whole_batch"]["alive"])
        self.assertTrue(e.original_release_check("C1", "P1")["unopened_release_possible"])

    def test_cannot_open_inner_box_inside_sealed_carton(self):
        e = self._nested()
        e.grant_authorization("A1", "C1", "BX-1", "open")
        with self.assertRaisesRegex(CustodyError, "open the carton first"):
            e.open_box("BX-1", "C1", "clerk", "A1")


class GuaranteeTests(unittest.TestCase):
    def test_whole_batch_guarantee_dies_with_carton_seal(self):
        e = engine()
        e.register_commission("C1", "jia", "whole_batch", ["P1", "P2", "P3"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "CT-1", "seal": "S1", "loose": ["P1", "P2", "P3"]}]})
        self.assertTrue(e.guarantee_status("C1")["whole_batch"]["alive"])
        e.grant_authorization("A1", "C1", "CT-1", "open")
        e.open_carton("CT-1", "C1", "clerk", "A1")
        e.reseal("CT-1", "S2", "C1", "clerk")
        self.assertFalse(e.guarantee_status("C1")["whole_batch"]["alive"])
        check = e.original_release_check("C1", "P1")
        self.assertFalse(check["unopened_release_possible"])
        self.assertIsNone(check["attesting_basis"])

    def test_reseal_starts_new_segment_not_old_evidence(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "C1", "BX-1", "open")
        e.open_box("BX-1", "C1", "clerk", "A1")
        e.reseal("BX-1", "S2", "C1", "clerk")
        bases = [segment["basis"] for segment in e.trace_piece("P1")["segments"]]
        self.assertEqual(bases, ["box_seal", "open_box", "reseal"])
        self.assertIsNone(e.original_release_check("C1", "P1")["attesting_basis"])


class HoldTests(unittest.TestCase):
    def test_hold_blocks_open_and_handover_until_released(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.place_hold("H1", "C1", "暂不准动这一原封")
        e.grant_authorization("A1", "C1", "BX-1", "open")
        with self.assertRaisesRegex(CustodyError, "hold H1"):
            e.open_box("BX-1", "C1", "clerk", "A1")
        e.release_hold("H1")
        e.open_box("BX-1", "C1", "clerk", "A1")
        self.assertEqual(e.seals["S1"].status, "broken")

    def test_cannot_close_case_with_active_hold(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.place_hold("H1", "C1", "x")
        with self.assertRaisesRegex(CustodyError, "active hold"):
            e.close_case("C1")


class AuthorizationTests(unittest.TestCase):
    def test_authorization_is_single_use_and_must_match_target(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "C1", "BX-1", "open")
        # A1 names BX-1, so it cannot be spent on a different sealed box.
        with self.assertRaisesRegex(CustodyError, "cannot open"):
            e._use_auth("A1", "C1", {"BX-2"}, "open")
        e.open_box("BX-1", "C1", "clerk", "A1")
        # The authorization is single-use even when the physical check fires first.
        with self.assertRaisesRegex(CustodyError, "already used"):
            e._use_auth("A1", "C1", {"BX-1"}, "open")

    def test_wrong_mode_rejected(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.grant_authorization("A1", "C1", "P1", "unopened")
        with self.assertRaisesRegex(CustodyError, "permits unopened"):
            e.handover("P1", "C1", "clerk", "A1")


class ShiftBudgetTests(unittest.TestCase):
    def test_budget_caps_three_seals_on_two_seal_shift(self):
        e = engine(budget=2)
        e.register_commission("C1", "yi", "single_initial", ["P1", "P2", "P3"])
        with self.assertRaisesRegex(CustodyError, "seal_budget|verifiable seals"):
            e.commit_plan({"case_id": "C1", "sealings": [
                {"container": "BX-1", "seal": "S1", "pieces": ["P1"]},
                {"container": "BX-2", "seal": "S2", "pieces": ["P2"]},
                {"container": "BX-3", "seal": "S3", "pieces": ["P3"]}]})

    def test_broken_seal_does_not_return_budget(self):
        e = engine(budget=2)
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "C1", "BX-1", "open")
        e.open_box("BX-1", "C1", "clerk", "A1")
        e.register_commission("C2", "bing", "ordinary_proof", ["P2"])
        e.commit_plan({"case_id": "C2", "sealings": [
            {"container": "BX-2", "seal": "S2", "pieces": ["P2"]}]})
        e.register_commission("C3", "bing", "ordinary_proof", ["P3"])
        with self.assertRaisesRegex(CustodyError, "verifiable seals"):
            e.commit_plan({"case_id": "C3", "sealings": [
                {"container": "BX-3", "seal": "S3", "pieces": ["P3"]}]})

    def test_whole_carton_conflicts_with_separate_order_on_shared_piece(self):
        e = engine(budget=4)
        e.register_commission("CW", "jia", "whole_batch", ["P1", "P2", "P3"])
        e.commit_plan({"case_id": "CW", "sealings": [
            {"container": "CT-1", "seal": "S1", "loose": ["P1", "P2", "P3"]}]})
        e.register_commission("CS", "yi", "single_initial", ["P1"])
        preview = e.preview_plan({"case_id": "CS", "sealings": [
            {"container": "BX-1", "seal": "S2", "pieces": ["P1"]}]})
        self.assertFalse(preview["ok"])
        self.assertEqual(preview["conflicts"][0]["with_case"], "CW")
        with self.assertRaisesRegex(CustodyError, "conflicts"):
            e.commit_plan({"case_id": "CS", "sealings": [
                {"container": "BX-1", "seal": "S2", "pieces": ["P1"]}]})

    def test_small_seals_cannot_attest_never_rearranged_trio(self):
        # Two unrelated box seals only prove two boxes; no whole-batch
        # guarantee is generated without an intact outer carton.
        e = engine(budget=2)
        e.register_commission("C1", "yi", "single_initial", ["P1", "P2", "P3"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]},
            {"container": "BX-2", "seal": "S2", "pieces": ["P2"]}]})
        self.assertIsNone(e.guarantee_status("C1")["whole_batch"])
        self.assertFalse(e.original_release_check("C1", "P3")["unopened_release_possible"])


class DeliveryTests(unittest.TestCase):
    def test_ordinary_proof_open_delivery_succeeds_when_reachable(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "C1", "BX-1", "open")
        e.open_box("BX-1", "C1", "clerk", "A1")
        e.grant_authorization("A2", "C1", "P1", "open")
        e.handover("P1", "C1", "clerk", "A2", to_party="jia")
        self.assertEqual(e.pieces["P1"].holder, "jia")

    def test_unopened_delivery_requires_live_attesting_segment(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.grant_authorization("A1", "C1", "P1", "unopened")
        with self.assertRaisesRegex(CustodyError, "no continuous sealed custody"):
            e.deliver_unopened("C1", "P1", "clerk", "A1")

    def test_unopened_delivery_keeps_seal_intact(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "C1", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "C1", "BX-1", "unopened")
        e.deliver_unopened("C1", "P1", "clerk", "A1", to_party="lab")
        self.assertEqual(e.seals["S1"].status, "applied")
        self.assertEqual(e.pieces["P1"].holder, "lab")


class RerunTests(unittest.TestCase):
    def test_rerun_needs_new_case_and_new_seals(self):
        e = engine(budget=4)
        e.register_commission("OLD", "jia", "ordinary_proof", ["P1"])
        e.commit_plan({"case_id": "OLD", "sealings": [
            {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
        e.grant_authorization("A1", "OLD", "BX-1", "open")
        e.open_box("BX-1", "OLD", "clerk", "A1")
        e.close_case("OLD")
        with self.assertRaisesRegex(CustodyError, "already exists"):
            e.register_commission("OLD", "jia", "ordinary_proof", ["P2"])
        e.register_commission("NEW", "jia", "ordinary_proof", ["P2"])
        with self.assertRaisesRegex(CustodyError, "already witnessed"):
            e.commit_plan({"case_id": "NEW", "sealings": [
                {"container": "BX-2", "seal": "S1", "pieces": ["P2"]}]})
        e.commit_plan({"case_id": "NEW", "sealings": [
            {"container": "BX-2", "seal": "S2", "pieces": ["P2"]}]})
        self.assertTrue(e.guarantee_status("NEW")["initial_seal"]["P2"]["alive"])


class JournalTests(unittest.TestCase):
    def test_file_journal_round_trip_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            e1 = CustodyEngine(make_room(), FileJournal(path))
            e1.register_commission("C1", "jia", "ordinary_proof", ["P1"])
            e1.commit_plan({"case_id": "C1", "sealings": [
                {"container": "BX-1", "seal": "S1", "pieces": ["P1"]}]})
            e2 = CustodyEngine(make_room(), FileJournal(path))
            self.assertEqual(e2.seals["S1"].container, "BX-1")
            lines = path.read_text(encoding="utf-8").splitlines()
            path.write_text(lines[0] + "\n" + lines[1].replace("S1", "S9") + "\n",
                            encoding="utf-8")
            with self.assertRaises(TamperError):
                FileJournal(path)

    def test_verify_passes_on_clean_chain(self):
        e = engine()
        e.register_commission("C1", "jia", "ordinary_proof", ["P1"])
        e.journal.verify()


if __name__ == "__main__":
    unittest.main()
