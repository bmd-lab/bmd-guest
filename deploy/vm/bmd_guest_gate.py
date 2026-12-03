#!/usr/bin/env python3
"""BMD Guest VM gate: the only program the BMD Guest SSH key can run.

Installed on the BMD Compute VM and bound to one key by sshd:

    restrict,command="/usr/bin/python3 -I <INSTALL_DIR>/bmd_guest_gate.py",from="<POWER_IPS>" ssh-ed25519 ...

`restrict` disables PTY, agent, X11, user rc and every kind of forwarding, so
the key cannot reach the Compute listener (or anything else) directly. sshd
runs this file whatever the client asks for; the requested words arrive in
SSH_ORIGINAL_COMMAND and must be exactly one of:

    identity       GET  /api/v1/identity   (observer token, plan scope only)
    capabilities   the fixed Compute capability producer, no arguments
    plan           POST /api/v1/plans      (request JSON on stdin)

Nothing else is reachable: no attempts, prepare, submit, cancel, observation
or browser route, no shell and no file access for the caller. The
plan-only observer token stays on the VM and is never printed. Every reply is
one JSON document on stdout. Standard library only; no dependency on
BMD Run or the Compute code base besides its documented machine API and
capability producer.
"""

import json
import os
import stat
import subprocess
import sys
import urllib.error
import urllib.request

CONFIG_PATH = os.path.expanduser("~/.config/bmd-guest/gate.json")
API_ORIGIN = "http://127.0.0.1:8000"
IDENTITY_PATH = "/api/v1/identity"
PLAN_PATH = "/api/v1/plans"
PLAN_FIELDS = frozenset({"structure", "workflow", "resources"})
MAX_REQUEST_BYTES = 3 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
HTTP_TIMEOUT_S = 120
PRODUCER_TIMEOUT_S = 90
CONFIG_FIELDS = frozenset({"compute_checkout", "compute_python", "token_file", "expected_principal"})


class GateError(Exception):
    """A constant, safe error code. Never carries token or request contents."""


def load_config(path=CONFIG_PATH):
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        raise GateError("gate_not_configured") from None
    if type(config) is not dict or set(config) != CONFIG_FIELDS:
        raise GateError("gate_not_configured")
    if not all(type(value) is str and value for value in config.values()):
        raise GateError("gate_not_configured")
    for key in ("compute_checkout", "compute_python", "token_file"):
        if not os.path.isabs(config[key]):
            raise GateError("gate_not_configured")
    return config


def read_token(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise GateError("token_unavailable") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise GateError("token_file_unsafe")
        token = os.read(fd, 4096).decode("ascii", "strict").strip()
    except (OSError, UnicodeError):
        raise GateError("token_unavailable") from None
    finally:
        os.close(fd)
    if not token.startswith("bmdc1.") or any(char.isspace() for char in token):
        raise GateError("token_unavailable")
    return token


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def http(method, path, token, body=None):
    """One request to the loopback machine API. Only the two literal routes."""
    if (method, path) not in {("GET", IDENTITY_PATH), ("POST", PLAN_PATH)}:
        raise GateError("route_not_permitted")
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(API_ORIGIN + path, data=body, method=method, headers=headers)
    try:
        response = _OPENER.open(request, timeout=HTTP_TIMEOUT_S)
    except urllib.error.HTTPError as error:
        response = error
    except (urllib.error.URLError, OSError):
        raise GateError("compute_unavailable") from None
    with response:
        payload = response.read(MAX_RESPONSE_BYTES + 1)
        status = response.status if hasattr(response, "status") else response.code
    if len(payload) > MAX_RESPONSE_BYTES:
        raise GateError("response_too_large")
    return status, payload


def _json_document(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise GateError("invalid_request")
            result[key] = value
        return result

    def constant(_value):
        raise GateError("invalid_request")

    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except GateError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise GateError("invalid_json") from None


def checked_identity(config, token, transport):
    status, payload = transport("GET", IDENTITY_PATH, token)
    if status != 200:
        raise GateError("identity_check_failed")
    identity = _json_document(payload)
    if (type(identity) is not dict or identity.get("service") != "bmd-compute"
            or identity.get("scopes") != ["plan"]
            or identity.get("principal") != config["expected_principal"]):
        # A broader or different token is a configuration error, never used.
        raise GateError("identity_not_plan_only_observer")
    return identity


def op_identity(config, token, stdin, transport, runner):
    return 200, checked_identity(config, token, transport)


def op_plan(config, token, stdin, transport, runner):
    raw = stdin.read(MAX_REQUEST_BYTES + 1)
    if len(raw) > MAX_REQUEST_BYTES:
        raise GateError("request_too_large")
    document = _json_document(raw)
    if (type(document) is not dict or not {"structure", "workflow"} <= set(document)
            or not set(document) <= PLAN_FIELDS):
        raise GateError("invalid_request")
    checked_identity(config, token, transport)
    status, payload = transport("POST", PLAN_PATH, token, raw)
    # Compute's own errors (e.g. 422 with a diagnostic code) are returned as
    # evidence; the gate never retries, substitutes or relaxes anything.
    return status, _json_document(payload)


def op_capabilities(config, token, stdin, transport, runner):
    try:
        completed = runner(
            [config["compute_python"], "-B", "-E", "-s", "-m", "backend.calculations.capabilities"],
            cwd=config["compute_checkout"],
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": os.path.expanduser("~")},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=PRODUCER_TIMEOUT_S, shell=False, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise GateError("capability_producer_failed") from None
    if completed.returncode != 0 or len(completed.stdout) > MAX_RESPONSE_BYTES:
        raise GateError("capability_producer_failed")
    return 200, _json_document(completed.stdout)


OPERATIONS = {"identity": op_identity, "capabilities": op_capabilities, "plan": op_plan}
NEEDS_TOKEN = frozenset({"identity", "plan"})


def run(command, stdin, stdout, config_loader=load_config, transport=http, runner=subprocess.run):
    """Dispatch exactly one literal operation; return the process exit code."""
    try:
        if type(command) is not str or command not in OPERATIONS:
            raise GateError("operation_not_permitted")
        config = config_loader()
        token = read_token(config["token_file"]) if command in NEEDS_TOKEN else None
        status, body = OPERATIONS[command](config, token, stdin, transport, runner)
        reply, code = {"ok": True, "operation": command, "status": status, "body": body}, 0
    except GateError as error:
        reply, code = {"ok": False, "error": str(error)}, 1
    stdout.write(json.dumps(reply, sort_keys=True))
    stdout.write("\n")
    stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(run(os.environ.get("SSH_ORIGINAL_COMMAND"), sys.stdin.buffer, sys.stdout))
