"""Fail-closed preflight tests. Passing preflight is not isolation evidence."""

import os
import pwd
import shutil
import tempfile
import unittest
from unittest.mock import patch

from bmd_guest import preflight
from bmd_guest.preflight import IsolationError, IsolationRequirements, isolation_findings, require_isolation


class _ReadOnlyStat:
    f_flag = os.ST_RDONLY


class _WritableStat:
    f_flag = 0


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.credential = os.path.join(self.base, "execution-token")
        with open(self.credential, "w") as handle:
            handle.write("canary")
        self.evidence = os.path.join(self.base, "evidence")
        self.protected = os.path.join(self.base, "bmd-compute")
        os.makedirs(self.evidence)
        os.makedirs(self.protected)
        self.me = pwd.getpwuid(os.geteuid()).pw_name

    def tearDown(self):
        shutil.rmtree(self.base)

    def requirements(self, **overrides):
        values = dict(forbidden_users=frozenset({"bmdguest", "leeburton"}),
                      credential_paths=(self.credential,), evidence_roots=(self.evidence,),
                      protected_paths=(self.protected,))
        values.update(overrides)
        return IsolationRequirements(**values)

    def test_every_broad_authority_condition_from_the_audit_is_reported(self):
        # In this unsandboxed test process every hazard is present.
        with patch.object(preflight, "_no_new_privs", return_value=False):
            findings = isolation_findings(
                self.requirements(forbidden_users=frozenset({self.me})),
                environ={"SSH_AUTH_SOCK": "/tmp/agent", "BMD_RUN_API_TOKEN_FILE": "/x"})
        expected = {"broad_or_unknown_runtime_identity",
                    "inherited_credential_environment:BMD_RUN_API_TOKEN_FILE",
                    "inherited_credential_environment:SSH_AUTH_SOCK",
                    "credential_readable:0", "evidence_root_writable:0",
                    "protected_path_writable:0", "no_new_privs_not_set"}
        if os.geteuid() != 0:
            expected.add("evidence_root_not_readonly_mount:0")
        self.assertTrue(expected <= set(findings), findings)
        with self.assertRaises(IsolationError):
            require_isolation(self.requirements(forbidden_users=frozenset({self.me})),
                              environ={"SSH_AUTH_SOCK": "/tmp/agent"})

    def test_findings_never_contain_secret_values_or_paths(self):
        with patch.object(preflight, "_no_new_privs", return_value=False):
            findings = isolation_findings(self.requirements(),
                                          environ={"GITHUB_TOKEN": "ghp_SECRET_VALUE"})
        joined = " ".join(findings)
        self.assertNotIn("ghp_SECRET_VALUE", joined)
        self.assertNotIn(self.base, joined)

    def test_preflight_never_reads_credential_contents(self):
        real_open = open

        def guarded(path, *args, **kwargs):
            if str(path) not in ("/proc/self/status", "/proc/net/dev"):
                raise AssertionError("unexpected file read")
            return real_open(path, *args, **kwargs)

        with patch("builtins.open", side_effect=guarded):
            isolation_findings(self.requirements(), environ={})

    def test_empty_configuration_fails_closed(self):
        with patch.object(preflight, "_no_new_privs", return_value=True):
            findings = isolation_findings(self.requirements(
                credential_paths=(), evidence_roots=(), protected_paths=()), environ={})
        self.assertTrue({"no_credential_paths_configured", "no_evidence_roots_configured",
                         "no_protected_paths_configured"} <= set(findings))

    def test_missing_evidence_root_and_unknown_no_new_privs_fail_closed(self):
        with patch.object(preflight, "_no_new_privs", return_value=None):
            findings = isolation_findings(self.requirements(
                evidence_roots=(os.path.join(self.base, "absent"),)), environ={})
        self.assertIn("evidence_root_unavailable:0", findings)
        self.assertIn("no_new_privs_not_set", findings)

    def test_passes_only_when_every_restriction_is_present(self):
        def no_access(path, mode, **kwargs):
            return False

        with patch.object(preflight, "_no_new_privs", return_value=True), \
             patch.object(preflight, "_network_interfaces", return_value={"lo"}), \
             patch.object(preflight, "_access", side_effect=no_access), \
             patch("os.statvfs", return_value=_ReadOnlyStat()), \
             patch("os.geteuid", return_value=4242), \
             patch("pwd.getpwuid") as getpwuid:
            getpwuid.return_value.pw_name = "bmd-observer"
            require_isolation(self.requirements(), environ={"PATH": "/usr/bin"})
            # Losing any single restriction makes it fail again.
            with patch("os.statvfs", return_value=_WritableStat()):
                with self.assertRaises(IsolationError):
                    require_isolation(self.requirements(), environ={})
            getpwuid.return_value.pw_name = "bmdguest"
            with self.assertRaises(IsolationError):
                require_isolation(self.requirements(), environ={})
            getpwuid.return_value.pw_name = "bmd-observer"
            with patch.object(preflight, "_network_interfaces", return_value={"lo", "eth0"}):
                with self.assertRaises(IsolationError) as error:
                    require_isolation(self.requirements(), environ={})
                self.assertEqual(error.exception.findings, ("network_interfaces_present",))
            with patch.object(preflight, "_network_interfaces", return_value=None):
                with self.assertRaises(IsolationError):
                    require_isolation(self.requirements(), environ={})

    def test_identity_must_match_the_brokers_verified_account(self):
        with patch.object(preflight, "_no_new_privs", return_value=True), \
             patch.object(preflight, "_network_interfaces", return_value={"lo"}):
            ok = isolation_findings(self.requirements(forbidden_users=frozenset(), expected_user=self.me), environ={})
            self.assertNotIn("runtime_identity_mismatch", ok)
            bad = isolation_findings(self.requirements(forbidden_users=frozenset(), expected_user="someoneelse"),
                                     environ={})
            self.assertIn("runtime_identity_mismatch", bad)
            with patch("pwd.getpwuid", side_effect=KeyError("unresolvable")):
                unknown = isolation_findings(self.requirements(forbidden_users=frozenset(), expected_user=self.me),
                                             environ={})
            self.assertIn("broad_or_unknown_runtime_identity", unknown)

    def test_root_and_unknown_identities_are_refused(self):
        with patch("os.geteuid", return_value=0), \
             patch.object(preflight, "_no_new_privs", return_value=True):
            self.assertIn("runs_as_root", isolation_findings(self.requirements(), environ={}))
        with patch("pwd.getpwuid", side_effect=KeyError("unknown")), \
             patch.object(preflight, "_no_new_privs", return_value=True):
            self.assertIn("broad_or_unknown_runtime_identity",
                          isolation_findings(self.requirements(), environ={}))


if __name__ == "__main__":
    unittest.main()
