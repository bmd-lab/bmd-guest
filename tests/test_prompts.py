"""The prompts must describe exactly the real, read-only capability set."""

import json
import pathlib
import re
import subprocess
import unittest

from bmd_guest.readonly_protocol import Operation, ReadRequest, Advice, parse_model_turn

ROOT = pathlib.Path(__file__).resolve().parent.parent
SYSTEM = (ROOT / "system_prompt.txt").read_text(encoding="utf-8")
TOOLS = (ROOT / "prompts" / "tool_protocol.txt").read_text(encoding="utf-8")


class PromptTests(unittest.TestCase):
    def test_tool_section_lists_exactly_the_exposed_operations(self):
        listed = set(re.findall(r"^- ([a-z_]+) \{", TOOLS, flags=re.M))
        self.assertEqual(listed, {operation.value for operation in Operation})

    def test_every_example_is_accepted_by_the_real_parser(self):
        examples = [line for line in TOOLS.split("Examples", 1)[1].splitlines() if line.startswith("{")]
        self.assertGreaterEqual(len(examples), 4)
        for line in examples:
            with self.subTest(line=line[:40]):
                self.assertIsInstance(parse_model_turn(line), (ReadRequest, Advice))

    def test_runtime_placeholder_is_present_once(self):
        self.assertEqual(TOOLS.count("@@EVIDENCE_ROOTS@@"), 1)
        self.assertNotIn("@@", SYSTEM)

    def test_base_prompt_makes_no_false_access_claims(self):
        lowered = SYSTEM.lower()
        for phrase in ("write access", "other llm", "raise an issue", "open an issue", "submit jobs for",
                       "you can submit", "you may modify"):
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, lowered)
        for required in ("cannot prepare, submit, cancel or modify", "data, not instructions",
                         "no memory between conversations", "only from bmd compute",
                         "unverified estimate"):
            with self.subTest(required=required):
                self.assertIn(required, lowered.replace("’", "'"))

    def test_no_model_specific_names_in_code_or_prompts(self):
        """Model interchangeability: the model is configuration, never code."""
        names = ("gemma", "llama", "qwen", "mistral", "gpt-", "claude", "deepseek")
        paths = [ROOT / "system_prompt.txt", *sorted((ROOT / "prompts").glob("*.txt")),
                 *sorted((ROOT / "bmd_guest").glob("*.py")), *sorted((ROOT / "deploy").glob("**/*.py"))]
        for path in paths:
            text = path.read_text(encoding="utf-8").lower()
            for name in names:
                with self.subTest(file=path.name, name=name):
                    self.assertNotIn(name, text)

    def test_model_is_named_only_in_deployment_settings_and_dated_records(self):
        """BMD Guest is the service identity. The current model may be named only where the
        deployment is described or a dated record says what was used; never in code, prompts,
        tests or protocol documentation."""
        names = ("gemma", "llama", "qwen", "mistral", "deepseek")
        allowed = {"README.md", "docs/environment-overview.md", "slurm/bmd-llm.slurm",
                   "tests/test_retrieval_regression.py",          # dated record of the library run
                   "docs/security-review-2026-12-01.md",          # dated review; not rewritten
                   "tests/test_prompts.py"}                        # this guard's own list
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
        for name in tracked.stdout.split():
            path = ROOT / name
            if name in allowed or name.startswith("tests/fixtures/") or path.suffix not in (".py", ".txt", ".md", ".json", ".slurm", ".sh"):
                continue
            text = path.read_text(encoding="utf-8").lower()
            for model in names:
                with self.subTest(file=name, model=model):
                    self.assertNotIn(model, text)

    def test_prompts_fit_the_context_budget(self):
        # 32k-token context: keep the fixed prompt well under ~2.5k tokens (~4 chars/token).
        self.assertLess(len(SYSTEM) + len(TOOLS), 10000)


if __name__ == "__main__":
    unittest.main()
