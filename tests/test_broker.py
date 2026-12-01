"""Broker tests: sandbox command, request validation and the two exits."""

import importlib.util
import io
import json
import os
import pathlib
import shutil
import tempfile
import unittest

BROKER_PATH = pathlib.Path(__file__).resolve().parent.parent / "deploy" / "power" / "bmd_guest_broker.py"
_spec = importlib.util.spec_from_file_location("bmd_guest_broker", BROKER_PATH)
broker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(broker)

CONFIG = {
    "vllm_url": "http://compute-0-390:8000", "model": "gemma-4-26b", "max_tokens": 2048, "temperature": 0.2,
    "vm_host": "host-bmd.tau.ac.il", "vm_user": "leeburton",
    "gate_key": "/bmd/bmdguest/.bmd-guest/gate_ed25519", "known_hosts": "/bmd/bmdguest/.bmd-guest/known_hosts",
    "bwrap": "/usr/bin/bwrap", "ssh": "/usr/bin/ssh",
    "runtime_env": "/bmd/bmdguest/envs/bmd-guest", "runtime_python": "/bmd/bmdguest/envs/bmd-guest/bin/python",
    "bmd_guest_checkout": "/bmd/bmdguest/projects/bmd-guest",
    "evidence": {"results": "/bmd/shared/results"}, "library": "/bmd/bmdguest/library/2026-12-01",
    "credential_paths": ["/home/bmdguest/.ssh/id_ed25519_bmd_vm"], "protected_paths": ["/bmd/shared"],
    "max_steps": 16, "timeout_s": 900,
}


class ConfigTests(unittest.TestCase):
    def test_config_is_strict(self):
        base = tempfile.mkdtemp()
        try:
            path = os.path.join(base, "broker.json")
            bad = [{**CONFIG, "extra": 1}, {**CONFIG, "vllm_url": "http://x:8000/v1?y"},
                   {**CONFIG, "vllm_url": "https://evil"}, {**CONFIG, "gate_key": "relative"},
                   {**CONFIG, "evidence": {"Bad": "/x"}}, {**CONFIG, "evidence": {"r": "/x=y"}},
                   {**CONFIG, "max_steps": True}, {**CONFIG, "vm_user": "root; id"},
                   {**CONFIG, "runtime_python": "/usr/bin/python3"}, {k: v for k, v in CONFIG.items() if k != "ssh"},
                   {**CONFIG, "known_hosts": "/x y/known_hosts"}, {**CONFIG, "gate_key": "/x\n-oProxyCommand=id"},
                   {**CONFIG, "evidence": {"r": "/a,b"}}]
            for config in bad:
                with open(path, "w") as handle:
                    json.dump(config, handle)
                with self.subTest(config=str(config)[:60]), self.assertRaises(broker.BrokerError):
                    broker.load_config(path)
            with open(path, "w") as handle:
                json.dump(CONFIG, handle)
            self.assertEqual(broker.load_config(path), CONFIG)
        finally:
            shutil.rmtree(base)


class SandboxCommandTests(unittest.TestCase):
    def setUp(self):
        self.argv = broker.sandbox_argv(CONFIG)

    def test_all_namespaces_unshared_and_no_network_sharing(self):
        self.assertIn("--unshare-all", self.argv)
        for flag in ("--share-net", "--bind", "--bind-try", "--dev-bind", "--dev-bind-try", "--setenv SSH_AUTH_SOCK"):
            self.assertNotIn(flag, self.argv)
        for flag in ("--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(flag, self.argv)
        self.assertEqual(self.argv[self.argv.index("--cap-drop") + 1], "ALL")

    def test_only_approved_paths_are_visible_and_all_read_only(self):
        binds = [(self.argv[i], self.argv[i + 1], self.argv[i + 2]) for i, a in enumerate(self.argv)
                 if a in ("--ro-bind", "--ro-bind-try")]
        sources = {source for _, source, _ in binds}
        self.assertIn("/bmd/shared/results", sources)
        self.assertIn("/bmd/bmdguest/library/2026-12-01", sources)
        for forbidden in ("/", "/home", "/bmd", "/bmd/bmdguest", "/bmd/shared", "/etc", "/run",
                          CONFIG["gate_key"], CONFIG["known_hosts"], "/bmd/bmdguest/.bmd-guest",
                          "/home/bmdguest", "/home/bmdguest/.ssh", "/var/run", "/tmp"):
            self.assertNotIn(forbidden, sources)
        self.assertNotIn(CONFIG["gate_key"], " ".join(self.argv))

    def test_runtime_is_told_its_roots_and_credential_paths(self):
        tail = self.argv[self.argv.index("bmd_guest.runtime"):]
        self.assertIn("results=/evidence/results", tail)
        self.assertEqual(tail[tail.index("--library") + 1], "/library")
        self.assertIn(CONFIG["credential_paths"][0], tail)


class GateCommandTests(unittest.TestCase):
    def test_ssh_command_is_fixed_and_forwarding_free(self):
        argv = broker.gate_argv(CONFIG, "plan")
        self.assertEqual(argv[-3:], ["--", "host-bmd.tau.ac.il", "plan"])
        joined = " ".join(argv)
        for option in ("BatchMode=yes", "IdentitiesOnly=yes", "IdentityAgent=none", "StrictHostKeyChecking=yes",
                       "GlobalKnownHostsFile=/dev/null",
                       "ClearAllForwardings=yes", "ForwardAgent=no", "-F /dev/null"):
            self.assertIn(option, joined)
        for flag in ("-L", "-R", "-D", "-A", "-X", "-Y", "-W", "-t"):
            self.assertNotIn(flag, argv)
        for word in ("submit", "identity; id", "", "bash"):
            with self.subTest(word=word), self.assertRaises(broker.BrokerError):
                broker.gate_argv(CONFIG, word)

    def test_gate_runs_without_agent_or_inherited_environment(self):
        seen = {}

        def run(argv, **kwargs):
            seen.update(kwargs, argv=argv)
            return type("C", (), {"stdout": b'{"ok": true, "status": 200, "body": {}}'})()

        self.assertTrue(broker.gate(CONFIG, "identity", b"", run=run)["ok"])
        self.assertEqual(set(seen["env"]), {"PATH", "HOME", "LANG"})
        self.assertIs(seen["shell"], False)


class ValidationTests(unittest.TestCase):
    def test_chat_requests(self):
        good = {"op": "chat", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]}
        broker.validate_chat(good)
        for message in ({**good, "model": "other"}, {**good, "url": "http://x"}, {"op": "chat", "messages": []},
                        {"op": "chat", "messages": [{"role": "user", "content": "q"}]},
                        {"op": "chat", "messages": good["messages"] + [{"role": "system", "content": "x"}]},
                        {"op": "chat", "messages": good["messages"] + [{"role": "tool", "content": "x"}]},
                        {"op": "chat", "messages": [{"role": "system", "content": "x" * 600001}]}):
            with self.subTest(message=str(message)[:60]), self.assertRaises(broker.BrokerError):
                broker.validate_chat(message)

    def test_gate_requests(self):
        plan = {"structure": {}, "workflow": {}}
        self.assertEqual(broker.validate_gate({"op": "gate", "word": "identity", "input": None}), ("identity", b""))
        self.assertEqual(broker.validate_gate({"op": "gate", "word": "plan", "input": plan})[0], "plan")
        for message in ({"op": "gate", "word": "submit", "input": None},
                        {"op": "gate", "word": "identity", "input": {"x": 1}},
                        {"op": "gate", "word": "plan", "input": {**plan, "submit": True}},
                        {"op": "gate", "word": "plan", "input": None},
                        {"op": "gate", "word": "plan", "input": plan, "host": "elsewhere"}):
            with self.subTest(message=message), self.assertRaises(broker.BrokerError):
                broker.validate_gate(message)


