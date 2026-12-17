import unittest

from constraint_service.semantic_judge import (
    accept_threshold,
    effective_severity,
    finding_type,
    findings_from_vlm,
    normalize_verdicts,
)


def _c(cid="C01", kind="forbid", typ="negative_scene", sev="major"):
    return {
        "id": cid,
        "kind": kind,
        "type": typ,
        "severity": sev,
        "statement": "测试约束",
        "params": {},
        "verification_hint": "测试",
    }


class SemanticJudgeUnitTest(unittest.TestCase):
    def test_effective_severity_policy(self):
        self.assertEqual(effective_severity(_c(kind="forbid", typ="negative_scene", sev="major")), "critical")
        self.assertEqual(effective_severity(_c(kind="forbid", typ="extra_character", sev="major")), "critical")
        self.assertEqual(effective_severity(_c(kind="must", typ="effect", sev="major")), "critical")
        self.assertEqual(effective_severity(_c(kind="must", typ="scene", sev="major")), "major")
        self.assertEqual(effective_severity(_c(kind="style", typ="dialect", sev="major")), "major")

    def test_accept_thresholds(self):
        self.assertEqual(accept_threshold(_c(kind="forbid", typ="negative_scene")), 0.70)
        self.assertEqual(accept_threshold(_c(kind="forbid", typ="extra_character")), 0.80)
        self.assertEqual(accept_threshold(_c(kind="must", typ="effect")), 0.85)
        self.assertEqual(accept_threshold(_c(kind="must", typ="scene")), 0.85)
        self.assertEqual(accept_threshold(_c(kind="must", typ="action")), 0.80)

    def test_type_mapping(self):
        self.assertEqual(finding_type(_c(kind="forbid", typ="negative_scene")), "negative_scene")
        self.assertEqual(finding_type(_c(kind="forbid", typ="extra_character")), "extra_character")
        self.assertEqual(finding_type(_c(kind="must", typ="effect")), "missing_effect")
        self.assertEqual(finding_type(_c(kind="must", typ="scene")), "reference_bg")

    def test_normalize_missing_verdict(self):
        c = _c()
        out = normalize_verdicts({"verdicts": []}, [c])
        self.assertEqual(out[0]["verdict"], "uncertain")
        self.assertIn("未返回", out[0]["evidence"])

    def test_findings_threshold_and_severity(self):
        # 负向画面 0.70 接受；同置信度的额外角色不接受
        c1 = _c("C01", "forbid", "negative_scene", "major")
        c2 = _c("C02", "forbid", "extra_character", "major")
        verdicts = [
            {"id": "C01", "verdict": "violated", "confidence": 0.70, "time_ranges": ["7.5-8.0"], "evidence": "撞车"},
            {"id": "C02", "verdict": "violated", "confidence": 0.70, "time_ranges": ["1.0-2.0"], "evidence": "多出一人"},
        ]
        fs = findings_from_vlm([c1, c2], verdicts)
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].type, "negative_scene")
        self.assertEqual(fs[0].level, "critical")
        self.assertEqual(fs[0].time, "7.5-8.0s")

    def test_effect_threshold(self):
        c = _c("C19", "must", "effect", "major")
        low = [{"id": "C19", "verdict": "violated", "confidence": 0.84, "time_ranges": [], "evidence": ""}]
        high = [{"id": "C19", "verdict": "violated", "confidence": 0.85, "time_ranges": ["10.5-15.0"], "evidence": "不到位"}]
        self.assertEqual(findings_from_vlm([c], low), [])
        fs = findings_from_vlm([c], high)
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].type, "missing_effect")
        self.assertEqual(fs[0].level, "critical")


if __name__ == "__main__":
    unittest.main()
