"""Offline tests for the VM forced-command gate (deploy/vm/bmd_guest_gate.py).

They show the gate's dispatch is closed and fails before contacting Compute.
They are not evidence that sshd binds the key to the gate (see V-checks).
"""

import ast
import importlib.util
import io
import json
import os
import pathlib
import shutil
import tempfile
import unittest

GATE_PATH = pathlib.Path(__file__).resolve().parent.parent / "deploy" / "vm" / "bmd_guest_gate.py"
_spec = importlib.util.spec_from_file_location("bmd_guest_gate", GATE_PATH)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

TOKEN = "bmdc1.0123456789abcdef.SECRET_TOKEN_CANARY"
OBSERVER = "bmd-guest-observer"
PLAN = {"structure": {"format": "poscar", "text": "Si"}, "workflow": {"desired_output": "relaxed_energy"}}


def identity(**overrides):
    document = {"service": "bmd-compute", "api_version": "v1", "scopes": ["plan"], "principal": OBSERVER}
    document.update(overrides)
    return document


class FakeCompute:
    def __init__(self, identity_document=None, plan_status=200, plan_body=None):
        self.calls = []
        self.identity_document = identity() if identity_document is None else identity_document
        self.plan_status = plan_status
        self.plan_body = {"schema": "bmd_compute.api.plan"} if plan_body is None else plan_body

    def __call__(self, method, path, token, body=None):
        self.calls.append((method, path, body))
        if (method, path) == ("GET", "/api/v1/identity"):
            return 200, json.dumps(self.identity_document).encode()
        if (method, path) == ("POST", "/api/v1/plans"):
            return self.plan_status, json.dumps(self.plan_body).encode()
        raise AssertionError("unexpected route")


class FakeRunner:
    def __init__(self, stdout=b'{"schema_version": 1}', returncode=0):
        self.calls = []
        self.stdout, self.returncode = stdout, returncode

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return type("Completed", (), {"returncode": self.returncode, "stdout": self.stdout})()


