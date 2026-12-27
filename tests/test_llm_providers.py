"""Provider detection, invocation and the model each run gets.

The helpers live in test_grading_api.py so a provider test and a grading test build the
same fake CLI, server and vault. Standard library only: python3 -m unittest discover -s tests.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
APP = os.path.join(ENGINE, "app")
sys.path.insert(0, HERE)
sys.path.insert(0, APP)

import llm  # noqa: E402
from test_grading_api import (  # noqa: E402
    SAMPLE, SENTINEL, ServerTestBase, TestBase, flag_value, llm_env, openai_reply,
    provider_entries, read_json,
)


class LlmProviderDetectionTest(TestBase):
    def test_detect_providers_with_fake_executables(self):
        import llm
        claude = self.make_fake("claude", [])
        codex = self.make_fake("codex", [])
        gemini = self.make_fake("gemini", [])
        httpd, port = self.start_api([])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_CLAUDE=claude, EDU4SELF_CODEX=codex,
                      EDU4SELF_GEMINI=gemini, EDU4SELF_LLM_CONFIG=config)
        entries = provider_entries(llm.detect_providers(env=env))
        self.assertTrue({"claude", "codex", "gemini", "api"} <= set(entries))
        for name in ("claude", "codex", "gemini", "api"):
            entry = entries[name]
            for key in ("id", "installed", "logged_in", "ready", "problem", "detail"):
                self.assertIn(key, entry, name)
            self.assertEqual(entry["id"], name)
            self.assertIs(entry["installed"], True, name)

    def test_detect_providers_with_missing_paths(self):
        import llm
        env = llm_env(
            EDU4SELF_CLAUDE=os.path.join(self.tmp, "no-claude"),
            EDU4SELF_CODEX=os.path.join(self.tmp, "no-codex"),
            EDU4SELF_GEMINI=os.path.join(self.tmp, "no-gemini"),
            EDU4SELF_LLM_CONFIG=os.path.join(self.tmp, "no-llm.json"),
        )
        entries = provider_entries(llm.detect_providers(env=env))
        self.assertTrue({"claude", "codex", "gemini", "api"} <= set(entries))
        for name in ("claude", "codex", "gemini"):
            self.assertIs(entries[name]["installed"], False, name)
            self.assertEqual(entries[name]["problem"], "missing", name)
        self.assertIs(entries["api"]["installed"], False)
        for name in ("claude", "codex", "gemini"):
            for key in ("id", "installed", "logged_in", "ready", "problem", "detail"):
                self.assertIn(key, entries[name], name)


class ClaudeCompleteJsonTest(TestBase):
    def test_returns_structured_output_and_grader(self):
        import llm
        fake = self.make_fake("claude", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        data, grader = llm.complete_json("claude", SENTINEL, {"type": "object"}, model="haiku", env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertIsInstance(grader.get(key), str, key)
            self.assertTrue(grader.get(key), key)

    def test_invocation_flags_prompt_schema_and_empty_cwd(self):
        import llm
        schema = {"type": "object", "properties": {"answer": {"type": "integer"}}}
        fake = self.make_fake("claude", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        llm.complete_json("claude", SENTINEL, schema, model="haiku", env=env)
        calls = self.completion_calls(fake, "--json-schema")
        self.assertEqual(len(calls), 1)
        argv = calls[0]["argv"]
        self.assertIn("-p", argv)
        self.assertNotIn(SENTINEL, argv)
        self.assertEqual(flag_value(argv, "--output-format"), "json")
        self.assertEqual(calls[0]["stdin"], SENTINEL)
        self.assertEqual(json.loads(flag_value(argv, "--json-schema")), schema)
        self.assertEqual(flag_value(argv, "--tools"), "")
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(flag_value(argv, "--setting-sources"), "")
        self.assertIn("--strict-mcp-config", argv)
        cwd = calls[0]["cwd"]
        self.assertFalse(cwd == ENGINE)
        self.assertFalse(cwd.startswith(ENGINE + os.sep))
        self.assertEqual(calls[0]["cwd_entries"], [])


class CodexCompleteJsonTest(TestBase):
    def test_returns_data_and_grader(self):
        import llm
        fake = self.make_fake("codex", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CODEX=fake)
        data, grader = llm.complete_json("codex", SENTINEL, {"type": "object"}, env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertTrue(grader.get(key), key)

    def test_invocation_flags_stdin_schema_and_output(self):
        import llm
        schema = {"type": "object", "properties": {"answer": {"type": "integer"}}}
        fake = self.make_fake("codex", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_CODEX=fake)
        llm.complete_json("codex", SENTINEL, schema, env=env)
        calls = self.completion_calls(fake, "exec")
        self.assertEqual(len(calls), 1)
        argv = calls[0]["argv"]
        self.assertIn("-", argv)
        self.assertEqual(flag_value(argv, "--sandbox"), "read-only")
        self.assertIn("--ephemeral", argv)
        self.assertTrue(flag_value(argv, "--output-schema"))
        self.assertTrue(flag_value(argv, "-o"))
        self.assertIn(SENTINEL, calls[0]["stdin"])
        seen = read_json(os.path.join(os.path.dirname(fake), "schema_seen.json"))
        self.assertEqual(seen, schema)


class GeminiCompleteJsonTest(TestBase):
    def test_strips_fences_and_returns_data_and_grader(self):
        import llm
        fake = self.make_fake("gemini", [{"object": SAMPLE, "fence": True}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        data, grader = llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertTrue(grader.get(key), key)

    def test_invocation_flags_and_prompt(self):
        import llm
        fake = self.make_fake("gemini", [{"object": SAMPLE}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)
        calls = self.completion_calls(fake, "--approval-mode")
        self.assertEqual(len(calls), 1)
        argv = calls[0]["argv"]
        self.assertEqual(flag_value(argv, "-o"), "json")
        self.assertEqual(flag_value(argv, "--approval-mode"), "plan")
        self.assertNotIn("-p", argv)
        self.assertNotIn(SENTINEL, argv)
        self.assertIn(SENTINEL, calls[0]["stdin"])


class ApiCompleteJsonTest(TestBase):
    def test_returns_data_and_grader(self):
        import llm
        httpd, port = self.start_api([{"json": openai_reply(SAMPLE)}])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_LLM_CONFIG=config)
        data, grader = llm.complete_json("api", SENTINEL, {"type": "object"}, env=env)
        self.assertEqual(data, SAMPLE)
        self.assertIsInstance(grader, dict)
        for key in ("agent", "model", "session"):
            self.assertTrue(grader.get(key), key)
        posts = [call for call in httpd.state["calls"] if call["method"] == "POST"]
        self.assertTrue(posts)
        self.assertIn(SENTINEL, json.dumps(posts[0]["body"]))


class LlmErrorTest(TestBase):
    def test_claude_malformed_json_raises(self):
        import llm
        fake = self.make_fake("claude", [{"raw": "{not json"}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("claude", SENTINEL, {"type": "object"}, model="haiku", env=env)

    def test_claude_nonzero_exit_raises(self):
        import llm
        fake = self.make_fake("claude", [{"raw": "", "exit": 3}])
        env = llm_env(EDU4SELF_CLAUDE=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("claude", SENTINEL, {"type": "object"}, model="haiku", env=env)

    def test_codex_malformed_json_raises(self):
        import llm
        fake = self.make_fake("codex", [{"raw": "{not json"}])
        env = llm_env(EDU4SELF_CODEX=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("codex", SENTINEL, {"type": "object"}, env=env)

    def test_codex_nonzero_exit_raises(self):
        import llm
        fake = self.make_fake("codex", [{"raw": "{}", "exit": 3}])
        env = llm_env(EDU4SELF_CODEX=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("codex", SENTINEL, {"type": "object"}, env=env)

    def test_gemini_malformed_json_raises(self):
        import llm
        fake = self.make_fake("gemini", [{"raw": "not json"}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)

    def test_gemini_nonzero_exit_raises(self):
        import llm
        fake = self.make_fake("gemini", [{"raw": "{}", "exit": 3}])
        env = llm_env(EDU4SELF_GEMINI=fake)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("gemini", SENTINEL, {"type": "object"}, env=env)

    def test_api_malformed_response_raises(self):
        import llm
        httpd, port = self.start_api([{"raw": "not json"}])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_LLM_CONFIG=config)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("api", SENTINEL, {"type": "object"}, env=env)

    def test_api_error_status_raises(self):
        import llm
        httpd, port = self.start_api([{"status": 500, "json": {"error": "boom"}}])
        config = self.write_llm_config(port)
        env = llm_env(EDU4SELF_LLM_CONFIG=config)
        with self.assertRaises(llm.LlmError):
            llm.complete_json("api", SENTINEL, {"type": "object"}, env=env)






class DeepModelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-model-")
        os.makedirs(os.path.join(self.tmp, "_system"))
        self.old_root = llm.ROOT
        llm.ROOT = self.tmp

    def tearDown(self):
        llm.ROOT = self.old_root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_deep_model(self, value):
        with open(os.path.join(self.tmp, "_system", "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"llm": {"deep_model": value}}, fh)

    def test_an_authoring_kind_gets_the_deep_model(self):
        self.write_deep_model("opus")
        args = llm.claude_args("hello", None, "chat")
        self.assertIn("--model", args)
        self.assertEqual(args[args.index("--model") + 1], "opus")

    def test_grade_and_first_never_get_the_deep_model(self):
        self.write_deep_model("opus")
        for kind in ("grade", "first"):
            args = llm.claude_args("hello", None, kind)
            self.assertNotIn("--model", args)

    def test_an_empty_deep_model_adds_nothing(self):
        self.write_deep_model("")
        args = llm.claude_args("hello", None, "chat")
        self.assertNotIn("--model", args)

if __name__ == "__main__":
    unittest.main()
