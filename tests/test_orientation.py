from math import cos, pi, sin
from pathlib import Path
import tempfile
import unittest

from leafprofile.catalog import Store
from leafprofile.desk import Desk, DeskError
from leafprofile.features import describe
from leafprofile.geometry import parse_sketch
from leafprofile.matcher import DIRECTION_CONFLICT, OfflineMatcher, Reference
from leafprofile.measure.sources import MeasurementError, measure_pair
from leafprofile.samples import references, specimen, RECIPES, trials


def drawing(key):
    return next(item["sketch"] for item in trials() if item["id"] == key)


def asymmetric(width, teeth, shoulder, skew):
    """One-sided leaf so that reversing the base-tip axis changes its profile."""
    def half(t):
        return width * sin(pi * t) ** .83 * \
            (1 + shoulder * (1 - 2 * t)) * (1 + skew * (t - .5))

    n = 48
    outline = [[0.0, 0.0]]
    for side, indices in ((1, range(1, n)), (-1, range(n - 1, 0, -1))):
        for i in indices:
            t = i / n
            texture = 1 + teeth * cos(2 * pi * 10 * t)
            outline.append([300 * t, side * 300 * half(t) * texture])
        if side == 1:
            outline.append([300.0, 0.0])
    return {"outline": outline, "base": 0, "tip": n, "veins": []}


class OrientationParsingTests(unittest.TestCase):
    def test_orientation_defaults_to_known_and_round_trips(self):
        raw = drawing("needle")
        self.assertNotIn("orientation", raw)
        sketch = parse_sketch(raw)
        self.assertEqual("known", sketch.orientation)
        self.assertEqual("known", sketch.wire()["orientation"])

    def test_unknown_orientation_accepted_and_reversed_swaps_ends(self):
        sketch = parse_sketch({**drawing("needle"), "orientation": "unknown"})
        self.assertEqual("unknown", sketch.orientation)
        flipped = sketch.reversed()
        self.assertEqual(sketch.base, flipped.tip)
        self.assertEqual(sketch.tip, flipped.base)
        self.assertEqual(sketch.edge, flipped.edge)
        self.assertEqual(sketch.orientation, flipped.orientation)

    def test_bad_orientation_rejected(self):
        with self.assertRaises(Exception):
            parse_sketch({**drawing("needle"), "orientation": "sideways"})


class BidirectionalMatcherTests(unittest.TestCase):
    def setUp(self):
        self.matcher = OfflineMatcher()
        self.refs = [Reference(**ref) for ref in references()]

    def test_rank_both_agrees_when_both_ends_name_same_taxon(self):
        sketch = parse_sketch({**drawing("needle"), "orientation": "unknown"})
        answer = self.matcher.rank_both(describe(sketch), describe(sketch.reversed()), self.refs)
        self.assertEqual("suggested", answer["state"])
        self.assertEqual("reed", answer["suggested"])
        self.assertEqual(2, len(answer["runs"]))
        self.assertEqual(["forward", "reverse"], [run["direction"] for run in answer["runs"]])

    def test_entry_order_swap_does_not_change_combined_conclusion(self):
        raw = asymmetric(.342, .02, -.3, 1.4)
        sketch = parse_sketch({**raw, "orientation": "unknown"})
        first = self.matcher.rank_both(describe(sketch), describe(sketch.reversed()), self.refs)
        swapped = parse_sketch({**raw, "orientation": "unknown",
                                "base": raw["tip"], "tip": raw["base"]})
        second = self.matcher.rank_both(describe(swapped), describe(swapped.reversed()), self.refs)
        self.assertEqual(DIRECTION_CONFLICT, first["state"])
        self.assertEqual(first["state"], second["state"])
        self.assertIsNone(first["suggested"])
        # The two per-direction labels simply trade places.
        self.assertEqual(first["runs"][0]["suggested"], second["runs"][1]["suggested"])
        self.assertEqual(first["runs"][1]["suggested"], second["runs"][0]["suggested"])

    def test_conflict_when_credible_ends_point_at_different_taxa(self):
        raw = asymmetric(.342, .02, -.3, 1.4)
        sketch = parse_sketch({**raw, "orientation": "unknown"})
        answer = self.matcher.rank_both(describe(sketch), describe(sketch.reversed()), self.refs)
        self.assertEqual(DIRECTION_CONFLICT, answer["state"])
        self.assertTrue(all(run["state"] == "suggested" for run in answer["runs"]))
        self.assertNotEqual(answer["runs"][0]["suggested"], answer["runs"][1]["suggested"])

    def test_single_rejection_keeps_strongest_reason_when_no_conflict(self):
        # Heart reversed falls outside the library, so the case is held, not suggested.
        sketch = parse_sketch({**specimen(*RECIPES["heart"], 0.0), "orientation": "unknown"})
        answer = self.matcher.rank_both(describe(sketch), describe(sketch.reversed()), self.refs)
        self.assertEqual(DIRECTION_CONFLICT, answer["state"])
        self.assertIn("outside", {run["state"] for run in answer["runs"]})


class DeskOrientationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "case.sqlite3"
        self.desk = Desk(Store(self.path))

    def test_unknown_case_runs_both_directions_but_legacy_case_runs_one(self):
        bidir = self.desk.submit({**drawing("needle"), "orientation": "unknown"}, "待定向")
        result = bidir["verdicts"][0]["result"]
        self.assertTrue(result.get("bidirectional"))
        self.assertEqual(2, len(result["runs"]))
        legacy = self.desk.submit(drawing("needle"), "旧稿")
        self.assertNotIn("runs", legacy["verdicts"][0]["result"])

    def test_enrollment_blocked_until_orientation_confirmed(self):
        case = self.desk.submit({**specimen(*RECIPES["heart"], 0.0),
                                 "orientation": "unknown"}, "待确认")
        with self.assertRaises(DeskError) as blocked:
            self.desk.enroll(case["id"], "heart", None)
        self.assertEqual(409, blocked.exception.status)

    def test_confirm_orientation_persists_known_base_and_reruns_single_direction(self):
        case = self.desk.submit({**drawing("needle"), "orientation": "unknown"}, "待定向")
        sketch = case["sketch"]
        confirmed = self.desk.confirm_orientation(case["id"], sketch["tip"])
        self.assertEqual("known", confirmed["sketch"]["orientation"])
        self.assertEqual(sketch["tip"], confirmed["sketch"]["base"])
        self.assertNotIn("runs", confirmed["verdicts"][0]["result"])
        reloaded = Desk(Store(self.path)).load(case["id"])
        self.assertEqual("known", reloaded["sketch"]["orientation"])
        self.assertEqual(sketch["tip"], reloaded["sketch"]["base"])

    def test_confirm_orientation_only_allows_the_two_traced_ends(self):
        case = self.desk.submit({**drawing("needle"), "orientation": "unknown"}, "待定向")
        with self.assertRaises(DeskError):
            self.desk.confirm_orientation(case["id"], 3)
        # A known case cannot be re-confirmed through this endpoint.
        known = self.desk.submit(drawing("needle"), "旧稿")
        with self.assertRaises(DeskError) as repeat:
            self.desk.confirm_orientation(known["id"], known["sketch"]["base"])
        self.assertEqual(409, repeat.exception.status)

    def test_reselecting_base_recalibrates_sections_and_millimetres(self):
        case = self.desk.submit({**specimen(*RECIPES["heart"], 0.0),
                                 "orientation": "unknown"}, "待换基")
        cid = case["id"]
        original = case["sketch"]
        base_end, tip_end = original["base"], original["tip"]
        self.desk.confirm_orientation(cid, base_end)
        first = measure_pair(self.desk.store, {
            "first": {"kind": "case", "key": cid, "scale_mm": 100},
            "stations": [25, 75],
        }, formal=True)["first"]
        width_25 = next(r for r in first["sections"] if round(r["station"] * 100) == 25)
        width_75 = next(r for r in first["sections"] if round(r["station"] * 100) == 75)

        held = Desk(self.desk.store).load(cid)
        flipped = parse_sketch({**held["sketch"], "base": tip_end, "tip": base_end,
                                "orientation": "unknown"}).wire()
        self.desk.store.update_sketch(held, flipped)
        self.desk.confirm_orientation(cid, tip_end)
        second = measure_pair(self.desk.store, {
            "first": {"kind": "case", "key": cid, "scale_mm": 100},
            "stations": [25, 75],
        }, formal=True)["first"]
        new_25 = next(r for r in second["sections"] if round(r["station"] * 100) == 25)
        new_75 = next(r for r in second["sections"] if round(r["station"] * 100) == 75)
        self.assertAlmostEqual(width_25["width_mm"], new_75["width_mm"])
        self.assertAlmostEqual(width_75["width_mm"], new_25["width_mm"])
        rescaled = measure_pair(self.desk.store, {
            "first": {"kind": "case", "key": cid, "scale_mm": 200},
            "stations": [25],
        }, formal=True)["first"]
        moved = next(r for r in rescaled["sections"] if round(r["station"] * 100) == 25)
        self.assertAlmostEqual(moved["width_mm"], new_25["width_ratio"] * 200)


class HeldMeasurementGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "guard.sqlite3")
        self.desk = Desk(self.store)
        self.case = self.desk.submit({**specimen(*RECIPES["heart"], 0.0),
                                      "orientation": "unknown"}, "留待确认")
        self.side = {"kind": "case", "key": self.case["id"], "scale_mm": None}

    def test_unit_free_preview_allowed_but_scale_and_formal_sheet_blocked(self):
        preview = measure_pair(self.store, {"first": self.side, "stations": [10, 50, 90]})
        self.assertEqual("unknown", preview["first"]["orientation"])
        self.assertTrue(all("width_mm" not in row for row in preview["first"]["sections"]))
        with self.assertRaises(MeasurementError):
            measure_pair(self.store, {"first": {**self.side, "scale_mm": 120},
                                      "stations": [10, 50, 90]})
        with self.assertRaises(MeasurementError):
            measure_pair(self.store, {"first": self.side, "stations": [10, 50, 90]}, formal=True)

    def test_guard_lifts_after_curator_confirms_base(self):
        self.desk.confirm_orientation(self.case["id"], self.case["sketch"]["base"])
        measured = measure_pair(self.store, {
            "first": {"kind": "case", "key": self.case["id"], "scale_mm": 120},
            "stations": [10, 50, 90],
        }, formal=True)
        self.assertEqual("known", measured["first"]["orientation"])
        self.assertIn("width_mm", measured["first"]["sections"][0])


class OrientationHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        from http.server import ThreadingHTTPServer
        from threading import Thread
        from leafprofile.web import handler_for
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), handler_for(Desk(Store(Path(self.temp.name) / "http.sqlite3"))))
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.server.shutdown)

    def call(self, path, payload=None):
        import json
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        try:
            with urlopen(Request(self.origin + path, data=data, headers=headers, method="POST"),
                         timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)

    def test_full_held_to_confirmed_then_formal_sheet(self):
        status, case = self.call("/api/cases", {
            "sketch": {**drawing("needle"), "orientation": "unknown"}, "title": "待定向"})
        self.assertEqual(201, status)
        cid = case["id"]
        self.assertEqual(2, len(case["verdicts"][0]["result"]["runs"]))

        status, body = self.call("/api/measurement/sheets", {
            "first": {"kind": "case", "key": cid, "scale_mm": 120},
            "stations": [10, 50, 90], "title": "不应保存"})
        self.assertEqual(400, status)

        status, body = self.call(f"/api/cases/{cid}/orientation", {"base": "not-an-int"})
        self.assertEqual(400, status)
        status, confirmed = self.call(f"/api/cases/{cid}/orientation",
                                      {"base": case["sketch"]["tip"]})
        self.assertEqual(200, status)
        self.assertEqual("known", confirmed["sketch"]["orientation"])

        status, sheet = self.call("/api/measurement/sheets", {
            "first": {"kind": "case", "key": cid, "scale_mm": 120},
            "stations": [10, 50, 90], "title": "正式测量单"})
        self.assertEqual(201, status)
        self.assertIn("width_mm", sheet["measures"]["first"]["sections"][0])


if __name__ == "__main__":
    unittest.main()
