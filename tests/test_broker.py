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
    "model_url": "http://compute-0-390:8000", "model": "example-model", "max_tokens": 2048, "temperature": 0.2,
    "vm_host": "host-bmd.tau.ac.il", "vm_user": "leeburton",
    "gate_key": "/bmd/bmdguest/.bmd-guest/gate_ed25519", "known_hosts": "/bmd/bmdguest/.bmd-guest/known_hosts",
    "bwrap": "/usr/bin/bwrap", "ssh": "/usr/bin/ssh",
    "runtime_env": "/bmd/bmdguest/envs/bmd-guest", "runtime_python": "/bmd/bmdguest/envs/bmd-guest/bin/python",
    "bmd_guest_checkout": "/bmd/bmdguest/projects/bmd-guest",
    "evidence": {"results": "/bmd/shared/results"}, "library": "/bmd/bmdguest/library/2026-12-01",
    "credential_paths": ["/home/bmdguest/.ssh/id_ed25519_bmd_vm"], "protected_paths": ["/bmd/shared"],
    "max_steps": 16, "timeout_s": 900, "context_chars": 90000,
}


class ConfigTests(unittest.TestCase):
    def test_config_is_strict(self):
        base = tempfile.mkdtemp()
        try:
            path = os.path.join(base, "broker.json")
            bad = [{**CONFIG, "extra": 1}, {**CONFIG, "model_url": "http://x:8000/v1?y"},
                   {**CONFIG, "model_url": "https://evil"}, {**CONFIG, "vllm_url": "http://x:8000"},
                   {**CONFIG, "context_chars": 4000}, {**CONFIG, "context_chars": "90000"}, {**CONFIG, "gate_key": "relative"},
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

    def test_earlier_configuration_still_loads_unchanged(self):
        """The deployed broker.json (vllm_url, no context_chars) keeps working: same endpoint, same budget."""
        base = tempfile.mkdtemp()
        try:
            path = os.path.join(base, "broker.json")
            earlier = {("vllm_url" if k == "model_url" else k): v for k, v in CONFIG.items() if k != "context_chars"}
            with open(path, "w") as handle:
                json.dump(earlier, handle)
            self.assertEqual(broker.load_config(path), CONFIG)
        finally:
            shutil.rmtree(base)

    def test_model_is_a_setting_and_its_context_budget_reaches_the_runtime(self):
        config = {**CONFIG, "model": "any-other-model", "context_chars": 24000}
        argv = broker.sandbox_argv(config, FDS, "bmdguest")
        self.assertEqual(argv[argv.index("--context-chars") + 1], "24000")
        self.assertNotIn("any-other-model", " ".join(argv))     # the sandbox never learns which model it is


IDENTITY = {"uid": 961275, "gid": 961275, "user": "bmdguest", "group": "bmdguest"}
FDS = {"/etc/passwd": 11, "/etc/group": 12, "/etc/nsswitch.conf": 13}


class Entry:
    def __init__(self, name, uid):
        self.pw_name, self.pw_uid = name, uid


class IdentityTests(unittest.TestCase):
    def identity(self, uid=961275, euid=None, name="bmdguest", entry_uid=None, group="bmdguest"):
        def getgrgid(gid):
            if group is None:
                raise KeyError(gid)
            return type("G", (), {"gr_name": group})()

        def getpwuid(value):
            if name is None:
                raise KeyError(value)
            return Entry(name, value if entry_uid is None else entry_uid)

        return broker.host_identity(getuid=lambda: uid, geteuid=lambda: uid if euid is None else euid,
                                    getgid=lambda: 961275, getpwuid=getpwuid, getgrgid=getgrgid)

    def test_verified_host_account_is_used(self):
        self.assertEqual(self.identity(), IDENTITY)
        self.assertEqual(self.identity(group=None)["group"], "g961275")
        self.assertEqual(self.identity(group="bad group")["group"], "g961275")

    def test_root_mismatched_and_unsafe_identities_are_refused(self):
        for kwargs in ({"uid": 0}, {"euid": 0}, {"euid": 1000}, {"entry_uid": 0}, {"entry_uid": 961276},
                       {"name": None}, {"name": "root\nevil"}, {"name": "x:0:0"}, {"name": "Bmd Guest"},
                       {"name": "a" * 33}, {"name": ""}):
            with self.subTest(kwargs=kwargs), self.assertRaises(broker.BrokerError):
                self.identity(**kwargs)

    def test_identity_files_contain_exactly_one_account_and_files_only_lookup(self):
        files = broker.identity_files(IDENTITY)
        self.assertEqual(files["/etc/passwd"], "bmdguest:x:961275:961275::/tmp:/sbin/nologin\n")
        self.assertEqual(files["/etc/group"], "bmdguest:x:961275:\n")
        self.assertNotIn("sss", files["/etc/nsswitch.conf"])
        self.assertNotIn("ldap", files["/etc/nsswitch.conf"])

    def test_identity_pipes_carry_the_files_and_are_closed_afterwards(self):
        import os
        with broker.identity_pipes(IDENTITY) as fds:
            content = {dest: os.read(fd, 4096).decode() for dest, fd in fds.items()}
        self.assertEqual(content, broker.identity_files(IDENTITY))
        for fd in fds.values():
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_refused_identity_means_no_sandbox_is_started(self):
        def refuse():
            raise broker.BrokerError("identity_not_permitted")

        started = []
        result = broker.serve(CONFIG, "q", popen=lambda *a, **k: started.append(1), identity_fn=refuse,
                              out=io.StringIO())
        self.assertEqual((result, started), ((2, None), []))


class SandboxCommandTests(unittest.TestCase):
    def setUp(self):
        self.argv = broker.sandbox_argv(CONFIG, FDS, "bmdguest")

    def test_account_files_come_from_the_broker_never_the_host(self):
        data = [(self.argv[i + 1], self.argv[i + 2]) for i, a in enumerate(self.argv) if a == "--ro-bind-data"]
        self.assertEqual(sorted(data), [("11", "/etc/passwd"), ("12", "/etc/group"), ("13", "/etc/nsswitch.conf")])
        sources = [self.argv[i + 1] for i, a in enumerate(self.argv) if a in ("--ro-bind", "--ro-bind-try")]
        for host_file in ("/etc/passwd", "/etc/group", "/etc/nsswitch.conf", "/var/lib/sss", "/var/lib/sss/pipes",
                          "/run", "/var/run", "/etc/sssd", "/etc/openldap"):
            self.assertNotIn(host_file, sources)
        tail = self.argv[self.argv.index("bmd_guest.runtime"):]
        self.assertEqual(tail[tail.index("--expected-user") + 1], "bmdguest")

    def test_missing_identity_files_or_unsafe_user_are_refused(self):
        with self.assertRaises(broker.BrokerError):
            broker.sandbox_argv(CONFIG, {"/etc/passwd": 11}, "bmdguest")
        for user in ("", "root\n", "x:y", None):
            with self.subTest(user=user), self.assertRaises(broker.BrokerError):
                broker.sandbox_argv(CONFIG, FDS, user)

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


class _Pipe(io.BytesIO):
    """Keeps its contents readable after the broker closes it."""
    closed_by_broker = False

    def close(self):
        self.closed_by_broker = True


class FakeProcess:
    def __init__(self, lines):
        self.stdout = _Pipe("".join(json.dumps(line) + "\n" for line in lines).encode())
        self.stdin = _Pipe()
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
                              chat_fn=chat_fn, gate_fn=gate_fn, out=io.StringIO(),
                              identity_fn=lambda: IDENTITY, **kwargs)
        self.last_process = process
        sent = [json.loads(line) for line in process.stdin.getvalue().decode().splitlines()]
        return result, calls, sent

    def test_normal_session(self):
        lines = [{"op": "chat", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]},
                 {"op": "gate", "word": "identity", "input": None}, {"op": "final", "text": "answer"}]
        result, calls, sent = self.run_serve(lines)
        self.assertEqual(result, (0, "answer"))
        self.assertTrue(self.last_process.stdin.closed_by_broker and self.last_process.stdout.closed_by_broker)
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
        process.stdout = _Pipe(b"[" * 100000 + b"]" * 100000 + b"\n")
        result = broker.serve(CONFIG, "q", popen=lambda argv, **kw: process,
                              chat_fn=None, gate_fn=None, out=io.StringIO(), identity_fn=lambda: IDENTITY)
        self.assertEqual(result, (1, None))

    def test_answers_cannot_carry_terminal_escape_sequences(self):
        hostile = "ok\x1b]0;owned\x07\x1b[2J\x9b31m\x00 done\n\tnext line"
        cleaned = broker.terminal_safe(hostile)
        for char in ("\x1b", "\x07", "\x9b", "\x00"):
            self.assertNotIn(char, cleaned)
        self.assertIn("\n\tnext line", cleaned)

    def test_trace_shows_model_actions_and_gate_calls_safely(self):
        lines = [{"op": "chat", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]},
                 {"op": "gate", "word": "identity", "input": None}, {"op": "final", "text": "answer"}]
        process = FakeProcess(lines)
        trace = io.StringIO()
        broker.serve(CONFIG, "q", popen=lambda argv, **kw: process,
                     chat_fn=lambda c, m: '{"tool": "reference_search", "arguments": {"query": "k\x1b[2Jpoints"}}',
                     gate_fn=lambda c, w, d: {"ok": True}, out=io.StringIO(), identity_fn=lambda: IDENTITY, trace=trace)
        text = trace.getvalue()
        self.assertIn('[model] {"tool": "reference_search"', text)
        self.assertIn("[gate] identity -> ok=True", text)
        self.assertNotIn("\x1b", text)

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
