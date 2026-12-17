"""约束服务测试：不依赖真实 API Key（使用本地 mock OpenAI 服务）。"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import ValidationError

from constraint_service.builder import ConstraintBuildError, ConstraintBuilder, validate_semantics
from constraint_service.config import Settings
from constraint_service.derive import derive_all
from constraint_service.schemas import ConstraintModel
from constraint_service.tests.mock_openai_server import TEST_PROMPT, make_server, valid_model


class MockServerMixin:
    @classmethod
    def setUpClass(cls):
        cls.server = make_server()
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()


class TestDeriveAndValidation(unittest.TestCase):
    def test_valid_model(self):
        m = ConstraintModel.model_validate(valid_model())
        errors, warnings = validate_semantics(m, TEST_PROMPT)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        d = derive_all(m, TEST_PROMPT)
        self.assertEqual([c["name"] for c in d["characters"]], ["女主"])
        self.assertEqual(d["dialogue"][0]["text"], "我回来了。")
        self.assertTrue(d["style"]["black_and_white"])
        self.assertTrue(d["forbid"]["subtitle"])
        v4 = d["v4_spec"]
        self.assertEqual(v4["chars"], ["女主"])
        self.assertTrue(v4["bw"])
        self.assertTrue(v4["forbid"]["subtitle"])
        self.assertTrue(v4["has_dialogue"])
        self.assertEqual(v4["dialogue"][0]["shot"], 1)
        self.assertEqual(v4["shots"][0]["idx"], 1)

    def test_evidence_mismatch_detected(self):
        data = valid_model()
        data["constraints"][0]["evidence"] = "提示词里根本没有这句话"
        m = ConstraintModel.model_validate(data)
        errors, _ = validate_semantics(m, TEST_PROMPT)
        self.assertTrue(any("evidence" in e for e in errors))

    def test_kind_type_mismatch_rejected(self):
        data = valid_model()
        data["constraints"][0]["type"] = "subtitle"
        with self.assertRaises(ValidationError):
            ConstraintModel.model_validate(data)

    def test_dialogue_shot_must_exist(self):
        data = valid_model()
        data["constraints"][1]["params"]["shot"] = 9
        with self.assertRaises(ValidationError):
            ConstraintModel.model_validate(data)

    def test_crowd_requires_group_word(self):
        data = valid_model()
        data["crowd_allowed"] = True
        m = ConstraintModel.model_validate(data)
        errors, _ = validate_semantics(m, TEST_PROMPT)
        self.assertTrue(any("crowd_allowed" in e for e in errors))

    def test_dialogue_other_with_text_included(self):
        data = valid_model()
        data["constraints"][1]["type"] = "other"
        m = ConstraintModel.model_validate(data)
        errors, _ = validate_semantics(m, TEST_PROMPT)
        self.assertEqual(errors, [])
        d = derive_all(m, TEST_PROMPT)
        self.assertEqual(d["dialogue"][0]["text"], "我回来了。")
        self.assertEqual(d["dialogue"][0]["dialogue_type"], "other")
        self.assertEqual(d["v4_spec"]["dialogue"][0]["text"], "我回来了。")


class TestBuilder(MockServerMixin, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = pathlib.Path(self.tmp.name) / "constraints"
        self.prompt_root = pathlib.Path(self.tmp.name) / "duanju"
        self.env = {
            "OPENAI_BASE_URL": self.base_url,
            "OPENAI_API_KEY": "test-key",
            "OPENAI_MODEL": "mock-ok",
            "OPENAI_TIMEOUT": "10",
            "OPENAI_MAX_RETRIES": "0",
            "OPENAI_JSON_MODE": "auto",
            "OPENAI_TEMPERATURE": "0.1",
            "OPENAI_MAX_TOKENS": "2048",
            "CONSTRAINT_OUT_DIR": str(self.out),
            "CONSTRAINT_PROMPT_ROOT": str(self.prompt_root),
            "CONSTRAINT_REPAIR_ATTEMPTS": "2",
        }

    def _settings(self, model: str = "mock-ok", **extra: str) -> Settings:
        env = {**self.env, "OPENAI_MODEL": model, **extra}
        with patch.dict(os.environ, env, clear=False):
            return Settings.from_env()

    def test_build_ok_and_save(self):
        settings = self._settings("mock-ok")
        art = ConstraintBuilder(settings).build(TEST_PROMPT, case_id="c0", save=True)
        self.assertTrue(art["validation"]["valid"])
        self.assertEqual(art["validation"]["errors"], [])
        self.assertEqual(art["meta"]["attempts"], 1)
        self.assertEqual(art["meta"]["usage"]["total_tokens"], 150)
        self.assertEqual(art["constraint_model"]["case_id"], "c0")
        self.assertEqual(len(art["constraint_model"]["constraints"]), 4)
        saved = pathlib.Path(art["meta"]["saved_path"])
        self.assertTrue(saved.exists())
        saved_data = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual(saved_data["case_id"], "c0")
        self.assertEqual(saved_data["prompt"], TEST_PROMPT)
        self.assertEqual(saved_data["derived"]["v4_spec"]["chars"], ["女主"])

    def test_repair_evidence(self):
        settings = self._settings("mock-repair")
        art = ConstraintBuilder(settings).build(TEST_PROMPT, case_id="c0", repair_attempts=2)
        self.assertTrue(art["validation"]["valid"])
        self.assertEqual(art["meta"]["attempts"], 2)
        self.assertEqual(art["meta"]["usage"]["total_tokens"], 300)

    def test_repair_invalid_json(self):
        settings = self._settings("mock-invalid-json")
        art = ConstraintBuilder(settings).build(TEST_PROMPT, case_id="c0", repair_attempts=2)
        self.assertTrue(art["validation"]["valid"])
        self.assertEqual(art["meta"]["attempts"], 2)

    def test_repair_invalid_schema(self):
        settings = self._settings("mock-invalid-schema")
        art = ConstraintBuilder(settings).build(TEST_PROMPT, case_id="c0", repair_attempts=2)
        self.assertTrue(art["validation"]["valid"])
        self.assertEqual(art["meta"]["attempts"], 2)

    def test_build_failure_after_repairs(self):
        settings = self._settings("mock-bad")
        with self.assertRaises(ConstraintBuildError) as cm:
            ConstraintBuilder(settings).build(TEST_PROMPT, case_id="c0", repair_attempts=1)
        exc = cm.exception
        self.assertEqual(exc.attempts, 2)
        self.assertTrue(exc.errors)
        self.assertIn("foo", exc.raw_output or "")

    def test_json_mode_fallback(self):
        settings = self._settings("mock-format-fallback")
        art = ConstraintBuilder(settings).build(TEST_PROMPT, case_id="c0", repair_attempts=0)
        self.assertTrue(art["validation"]["valid"])
        self.assertEqual(len(art["constraint_model"]["constraints"]), 4)


class TestAPI(MockServerMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from fastapi.testclient import TestClient

        from constraint_service.api import app

        cls.client = TestClient(app)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = pathlib.Path(self.tmp.name) / "constraints"
        self.prompt_root = pathlib.Path(self.tmp.name) / "duanju"
        (self.prompt_root / "c9").mkdir(parents=True, exist_ok=True)
        (self.prompt_root / "c9" / "prompt.txt").write_text(TEST_PROMPT, encoding="utf-8")
        self.env = {
            "OPENAI_BASE_URL": self.base_url,
            "OPENAI_API_KEY": "test-key",
            "OPENAI_MODEL": "mock-ok",
            "OPENAI_TIMEOUT": "10",
            "OPENAI_MAX_RETRIES": "0",
            "OPENAI_JSON_MODE": "auto",
            "CONSTRAINT_OUT_DIR": str(self.out),
            "CONSTRAINT_PROMPT_ROOT": str(self.prompt_root),
            "CONSTRAINT_REPAIR_ATTEMPTS": "2",
        }

    def _env(self, **extra):
        return patch.dict(os.environ, {**self.env, **extra}, clear=False)

    def test_health(self):
        with self._env():
            r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertTrue(j["configured"])
        self.assertEqual(j["model"], "mock-ok")
        self.assertTrue(j["api_key_set"])
        self.assertNotIn("test-key", json.dumps(j))

    def test_build_endpoint(self):
        with self._env():
            r = self.client.post(
                "/v1/constraints/build",
                json={"prompt": TEST_PROMPT, "case_id": "api-c0", "save": True, "repair_attempts": 0},
            )
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertTrue(j["validation"]["valid"])
        self.assertEqual(j["case_id"], "api-c0")
        self.assertTrue(pathlib.Path(j["meta"]["saved_path"]).exists())

    def test_build_case_endpoint(self):
        with self._env():
            r = self.client.post("/v1/constraints/build-case", json={"case_id": "c9", "save": False})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["case_id"], "c9")
        self.assertTrue(j["derived"]["v4_spec"]["bw"])

    def test_build_case_404(self):
        with self._env():
            r = self.client.post("/v1/constraints/build-case", json={"case_id": "c404"})
        self.assertEqual(r.status_code, 404)

    def test_validate_endpoint(self):
        with self._env():
            r = self.client.post(
                "/v1/constraints/validate",
                json={"prompt": TEST_PROMPT, "constraint_model": valid_model()},
            )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["valid"])
        bad = valid_model()
        bad["constraints"][0]["evidence"] = "不存在"
        with self._env():
            r2 = self.client.post(
                "/v1/constraints/validate",
                json={"prompt": TEST_PROMPT, "constraint_model": bad},
            )
        self.assertEqual(r2.status_code, 200)
        self.assertFalse(r2.json()["valid"])
        self.assertTrue(r2.json()["errors"])

    def test_missing_key_503(self):
        with self._env(OPENAI_API_KEY=""):
            r = self.client.post("/v1/constraints/build", json={"prompt": TEST_PROMPT})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"], "llm_not_configured")

    def test_build_error_422(self):
        with self._env(OPENAI_MODEL="mock-bad"):
            r = self.client.post(
                "/v1/constraints/build",
                json={"prompt": TEST_PROMPT, "case_id": "api-bad", "save": False, "repair_attempts": 0},
            )
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"], "constraint_validation_failed")
        self.assertTrue(r.json()["errors"])

    def test_schema_endpoint(self):
        r = self.client.get("/v1/schema")
        self.assertEqual(r.status_code, 200)
        self.assertIn("properties", r.json()["json_schema"])


if __name__ == "__main__":
    unittest.main()
