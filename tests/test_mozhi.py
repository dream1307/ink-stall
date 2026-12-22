import csv
import json
import tempfile
import unittest
from pathlib import Path

import mozhi


def point(t, stroke, page=1, question="q1", x=None, n=0, **extra):
    value = {
        "type": "point",
        "t": t,
        "s": stroke,
        "n": n,
        "page": page,
        "question": question,
        "p": 0.4,
        "tilt": 0.3,
    }
    value["x"] = t / 100
    value["y"] = 20
    value.update(extra)
    return value


class EventRulesTests(unittest.TestCase):
    def test_flat_points_meta_end_alias_and_relative_millisecond_time(self):
        records = [
            {"type": "meta", "startedAt": 1_700_000_000_000, "canvasW": 1000, "canvasH": 800},
            {"s": 0, "n": 0, "t": 250, "x": 1, "y": 2, "p": 0.3, "tilt": 0.2, "tool": 2},
            {"s": 0, "end": 250, "t": 250},
            {"s": 1, "n": 0, "t": 9_250, "x": 3, "y": 4, "p": 0.4, "tilt": 0.3, "tool": 2},
            {"s": 1, "end": 9_250},
            {"event": "request_help", "t": 10_000},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flat.jsonl"
            path.write_text(
                "\n".join(json.dumps(record) for record in records) + "\n",
                encoding="utf-8",
            )
            events = mozhi.load_events(path)
        points = [event for event in events if mozhi._is_point(event)]
        end_rows = [event for event in events if "end" in event]
        self.assertEqual(len(points), 2)
        self.assertEqual(end_rows, [])
        pauses = mozhi.analyze_events(events)
        self.assertEqual(len(pauses), 1)
        self.assertEqual(pauses[0]["t"], 250)
        self.assertEqual(pauses[0]["features"]["pause_duration_ms"], 9_000)
        self.assertEqual(pauses[0]["kind"], "卡点")

    def test_flat_points_without_meta_and_missing_page(self):
        records = [
            {"s": 4, "n": 0, "t": 100, "x": 10, "y": 20, "p": 0.2, "tilt": 0.1},
            {"s": 5, "n": 0, "t": 3_000, "x": 11, "y": 21, "p": 0.3, "tilt": 0.2},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "no-meta.jsonl"
            path.write_text(
                "\n".join(json.dumps(record) for record in records) + "\n",
                encoding="utf-8",
            )
            pauses = mozhi.analyze_events(mozhi.load_events(path))
        self.assertEqual(len(pauses), 1)
        self.assertEqual(pauses[0]["page"], -1)
        self.assertEqual(mozhi.stalls_document(pauses), [{
            "t": 100,
            "page": -1,
            "conf": pauses[0]["conf"],
            "kind": pauses[0]["kind"],
        }])

    def test_fractional_time_is_rejected_instead_of_truncated(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fractional.jsonl"
            path.write_text(
                json.dumps({"s": 0, "n": 0, "t": 1.5, "x": 1, "y": 2}) + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "整数毫秒"):
                mozhi.load_events(path)

    def test_labels_stuck_after_three_erased_strokes(self):
        events = [
            point(0, 0),
            point(9_000, 1),
            point(9_100, 1, n=1),
            {"type": "erase", "t": 10_000, "s": 2},
            {"type": "erase", "t": 11_000, "s": 3},
            {"type": "erase", "t": 12_000, "s": 4},
        ]
        pause = mozhi.analyze_events(events)[0]
        self.assertEqual(pause["kind"], "卡点")
        self.assertEqual(pause["features"]["post_erase_stroke_count"], 3)

    def test_labels_smooth_continuation_as_thinking(self):
        events = [point(0, 0), point(5_000, 1), point(5_100, 1, n=1)]
        self.assertEqual(mozhi.analyze_events(events)[0]["kind"], "正常思考")

    def test_long_untouched_pause_and_overlong_pause_are_away(self):
        for duration in (61_000, 180_000):
            with self.subTest(duration=duration):
                events = [point(0, 0), point(duration, 1)]
                pause = mozhi.analyze_events(events)[0]
                self.assertEqual(pause["kind"], "走神或离开")
                self.assertEqual(pause["features"]["pause_duration_ms"], duration)

    def test_long_pause_with_touch_and_smooth_return_is_not_away(self):
        events = [
            point(0, 0),
            {"type": "touch", "t": 30_000},
            point(61_000, 1),
            point(61_100, 1, n=1),
        ]
        self.assertEqual(mozhi.analyze_events(events)[0]["kind"], "正常思考")

    def test_scroll_during_pause_is_resource_lookup(self):
        events = [
            point(0, 0),
            {"type": "scroll", "t": 4_000},
            point(9_000, 1),
        ]
        self.assertEqual(mozhi.analyze_events(events)[0]["kind"], "翻找资料")

    def test_cross_page_and_question_windows_do_not_mix_contexts(self):
        for before_page, after_page, before_question, after_question in (
            (1, 2, "q1", "q1"),
            (1, 1, "q1", "q2"),
        ):
            with self.subTest(page=after_page, question=after_question):
                events = [
                    point(0, 0, page=before_page, question=before_question),
                    point(9_000, 1, page=after_page, question=after_question),
                ]
                pause = mozhi.analyze_events(events)[0]
                self.assertEqual(pause["kind"], "翻找资料")
                self.assertEqual(pause["features"]["post_point_count"], 0)
                self.assertEqual(pause["features"]["cross_context_post_point_count"], 1)
                self.assertEqual(
                    pause["features"]["pause_page_change_count"],
                    int(before_page != after_page),
                )

    def test_empty_contextual_window_uses_minus_one_for_unavailable_metrics(self):
        events = [
            point(0, 0, page=1, question="q1"),
            point(3_000, 1, page=2, question="q2"),
        ]
        features = mozhi.analyze_events(events)[0]["features"]
        self.assertEqual(features["pre_speed_mean_px_s"], -1)
        self.assertEqual(features["post_speed_mean_px_s"], -1)
        self.assertEqual(features["post_pressure_mean"], -1)
        self.assertEqual(features["post_point_count"], 0)

    def test_grouped_random_split_has_no_person_leakage_and_is_repeatable(self):
        groups = [f"synthetic-{person}" for person in range(8) for _ in range(3)]
        train, test = mozhi.grouped_split_indices(groups, test_fraction=0.25, seed=17)
        train_groups = {groups[index] for index in train}
        test_groups = {groups[index] for index in test}
        self.assertFalse(train_groups & test_groups)
        self.assertEqual((train, test), mozhi.grouped_split_indices(groups, 0.25, 17))


class PipelineTests(unittest.TestCase):
    def test_features_stalls_hints_weights_inference_and_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            event_path = root / "events.jsonl"
            features_path = root / "features.csv"
            stalls_path = root / "stalls.json"
            hints_path = root / "hint.json"
            weights_path = root / "weights.json"
            events = [
                point(0, 0),
                point(9_000, 1),
                point(9_100, 1, n=1),
                {"type": "help", "t": 10_000},
            ]
            event_path.write_text(
                "\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8"
            )
            pauses = mozhi.analyze_events(mozhi.load_events(event_path))
            self.assertEqual(pauses[0]["kind"], "卡点")
            mozhi.write_features(features_path, pauses)
            features_bytes = features_path.read_bytes()
            self.assertFalse(features_bytes.startswith(b"\xef\xbb\xbf"))
            mozhi._write_json(stalls_path, mozhi.stalls_document(pauses))
            hints = mozhi.build_hints(
                mozhi.stalls_document(pauses),
                "二次函数最值",
                "导数方法\n[[page: 4]]\n二次函数的最值可由顶点求得",
            )
            mozhi._write_json(hints_path, hints)
            mozhi._write_json(weights_path, mozhi.default_weights())
            mozhi.validate_files(features_path, stalls_path, hints_path)
            self.assertEqual(set(hints["hints"][0]["levels"]), {"L0", "L1", "L2", "L3"})
            self.assertEqual(hints["hints"][0]["evidence"], [{"page": 4, "line": 3}])
            with features_path.open(encoding="utf-8", newline="") as source:
                row = next(csv.DictReader(source))
            result = mozhi.infer(
                {name: float(row[name]) for name in mozhi.FEATURE_NAMES},
                json.loads(weights_path.read_text(encoding="utf-8")),
            )
            self.assertIn(result["kind"], mozhi.KINDS)
            self.assertAlmostEqual(sum(result["probabilities"].values()), 1.0)
            self.assertTrue(result["explanation"])

    def test_hint_without_lecture_match_has_empty_evidence(self):
        hints = mozhi.build_hints(
            [{"t": 0, "page": 1, "kind": "卡点"}],
            "三角函数恒等变换",
            "讲义里没有相关内容",
        )
        self.assertEqual(hints["hints"][0]["evidence"], [])


if __name__ == "__main__":
    unittest.main()