class FakeProcess:
    def __init__(self, lines):
        self.stdout = io.BytesIO("".join(json.dumps(line) + "\n" for line in lines).encode())
        self.stdin = io.BytesIO()
        self.killed = False

    def kill(self):
        self.killed = True

    def poll(self):
        return None

    def wait(self):
        return 0


class ServeTests(unittest.TestCase):
    def run_serve(self, lines, **kwargs):
        process = FakeProcess(lines)
        calls = []

        def chat_fn(config, messages):
            calls.append("chat")
            return '{"final": {"text": "x"}}'

        def gate_fn(config, word, data):
            calls.append("gate:" + word)
            return {"ok": True}

        result = broker.serve(CONFIG, "question?", popen=lambda argv, **kw: process,
                              chat_fn=chat_fn, gate_fn=gate_fn, out=io.StringIO(), **kwargs)
        sent = [json.loads(line) for line in process.stdin.getvalue().decode().splitlines()]
        return result, calls, sent

    def test_normal_session(self):
        lines = [{"op": "chat", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]},
                 {"op": "gate", "word": "identity", "input": None}, {"op": "final", "text": "answer"}]
        result, calls, sent = self.run_serve(lines)
        self.assertEqual(result, (0, "answer"))
        self.assertEqual(calls, ["chat", "gate:identity"])
        self.assertEqual(sent[0], {"op": "question", "text": "question?"})

    def test_anything_else_ends_the_session_without_acting(self):
        for line in ({"op": "shell", "command": "id"}, {"op": "http", "url": "http://host-bmd:8000/submit"},
                     {"op": "gate", "word": "submit", "input": None},
                     {"op": "gate", "word": "plan", "input": {"structure": {}, "workflow": {}, "attempt_id": "x"}},
                     {"op": "chat", "messages": [], "url": "x"}, ["not", "an", "object"]):
            with self.subTest(line=line):
                result, calls, _ = self.run_serve([line, {"op": "final", "text": "never reached"}])
                self.assertEqual(result, (1, None))
                self.assertEqual(calls, [])

    def test_deeply_nested_lines_end_the_session_cleanly(self):
        process = FakeProcess([])
        process.stdout = io.BytesIO(b"[" * 100000 + b"]" * 100000 + b"\n")
        result = broker.serve(CONFIG, "q", popen=lambda argv, **kw: process,
                              chat_fn=None, gate_fn=None, out=io.StringIO())
        self.assertEqual(result, (1, None))

    def test_answers_cannot_carry_terminal_escape_sequences(self):
        hostile = "ok\x1b]0;owned\x07\x1b[2J\x9b31m\x00 done\n\tnext line"
        cleaned = broker.terminal_safe(hostile)
        for char in ("\x1b", "\x07", "\x9b", "\x00"):
            self.assertNotIn(char, cleaned)
        self.assertIn("\n\tnext line", cleaned)

    def test_step_limit(self):
        chat = {"op": "chat", "messages": [{"role": "system", "content": "s"}]}
        result, calls, _ = self.run_serve([chat] * 100)
        self.assertEqual(result, (1, None))
        self.assertEqual(len(calls), 2 * CONFIG["max_steps"] + 4)

    def test_runtime_abort_is_reported(self):
        result, calls, _ = self.run_serve([{"op": "abort", "error": "isolation_preflight_failed",
                                            "findings": ["network_interfaces_present"]}])
        self.assertEqual((result, calls), ((2, None), []))


if __name__ == "__main__":
    unittest.main()
