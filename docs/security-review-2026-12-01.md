# Security review: broker and VM gate (2026-12-01)

Scope: `deploy/power/bmd_guest_broker.py`, `deploy/vm/bmd_guest_gate.py`, and
how model output reaches them through `bmd_guest/runtime.py`. Threat: the
model, the evidence it reads, or a compromised runtime trying to make anything
write, submit, cancel or reach a service other than the allowed ones.

## Trust chain for model-generated content

```
model text ─► runtime (sandbox, no network) ─► broker (POWER) ─► sshd forced command ─► gate (VM) ─► Compute loopback
 untrusted     parse_model_turn: exactly one     re-validates       restrict: no shell,     3 literal words;     GET identity,
               JSON doc, closed operation set,   every line; only   PTY or forwarding;      plan-only identity   POST plans only
               bounded fields, no paths/URLs/    chat|gate; fixed   from= POWER IPs         check before plan
               commands accepted                 destinations
```

Model output is never executed, evaluated or used to pick a destination,
host, path, command, credential or HTTP method at any stage. The most it can
do is choose among the seven read operations and fill bounded data fields.
Every later stage re-checks on its own, without trusting the earlier ones. A
fully compromised runtime can still only send chat text to the configured
model and run `identity`, `capabilities` or `plan`, and the VM checks those
again.

## Findings

| Check | Broker | Gate | Result |
| --- | --- | --- | --- |
| Arbitrary destinations | Model URL, VM host and user come only from the strict operator config (regex-checked). The HTTP path is a constant. Proxies (`ProxyHandler({})`) and redirects are disabled. ssh runs with `-F /dev/null` (no user or system ssh config, so no `ProxyCommand`) | Origin `127.0.0.1:8000` and the two paths are constants. `http()` refuses any other method/path pair. No proxies, no redirects | No issue |
| Command injection | `subprocess` argv lists, `shell=False`. The sandbox has no network, so it has no other process to drive | The word must equal one of three strings exactly; anything else (`plan;id`, `scp -t`, `internal-sftp`, spaces, newlines) is refused before any action. The producer argv is fixed, `shell=False` | No issue |
| Argument injection | Word allowlisted; `--` before host; user via `-l` (regex). **Hardened:** config paths now reject spaces, commas and control characters, which could otherwise split an `-o Key=value` option | No model-controlled arguments; plan JSON goes on stdin only | Hardened (operator config only; never model-reachable) |
| Path escapes | No model paths. The sandbox has read-only binds only, from config | No model paths; token opened `O_NOFOLLOW`, owner and mode checked | No issue; evidence reader covered by its own tests |
| Unintended HTTP methods | POST to the chat endpoint only; the runtime can't add fields (`tools`, `chat_template` and similar extra vLLM parameters are never forwarded) | GET identity and POST plans only, re-checked inside `http()` | No issue |
| Beyond the allowlist | Only `chat`/`gate` (plus `final`/`abort`); unknown ops, extra fields or wrong roles end the session; step and time limits; plan input key allowlist and size cap | Plan keys limited to structure/workflow/resources; a broader, foreign or unexpected token identity is refused before any plan | No issue |
| Malformed pipe input | **Fixed:** deeply nested JSON from the runtime raised `RecursionError` and crashed the broker (fail-closed, but uncleanly). It now ends the session cleanly | Already handled | Fixed |
| Output to the operator's terminal | **Fixed:** model text was printed raw, so it could carry terminal escape sequences. Control characters are now replaced before printing | JSON output is escaped | Fixed |
| Host-key trust | **Hardened:** `GlobalKnownHostsFile=/dev/null`, so only the pinned `known_hosts` is trusted | n/a | Hardened |

## Follow-up: sandbox identity on POWER

On POWER, accounts resolve centrally (LDAP/SSSD), so the host's
`/etc/passwd` has no `bmdguest` entry and the sandbox (correctly) can't reach
SSSD. The runtime's preflight therefore failed with
`broad_or_unknown_runtime_identity`. The fix keeps the check and makes the
identity resolvable:

- The broker reads its own account on the host (`host_identity`). It refuses
  root, a real/effective UID mismatch, an entry whose UID differs, and names
  outside `[a-z_][a-z0-9_.-]{0,31}`, which rules out line or field injection.
- It passes the sandbox a one-line `/etc/passwd` and `/etc/group` and a
  files-only `/etc/nsswitch.conf` through `--ro-bind-data` pipes. Nothing is
  written to disk, the host's account files are no longer bound at all (so
  other users' names aren't visible either), and no SSSD, LDAP or nscd socket
  is exposed.
- The runtime gets `--expected-user`, and the preflight now also reports
  `runtime_identity_mismatch` if the UID resolves to any other name. The
  existing unknown-identity and root checks are unchanged.
- Live tests (`tests/test_sandbox_live.py`) reproduce the central-account case
  in the exact sandbox. The escape probe now also checks identity, the
  account list and name-service sockets.

## Residual risks (accepted or operational)

- **Trust points.** The broker runs as `bmdguest`, which can read the
  execution token, and the gate runs as `leeburton`. Their code is short,
  standard library only and tested. Install both from the reviewed commit and
  record their SHA-256.
- **Kernel.** The sandbox relies on Linux namespaces. A kernel vulnerability
  in user namespaces would bypass any unprivileged sandbox. Keep POWER's
  kernel patched; this is the administrators' responsibility.
- **Model endpoint authenticity.** vLLM is plain HTTP inside the cluster
  without an API key (optional O1). A spoofed endpoint could feed hostile
  "model" text, but model text is already treated as untrusted, so the
  possible actions stay the same.
- **Confidentiality.** Evidence and library text go to the vLLM node over
  cluster HTTP. That's a confidentiality consideration, not a write path.
- **VM login shell.** sshd runs the forced command via `leeburton`'s shell,
  which on some distributions sources `~/.bashrc`. That's not
  attacker-controlled, but any output it prints would corrupt the gate's JSON.
  Acceptance check S6 detects this.
- **Resource use.** Each session is bounded by `max_steps` and `timeout_s`.
  There's no global rate limit on gate calls (optional O4 audit log).
