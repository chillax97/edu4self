"""The deep model reaches the authoring run, and setup knows which coding agents are installed."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
CLI = os.path.join(ENGINE, "edu4self")
sys.path.insert(0, os.path.join(ENGINE, "app"))
import llm  # noqa: E402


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


class SetupAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu4self-agent-")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        windows = os.name == "nt"
        codex = os.path.join(self.bin, "codex.cmd" if windows else "codex")
        with open(codex, "w", encoding="utf-8") as fh:
            fh.write("@exit 0\n" if windows else "#!/bin/sh\nexit 0\n")
        os.chmod(codex, os.stat(codex).st_mode | stat.S_IXUSR)
        self.env = dict(os.environ)
        self.env.update(PATH=self.bin, HOME=self.tmp,
                        EDU4SELF_CONFIG_HOME=os.path.join(self.tmp, "cfg"),
                        EDU4SELF_NO_UPDATE_CHECK="1")
        for key in ("EDU4SELF_CLAUDE", "EDU4SELF_CODEX", "EDU4SELF_GEMINI", "EDU4SELF_LLM_CONFIG",
                    "EDU4SELF_VAULT", "EDU4SELF_PORT"):
            self.env.pop(key, None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_setup_with_only_codex_does_not_ask_for_claude(self):
        vault = os.path.join(self.tmp, "vault")
        r = subprocess.run(
            [sys.executable, CLI, "setup", "--vault", vault, "--name", "Kim", "--port", "51234",
             "--no-service", "--no-open", "--no-plugin"],
            env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Claude Code is needed", r.stdout)
        self.assertIn("codex", r.stdout)
        self.assertIn("&& codex", r.stdout)


if __name__ == "__main__":
    unittest.main()
