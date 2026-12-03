"""Fail-closed runtime preflight. Passing it is NOT isolation evidence.

A future tool runtime must call require_isolation() before exposing any tool
and refuse to start (no tools, no fallback) when it raises. The checks detect
the specific broad-authority conditions found in the 2026-11-29 audit: the
runtime running as the shared guest or a personal account, execution
credentials or unrestricted SSH keys readable, an inherited SSH agent or token
environment, writable evidence or protected paths, no no_new_privs, and any
network interface besides loopback (the runtime's only channel is the broker
pipe).

The checks use only stat/access/statvfs, /proc/self/status and /proc/net/dev. They never open
or read credential files, and findings never include secret values.
Deployment acceptance still requires the independent tests in SECURITY.md.
"""

import os
import pwd
from dataclasses import dataclass, field
from typing import Mapping, Optional


DEFAULT_FORBIDDEN_ENV = frozenset({
    "SSH_AUTH_SOCK", "SSH_AGENT_PID", "BMD_RUN_API_TOKEN", "BMD_RUN_API_TOKEN_FILE",
    "BMD_API_TOKENS_FILE", "GITHUB_TOKEN", "GH_TOKEN", "GIT_ASKPASS", "SSH_ASKPASS",
})


class IsolationError(RuntimeError):
    def __init__(self, findings):
        self.findings = tuple(findings)
        super().__init__("Runtime isolation preflight failed: " + ", ".join(self.findings))


@dataclass(frozen=True)
class IsolationRequirements:
    """Operator configuration. Every list must be filled in deliberately."""

    forbidden_users: frozenset            # e.g. {"bmdguest", "leeburton"}
    credential_paths: tuple               # must be unreadable, e.g. execution-token, unrestricted keys
    evidence_roots: tuple                 # must be read-only mounts
    protected_paths: tuple                # must not be writable, e.g. Compute checkout, /bmd/shared
    forbidden_env: frozenset = field(default=DEFAULT_FORBIDDEN_ENV)
    require_no_new_privs: bool = True
    # The runtime must have no network: its only channel is the broker pipe.
    require_no_network: bool = True
    # The account the broker verified on the host; the sandbox must resolve
    # the running UID to exactly this name.
    expected_user: Optional[str] = None


def _access(path: str, mode: int) -> bool:
    if os.access in os.supports_effective_ids:
        return os.access(path, mode, effective_ids=True)
    return os.access(path, mode)


def _no_new_privs() -> Optional[bool]:
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as status:
            for line in status:
                if line.startswith("NoNewPrivs:"):
                    return line.split(":", 1)[1].strip() == "1"
    except OSError:
        return None
    return None


def _network_interfaces() -> Optional[set]:
    try:
        with open("/proc/net/dev", encoding="ascii", errors="replace") as table:
            lines = table.read().splitlines()[2:]
    except OSError:
        return None
    return {line.split(":", 1)[0].strip() for line in lines if ":" in line}


def isolation_findings(requirements: IsolationRequirements,
                       environ: Optional[Mapping[str, str]] = None) -> list:
    environ = os.environ if environ is None else environ
    findings = []
    euid = os.geteuid()
    if euid == 0:
        findings.append("runs_as_root")
    try:
        user = pwd.getpwuid(euid).pw_name
    except KeyError:
        user = None
    if user is None or user in requirements.forbidden_users:
        findings.append("broad_or_unknown_runtime_identity")
    elif requirements.expected_user is not None and user != requirements.expected_user:
        findings.append("runtime_identity_mismatch")
    for name in sorted(requirements.forbidden_env):
        if name in environ:
            findings.append("inherited_credential_environment:" + name)
    if not requirements.credential_paths:
        findings.append("no_credential_paths_configured")
    for index, path in enumerate(requirements.credential_paths):
        if _access(path, os.R_OK):
            findings.append("credential_readable:%d" % index)
    if not requirements.evidence_roots:
        findings.append("no_evidence_roots_configured")
    for index, root in enumerate(requirements.evidence_roots):
        try:
            readonly_mount = bool(os.statvfs(root).f_flag & os.ST_RDONLY)
        except OSError:
            findings.append("evidence_root_unavailable:%d" % index)
            continue
        if not readonly_mount:
            findings.append("evidence_root_not_readonly_mount:%d" % index)
        if _access(root, os.W_OK):
            findings.append("evidence_root_writable:%d" % index)
    if not requirements.protected_paths:
        findings.append("no_protected_paths_configured")
    for index, path in enumerate(requirements.protected_paths):
        if _access(path, os.W_OK):
            findings.append("protected_path_writable:%d" % index)
    if requirements.require_no_new_privs and _no_new_privs() is not True:
        findings.append("no_new_privs_not_set")
    if requirements.require_no_network:
        interfaces = _network_interfaces()
        if interfaces is None or not interfaces <= {"lo"}:
            findings.append("network_interfaces_present")
    return findings


def require_isolation(requirements: IsolationRequirements,
                      environ: Optional[Mapping[str, str]] = None) -> None:
    findings = isolation_findings(requirements, environ)
    if findings:
        raise IsolationError(findings)
