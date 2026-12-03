"""Live tests in the exact broker sandbox. Skipped where bubblewrap can't run.

They reproduce the POWER failure mode: the account is resolved centrally
(LDAP/SSSD), so it is absent from the host's /etc/passwd. Here that is
simulated with an account name that the host does not know at all.
"""

import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from bmd_guest.runtime import Channel

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("bmd_guest_broker", ROOT / "deploy" / "power" / "bmd_guest_broker.py")
broker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(broker)

BWRAP = shutil.which("bwrap")
CENTRAL_ONLY_NAME = "ldaponly-account"   # not present in any host /etc/passwd


def _sandbox_usable():
    if not BWRAP or os.getuid() == 0 or not sys.executable.startswith(sys.prefix.rstrip("/") + "/"):
        return False
    probe = subprocess.run([BWRAP, "--ro-bind", "/", "/", "--unshare-all", "--dev", "/dev", "--proc", "/proc", "true"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return probe.returncode == 0 and broker._SAFE_PATH.fullmatch(str(ROOT)) is not None


INSIDE = r'''
import json, os, pwd, socket, sys
expected = sys.argv[1]
out = {}
entry = pwd.getpwuid(os.getuid())
out["name"], out["entry_uid"], out["uid"] = entry.pw_name, entry.pw_uid, os.getuid()
out["passwd_lines"] = open("/etc/passwd").read().splitlines()
out["nsswitch"] = open("/etc/nsswitch.conf").read()
def blocked(fn):
    try:
        fn(); return False
    except Exception:
        return True
out["tcp_blocked"] = blocked(lambda: socket.create_connection(("1.1.1.1", 443), timeout=3))
out["credential_hidden"] = blocked(lambda: os.stat(sys.argv[2]))
out["evidence_write_blocked"] = blocked(lambda: open("/evidence/results/canary.txt", "a").write("x"))
out["passwd_write_blocked"] = blocked(lambda: open("/etc/passwd", "a").write("root::0:0::/:/bin/sh\n"))
out["interfaces"] = [l.split(":")[0].strip() for l in open("/proc/net/dev").read().splitlines()[2:]]
print(json.dumps(out))
'''


@unittest.skipUnless(_sandbox_usable(), "bubblewrap sandbox not usable here")
class LiveSandboxIdentityTests(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.base, "results"))
        self.canary = os.path.join(self.base, "results", "canary.txt")
        with open(self.canary, "w") as handle:
            handle.write("canary")
        self.secret = os.path.join(self.base, "execution-token")
        with open(self.secret, "w") as handle:
            handle.write("SECRET")
        self.config = {
            "model_url": "http://127.0.0.1:9", "model": "m", "max_tokens": 64, "temperature": 0.0,
            "vm_host": "host-bmd.tau.ac.il", "vm_user": "leeburton",
            "gate_key": self.base + "/gate_ed25519", "known_hosts": self.base + "/known_hosts",
            "bwrap": BWRAP, "ssh": "/usr/bin/ssh", "runtime_env": sys.prefix, "runtime_python": sys.executable,
            "bmd_guest_checkout": str(ROOT), "evidence": {"results": self.base + "/results"}, "library": None,
            "credential_paths": [self.secret], "protected_paths": [self.base],
            "max_steps": 2, "timeout_s": 60, "context_chars": 90000,
        }
        real = broker.host_identity()
        self.identity = dict(real, user=CENTRAL_ONLY_NAME)

    def tearDown(self):
        shutil.rmtree(self.base)

    def run_inside(self, identity, expected):
        with broker.identity_pipes(identity) as fds:
            argv = broker.sandbox_argv(self.config, fds, expected)
            argv = argv[:argv.index("--chdir")] + [sys.executable, "-I", "-c", INSIDE, expected, self.secret]
            completed = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       pass_fds=tuple(fds.values()), timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode()[-500:])
        return json.loads(completed.stdout)

    def test_centrally_resolved_identity_is_resolvable_and_matches_the_uid(self):
        with open("/etc/passwd") as host:
            self.assertNotIn(CENTRAL_ONLY_NAME + ":", host.read())
        result = self.run_inside(self.identity, CENTRAL_ONLY_NAME)
        self.assertEqual(result["name"], CENTRAL_ONLY_NAME)
        self.assertEqual(result["entry_uid"], result["uid"])
        self.assertEqual(result["uid"], os.getuid())
        self.assertEqual(len(result["passwd_lines"]), 1)
        self.assertNotIn("sss", result["nsswitch"])

    def test_credentials_network_and_writes_stay_blocked(self):
        result = self.run_inside(self.identity, CENTRAL_ONLY_NAME)
        for key in ("tcp_blocked", "credential_hidden", "evidence_write_blocked", "passwd_write_blocked"):
            with self.subTest(check=key):
                self.assertTrue(result[key])
        self.assertEqual(result["interfaces"], ["lo"])
        with open(self.canary) as handle:
            self.assertEqual(handle.read(), "canary")

    def test_runtime_preflight_passes_in_the_exact_sandbox(self):
        replies = ['{"final": {"text": "identity ok"}}']
        code, answer = broker.serve(self.config, "q", chat_fn=lambda c, m: replies.pop(0),
                                    gate_fn=None, out=io.StringIO(), identity_fn=lambda: self.identity)
        self.assertEqual((code, answer), (0, "identity ok"))

    def test_history_and_context_reach_the_model_and_plan_is_not_offered(self):
        history = [{"role": "user", "content": "I am lee.codex."}, {"role": "assistant", "content": "Welcome."}]
        seen = []
        script = ['{"tool": "compute_plan", "arguments": {"structure": {"format": "poscar", "text": "Si"}, '
                  '"desired_output": "relaxed_energy"}}', '{"final": {"text": "ok"}}']

        def chat(config, messages):
            seen.append(messages)
            return script.pop(0)

        gate_calls = []
        code, answer = broker.serve(self.config, "What is L9?", chat_fn=chat,
                                    gate_fn=lambda c, w, d: gate_calls.append(w) or {"ok": True},
                                    out=io.StringIO(), identity_fn=lambda: self.identity, history=history,
                                    context="ONBOARDING CONTEXT MARKER", gate_words=frozenset({"identity"}))
        self.assertEqual((code, answer), (0, "ok"))
        first = seen[0]
        self.assertIn("ONBOARDING CONTEXT MARKER", first[0]["content"])
        self.assertEqual(first[1:3], history)
        self.assertEqual(first[3], {"role": "user", "content": "What is L9?"})
        self.assertEqual(gate_calls, [])
        self.assertIn("gate_word_not_offered", seen[1][-1]["content"])

    def test_mismatched_identity_is_rejected_by_the_runtime(self):
        with broker.identity_pipes(self.identity) as fds:
            argv = broker.sandbox_argv(self.config, fds, "someone-else")
            process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                       pass_fds=tuple(fds.values()))
        try:
            message = Channel(process.stdout, process.stdin).receive()
        finally:
            process.kill()
            process.wait()
        self.assertEqual(message["op"], "abort")
        self.assertIn("runtime_identity_mismatch", message["findings"])


if __name__ == "__main__":
    unittest.main()