class GateFixture(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.token_file = os.path.join(self.base, "observer-plan-token")
        with open(self.token_file, "w") as handle:
            handle.write(TOKEN + "\n")
        os.chmod(self.token_file, 0o600)
        self.config = {"compute_checkout": "/srv/compute", "compute_python": "/srv/env/bin/python",
                       "token_file": self.token_file, "expected_principal": OBSERVER}

    def tearDown(self):
        shutil.rmtree(self.base)

    def call(self, command, stdin=b"", transport=None, runner=None):
        out = io.StringIO()
        transport = FakeCompute() if transport is None else transport
        runner = FakeRunner() if runner is None else runner
        code = gate.run(command, io.BytesIO(stdin), out, config_loader=lambda: self.config,
                        transport=transport, runner=runner)
        text = out.getvalue()
        self.assertNotIn("SECRET_TOKEN_CANARY", text)
        return code, json.loads(text), transport, runner


class DispatchTests(GateFixture):
    def test_only_three_literal_operations_exist(self):
        self.assertEqual(set(gate.OPERATIONS), {"identity", "capabilities", "plan"})

    def test_anything_else_is_refused_before_any_action(self):
        for command in (None, "", "submit", "prepare", "cancel", "attempts", "shell", "bash",
                        "PLAN", " plan", "plan ", "plan\n", "plan;id", "plan && id", "identity extra",
                        "capabilities --section x", "scp -t /tmp", "internal-sftp", "git-upload-pack x",
                        "rsync --server . /", "python3", "/bin/sh -c id", "$(id)"):
            with self.subTest(command=command):
                code, reply, transport, runner = self.call(command, json.dumps(PLAN).encode())
                self.assertEqual((code, reply), (1, {"ok": False, "error": "operation_not_permitted"}))
                self.assertEqual((transport.calls, runner.calls), ([], []))

    def test_identity_returns_only_a_verified_plan_only_observer(self):
        code, reply, transport, _ = self.call("identity")
        self.assertEqual(code, 0)
        self.assertEqual(reply["body"]["principal"], OBSERVER)
        self.assertEqual(transport.calls, [("GET", "/api/v1/identity", None)])


class CredentialTests(GateFixture):
    def test_broader_or_foreign_tokens_are_never_used_for_planning(self):
        for document in (identity(scopes=["plan", "read"]), identity(scopes=["plan", "submit"]),
                         identity(scopes=["prepare"]), identity(principal="lee-benchmark"),
                         identity(service="other"), []):
            transport = FakeCompute(identity_document=document)
            with self.subTest(document=document):
                code, reply, _, _ = self.call("plan", json.dumps(PLAN).encode(), transport=transport)
                self.assertEqual((code, reply["error"]), (1, "identity_not_plan_only_observer"))
                self.assertNotIn("POST", [method for method, _, _ in transport.calls])

    def test_unsafe_or_missing_token_files_fail_closed(self):
        os.chmod(self.token_file, 0o640)
        code, reply, transport, _ = self.call("identity")
        self.assertEqual((code, reply["error"], transport.calls), (1, "token_file_unsafe", []))
        os.chmod(self.token_file, 0o600)
        link = os.path.join(self.base, "link")
        os.symlink(self.token_file, link)
        self.config["token_file"] = link
        self.assertEqual(self.call("identity")[1]["error"], "token_unavailable")
        self.config["token_file"] = os.path.join(self.base, "absent")
        self.assertEqual(self.call("identity")[1]["error"], "token_unavailable")

    def test_capabilities_needs_no_token(self):
        os.remove(self.token_file)
        code, reply, transport, runner = self.call("capabilities")
        self.assertEqual((code, reply["body"]), (0, {"schema_version": 1}))
        self.assertEqual(transport.calls, [])


class PlanTests(GateFixture):
    def test_valid_plan_is_forwarded_verbatim_after_identity_check(self):
        raw = json.dumps(PLAN).encode()
        code, reply, transport, _ = self.call("plan", raw)
        self.assertEqual(code, 0)
        self.assertEqual(transport.calls, [("GET", "/api/v1/identity", None),
                                           ("POST", "/api/v1/plans", raw)])

    def test_compute_rejections_are_returned_as_evidence_not_retried(self):
        body = {"error": {"code": "calculation_invalid",
                          "diagnostic_code": "hse06_soc_not_supported_for_new_calculations"}}
        transport = FakeCompute(plan_status=422, plan_body=body)
        code, reply, _, _ = self.call("plan", json.dumps(PLAN).encode(), transport=transport)
        self.assertEqual((code, reply["status"], reply["body"]), (0, 422, body))
        self.assertEqual(len(transport.calls), 2)

    def test_malformed_or_authority_bearing_plans_never_reach_compute(self):
        bad = [b"", b"not json", b"[]", b"null", b'{"structure":{}}',
               json.dumps({**PLAN, "submit": True}).encode(),
               json.dumps({**PLAN, "attempt_id": "x"}).encode(),
               json.dumps({**PLAN, "expected_plan_digest": "x"}).encode(),
               b'{"structure":{},"workflow":{},"workflow":{"submit":true}}',
               b'{"structure":{},"workflow":{"x":NaN}}',
               b"x" * (gate.MAX_REQUEST_BYTES + 1)]
        for raw in bad:
            with self.subTest(raw=raw[:40]):
                code, reply, transport, _ = self.call("plan", raw)
                self.assertEqual(code, 1)
                self.assertEqual(transport.calls, [])


class CapabilityTests(GateFixture):
    def test_producer_argv_is_fixed_and_isolated(self):
        _, _, _, runner = self.call("capabilities", b"ignored stdin")
        (argv, kwargs), = runner.calls
        self.assertEqual(argv, ["/srv/env/bin/python", "-B", "-E", "-s", "-m",
                                "backend.calculations.capabilities"])
        self.assertEqual(kwargs["cwd"], "/srv/compute")
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(set(kwargs["env"]), {"PATH", "LANG", "HOME"})

    def test_producer_failures_are_reported_not_fabricated(self):
        for runner in (FakeRunner(returncode=1), FakeRunner(stdout=b"not json"),
                       FakeRunner(stdout=b"x" * (gate.MAX_RESPONSE_BYTES + 1))):
            with self.subTest(rc=runner.returncode):
                code, reply, _, _ = self.call("capabilities", runner=runner)
                self.assertEqual(code, 1)
                self.assertFalse(reply["ok"])


class TransportTests(unittest.TestCase):
    def test_transport_refuses_every_route_but_the_two(self):
        for method, path in (("PUT", "/api/v1/attempts/x"), ("GET", "/api/v1/attempts/x"),
                             ("POST", "/api/v1/structure-search-attempts/x/observations"),
                             ("POST", "/submit"), ("POST", "/prepare-remote"), ("GET", "/"),
                             ("POST", "/api/v1/identity"), ("GET", "/api/v1/plans"),
                             ("GET", "/api/v1/identity?x=1"), ("POST", "/api/v1/plans/../attempts")):
            with self.subTest(method=method, path=path):
                with self.assertRaises(gate.GateError) as error:
                    gate.http(method, path, TOKEN)
                self.assertEqual(str(error.exception), "route_not_permitted")

    def test_gate_source_has_no_shell_or_other_routes(self):
        source = GATE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                self.assertIs(node.value.value, False)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                self.assertNotIn(node.attr, {"system", "popen", "execv", "execvp", "write", "remove",
                                             "unlink", "rename", "replace", "chmod"})
        strings = {node.value for node in ast.walk(tree)
                   if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertEqual({s for s in strings if s.startswith("/api/")},
                         {"/api/v1/identity", "/api/v1/plans"})
        self.assertNotIn("0.0.0.0", source)

    def test_config_must_be_exact_and_absolute(self):
        base = tempfile.mkdtemp()
        try:
            path = os.path.join(base, "gate.json")
            good = {"compute_checkout": "/a", "compute_python": "/b", "token_file": "/c",
                    "expected_principal": OBSERVER}
            for config in ({}, {**good, "extra": "x"}, {**good, "token_file": "relative"},
                           {**good, "expected_principal": ""}, [], "x"):
                with open(path, "w") as handle:
                    json.dump(config, handle)
                with self.subTest(config=config), self.assertRaises(gate.GateError):
                    gate.load_config(path)
            with open(path, "w") as handle:
                json.dump(good, handle)
            self.assertEqual(gate.load_config(path), good)
        finally:
            shutil.rmtree(base)


if __name__ == "__main__":
    unittest.main()
