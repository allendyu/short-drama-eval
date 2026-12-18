import unittest

from constraint_service.revisions import _normalize as normalize_suggestions, build_messages
from constraint_service.sensor_audit import (
    ALLOWED_TYPES,
    _normalize_findings,
    build_sensor_packet,
)


class SensorAuditTests(unittest.TestCase):
    def setUp(self):
        self.item = {
            "spec": {
                "has_dialogue": True,
                "crowd": False,
                "bw": True,
                "forbid": {"subtitle": True, "narration": False, "voice": False, "bgm": True},
            },
            "dialogue": {
                "rated": [
                    {"shot": 1, "speaker": "小菊洪", "text": "我跳得最远！", "best": 0.095, "status": "缺失"},
                    {"shot": 2, "speaker": "路人", "text": "好", "best": 0.9, "status": "准确"},
                ],
                "missing": 1,
                "partial": 0,
                "order_bad": False,
                "critical": False,
                "extra_ratio": 1.0,
            },
            "subtitle": {"frames": 6, "text_frames": 2, "has_subtitle": False},
            "face": {"ok": True, "frames": 25, "dup_ratio": 0.52, "main_clusters": 2, "expected": 1, "extra": 1},
            "bw": {"ok": False, "face_color_frames": 2, "color_ratio": 0.75, "frames": 8},
        }

    def test_packet_contains_measurements_not_auto_verdicts(self):
        packet = build_sensor_packet(self.item, "黑白质感，不要字幕", [(0.0, 1.0, "我跳得最远")])
        self.assertTrue(packet["bw_required"])
        self.assertFalse(packet["crowd_allowed"])
        self.assertEqual(packet["required_dialogue"][0]["text"], "我跳得最远！")
        sensors = packet["sensors"]
        self.assertEqual(sensors["face_dup_ratio"], 0.52)
        self.assertEqual(sensors["bw_color_ratio"], 0.75)
        self.assertEqual(sensors["subtitle_text_frames"], 2)
        # 不把自动 verdict / thresholded 字段交给 LLM
        for forbidden in ("missing", "critical", "has_subtitle", "dup_ratio", "extra"):
            self.assertNotIn(forbidden, sensors)
        self.assertNotIn("status", packet["required_dialogue"][0])
        self.assertNotIn("best", packet["required_dialogue"][0])
        self.assertEqual(sensors["dialogue_best_similarity"], [0.095, 0.9])

    def test_normalize_findings_filters_unknown_types_and_levels(self):
        raw = {
            "findings": [
                {"level": "critical", "type": "style_bw", "desc": "彩色", "evidence": "e"},
                {"level": "major", "type": "not_a_type", "desc": "x"},
                {"level": "fatal", "type": "duplicate", "desc": "x"},
                {"level": "minor", "type": "dialogue_partial"},
            ]
        }
        out = _normalize_findings(raw)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["source"], "llm_sensor")
        self.assertTrue(all(f["type"] in ALLOWED_TYPES for f in out))
        self.assertEqual(out[1]["desc"], "dialogue_partial")

    def test_normalize_findings_handles_bad_payload(self):
        self.assertEqual(_normalize_findings({"findings": "nope"}), [])
        self.assertEqual(_normalize_findings({}), [])


class RevisionTests(unittest.TestCase):
    def test_normalize_suggestions(self):
        raw = {"suggestions": [{"time": "0:00-0:03", "issue": "字幕", "action": "清除", "priority": "高", "expected_effect": "无字幕"}, "bad"]}
        out = normalize_suggestions(raw)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["priority"], "高")

    def test_build_messages_includes_quality_and_findings(self):
        msgs = build_messages("prompt", [{"type": "subtitle"}], score={"base": 0.61, "quality_band": "偏低", "quality_low": 0.65})
        text = msgs[0]["content"]
        self.assertIn("subtitle", text)
        self.assertIn("偏低", text)
        self.assertIn("0.61", text)


if __name__ == "__main__":
    unittest.main()
