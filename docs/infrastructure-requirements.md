# Read-only deployment plan for BMD Guest

Status: **S1–S4 and the onboarding steps O1–O4 (`docs/onboarding.md`) have
been carried out on POWER; S5–S8 have not been reported as done.** No further
production service, SSH key, credential, permission or SLURM job is changed
until the PI approves the remaining live steps in §4.

Scope decision (PI, 2026-12-01): BMD Compute keeps listening on
`0.0.0.0:8000` for human users behind the university network and VPN. Its
listener, browser routes and authentication are **not** changed by this
project. The goal is narrower: BMD Guest's model runtime must be technically incapable
of modifying the research environment, even though it runs inside that
trusted network.

## 1. Architecture

```
POWER login node, account bmdguest
│
├─ broker (deploy/power/bmd_guest_broker.py)        the only component with network access
│    ├─ chat  → POST <vLLM>/v1/chat/completions      configured model, JSON mode
│    └─ gate  → ssh -T -i gate_ed25519 leeburton@VM identity|capabilities|plan
│         ▲ one JSON line per request, re-validated; anything else ends the session
│         │ stdin/stdout pipe
└─ bubblewrap sandbox: every namespace unshared
     no network interface except its own loopback, empty environment,
     read-only binds only, no home directory, no ~/.ssh, no tokens, no gate key
     └─ bmd_guest.runtime: model loop, request parser, evidence reader, reference library
          /evidence/<alias>   approved result directories (read-only)
          /library            reference library (read-only)

VM, account leeburton
└─ sshd: restrict,command="python3 -I …/bmd_guest_gate.py",from="<POWER IPs>"
     identity     → GET  127.0.0.1:8000/api/v1/identity    plan-only observer token, stays on the VM
     plan         → POST 127.0.0.1:8000/api/v1/plans       pure computation, nothing recorded
     capabilities → fixed Compute capability producer, no arguments
```

Why this is read-only even though BMD Compute's browser routes are open on
the network:

- **The runtime has no network.** It can't open a connection to
  `host-bmd:8000/submit` or anywhere else, because its network namespace
  contains only its own loopback. This holds whatever bug or prompt injection
  affects the runtime's code.
- **The broker can't be repurposed.** It accepts only `chat` with a
  configured model URL, and `gate` with one of three words. A compromised
  runtime can make it do nothing else.
- **The VM enforces the gate again.** The key is bound to the gate by sshd
  (`restrict` disables shell, PTY and all forwarding). The gate itself calls
  only two loopback routes, with a token that is exactly `["plan"]`.
- **The runtime holds no credential.** The execution token,
  `id_ed25519_bmd_vm` and the gate key don't exist inside the sandbox.
- **Nothing it can see is writable research data.** Evidence, library,
  checkout and system files are read-only binds. Only a private, empty
  `/tmp` tmpfs is writable, and it disappears with the session.

## 2. Status

### Implemented and tested in the repository

| Protection | Where | Evidence |
| --- | --- | --- |
| Closed request protocol: 7 read operations + final answer, bounded, duplicate-key and injection safe | `bmd_guest/readonly_protocol.py` | `tests/test_readonly_protocol.py` |
| Contained evidence reader (no symlinks, no `..`, regular files only, O_RDONLY) | `bmd_guest/evidence.py` | `tests/test_evidence_reader.py` (real tree, canaries) |
| Reference library, read-only, with citations | `bmd_guest/library.py`, `tools/build_reference_library.py` | `tests/test_reference_library.py`, smoke test on Compute docs |
| Tool loop: one validated request per turn, step budget, context trimming | `bmd_guest/runtime.py` | `tests/test_runtime.py` |
| Fail-closed preflight, including "no network interface besides lo" | `bmd_guest/preflight.py` | `tests/test_preflight.py` |
| Static guard: no write, exec, network or dynamic-code primitives in `bmd_guest/` | `tests/test_no_mutation_capability.py` | CI |
| Broker: sandbox command, two exits, re-validation, step and time limits | `deploy/power/bmd_guest_broker.py` | `tests/test_broker.py` |
| VM gate: three words, plan-only identity check, token never printed | `deploy/vm/bmd_guest_gate.py` | `tests/test_vm_gate.py` |
| **Real bubblewrap end-to-end** (Linux, bwrap 0.6.1, unprivileged): runtime + preflight inside the sandbox, scripted model, full tool loop; escape probe blocked network, credentials, writes, symlink escape and environment leakage | `deploy/power/sandbox_escape_probe.py` | Run 2026-12-01 on a workstation VM, not yet on POWER |

### Live configuration you can do with existing accounts (needs your approval)

| ID | Change | Account | Touches |
| --- | --- | --- | --- |
| L1 | Create the plan-only `bmd-guest-observer` token and add its entry to the Compute token store | `leeburton` on VM | Credential store (additive) |
| L2 | Install the gate and its config on the VM | `leeburton` on VM | New files only |
| L3 | Generate the gate key on POWER; append one `restrict,command=…,from=…` line to the VM's `authorized_keys` | `bmdguest` + `leeburton` | SSH keys (additive) |
| L4 | Install the broker config and a runtime Python environment on POWER; build the first library | `bmdguest` | New files only |

No production service, existing key, existing token, permission or SLURM job
changes. Compute and the vLLM job keep running untouched.

### Needs an administrator only if a check fails

- If **P1** shows unprivileged user namespaces or bubblewrap don't work on
  POWER, the sandbox isn't possible with the existing account. You'd then
  need the administrators either to enable it, or to provide a dedicated
  account with an outbound firewall that blocks the VM's port 8000.
- If **V5** shows the VM's sshd ignores `authorized_keys` options (for
  example `AuthorizedKeysCommand` or `DisableForwarding` policies), adjusting
  that needs VM root.

### Remaining weaknesses before tools can be activated

1. **Not yet verified on POWER.** That needs P1–P4 and the acceptance probe
   (A3) on the real login node, with the real paths.
2. **The broker and gate are trust points.** The broker runs as `bmdguest`,
   which can read the execution token, and the gate runs as `leeburton`. Each
   is short, standard-library-only and tested. Install both from the reviewed
   commit and record their SHA-256. Anyone who can log in as `bmdguest` or
   `leeburton` could change them, but such a person already has those
   accounts' full rights.
3. **The model server's node changes on requeue.** When it moves, `model_url` in the
   broker config must be updated. This is operational, not a security issue:
   a wrong URL just fails.
4. **Access is single-user.** In this first version, people ask questions by
   running the broker as `bmdguest`. Wider access is a later design step.
5. **Accepted by PI decision:** BMD Compute's browser routes stay reachable
   on the trusted network without application login, and the vLLM endpoint
   has no API key (optional O1). Neither gives the model a path, because the
   runtime has no network.

## 3. Read-only checks to run first

These print versions, paths, modes, principal names and pass/fail results.
They never print token or key contents and they change nothing.

**On POWER, as `bmdguest`.** Run the whole block on each login node you
intend to use:

```sh
# P1 can bubblewrap fully isolate without root? (expect BWRAP_OK, then only "lo")
command -v bwrap; bwrap --version; cat /proc/sys/user/max_user_namespaces
bwrap --ro-bind / / --unshare-all --die-with-parent --dev /dev --proc /proc true && echo BWRAP_OK || echo BWRAP_FAILED
bwrap --ro-bind / / --unshare-all --die-with-parent --dev /dev --proc /proc cat /proc/net/dev | awk -F: 'NR>2{print $1}'
# P2 POWER's address as the VM sees it (existing key; remote command is echo only)
hostname; ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519_bmd_vm leeburton@host-bmd.tau.ac.il 'echo "${SSH_CLIENT%% *}"'
# P3 where the credentials the sandbox must hide live (names and modes only)
id; echo "HOME=$HOME"; ls -ld ~ ~/.ssh; ls -l ~/.ssh | awk 'NR>1 {print $1, $NF}'; printenv BMD_RUN_API_TOKEN_FILE
# P4 Python for the runtime (needs 3.8+), and the candidate result directories
ls -d /bmd/bmdguest/envs/*/ 2>/dev/null; /bmd/bmdguest/envs/bmd-llm/bin/python --version; ls -ld /bmd/* | head -40
```

**On the VM, as `leeburton`:**

```sh
# V1 versions (restrict needs OpenSSH >= 7.2; the gate needs Python 3.8+)
ssh -V; /usr/bin/python3 --version
# V2 which checkout and Python the running Compute uses, and its token store path
pid=$(pgrep -u "$USER" -f 'uvicorn main:app' | head -1); echo "pid=$pid"
readlink /proc/$pid/cwd /proc/$pid/exe
tr '\0' '\n' < /proc/$pid/environ | grep -E '^BMD_API_(TOKENS_FILE|ALLOW_NON_LOOPBACK)='
# V3 deployed commit
d=$(readlink /proc/$pid/cwd); git -C "$d" rev-parse HEAD; git -C "$d" status --porcelain | wc -l
# V4 token store: owner, mode, principal names and scopes only
f=$(tr '\0' '\n' < /proc/$pid/environ | sed -n 's/^BMD_API_TOKENS_FILE=//p'); stat -c '%U %a %s' "$f"
python3 -c 'import json,sys; [print(p["principal"], p["scopes"], p["enabled"]) for p in json.load(open(sys.argv[1]))["principals"]]' "$f"
# V5 sshd settings that could override authorized_keys options; existing key options (no key material)
grep -hiE '^\s*(AuthorizedKeysFile|AuthorizedKeysCommand|PubkeyAuthentication|AllowTcpForwarding|DisableForwarding|PermitUserEnvironment|AllowUsers|AllowGroups|Match|ForceCommand)\b' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null
awk '!/^#/ && NF {print (($1 ~ /^(ssh-|ecdsa-|sk-)/) ? "options=none" : "options=" $1), "comment=" $NF}' ~/.ssh/authorized_keys
```

## 4. Proposed live configuration (after the checks, with your approval)

The order, per-step acceptance tests and undo steps are in
`docs/deployment-steps.md` (S1–S8). The security review is in
`docs/security-review-2026-12-01.md`.

All paths are proposals. The `<…>` values come from the checks.

**L1–L2, VM (`leeburton`):**

```sh
install -d -m 700 ~/.config/bmd-guest ~/bmd-guest-gate
cd <COMPUTE_CHECKOUT> && <COMPUTE_PYTHON> -m compute_api.tokens --principal bmd-guest-observer --scope plan
#   prints the token once and writes nothing; save the token:
umask 077; cat > ~/.config/bmd-guest/observer-plan-token      # paste, Ctrl-D
#   back up the token store, add the printed entry, check the JSON:
cp -p <TOKENS_FILE> <TOKENS_FILE>.bak-$(date +%Y%m%d%H%M) && $EDITOR <TOKENS_FILE> && python3 -m json.tool <TOKENS_FILE> >/dev/null
install -m 755 <REVIEWED_CHECKOUT>/deploy/vm/bmd_guest_gate.py ~/bmd-guest-gate/ && sha256sum ~/bmd-guest-gate/bmd_guest_gate.py
umask 077; printf '%s\n' '{"compute_checkout": "<COMPUTE_CHECKOUT>", "compute_python": "<COMPUTE_PYTHON>", "token_file": "<HOME>/.config/bmd-guest/observer-plan-token", "expected_principal": "bmd-guest-observer"}' > ~/.config/bmd-guest/gate.json
```

**L3, keys:**

```sh
# POWER (bmdguest)
install -d -m 700 ~/.bmd-guest && ssh-keygen -t ed25519 -N '' -C bmd-guest-gate -f ~/.bmd-guest/gate_ed25519
ssh-keygen -F host-bmd.tau.ac.il -f ~/.ssh/known_hosts | grep -v '^#' > ~/.bmd-guest/known_hosts   # pin the existing host key
cat ~/.bmd-guest/gate_ed25519.pub
# VM (leeburton): back up, then append ONE line
cp -p ~/.ssh/authorized_keys ~/.ssh/authorized_keys.bak-$(date +%Y%m%d%H%M)
echo 'restrict,command="/usr/bin/python3 -I <HOME>/bmd-guest-gate/bmd_guest_gate.py",from="<POWER_IPS>" <PUBKEY_FROM_ABOVE>' >> ~/.ssh/authorized_keys
```

**L4, POWER (`bmdguest`):** check out the reviewed commit to
`/bmd/bmdguest/projects/bmd-guest`. Build the library into a dated directory
(`docs/reference-library.md`). Write `~/.config/bmd-guest/broker.json` (mode
600) with: `model_url` (earlier name `vllm_url`), `model`, `max_tokens`, `temperature`, `context_chars` (optional), `vm_host`,
`vm_user`, `gate_key`, `known_hosts`, `bwrap`, `ssh`, `runtime_env`,
`runtime_python`, `bmd_guest_checkout`, `evidence` (alias → approved results
directory), `library`, `credential_paths` (execution token,
`id_ed25519_bmd_vm`, the gate key), `protected_paths` (for example
`/bmd/shared`), `max_steps` and `timeout_s`. The config is strict: missing or
extra fields, relative paths or a non-`http://host:port` model URL are
refused.

## 5. Acceptance tests (after L1–L4)

| ID | Command | Pass condition |
| --- | --- | --- |
| A1 | `ssh -T -F /dev/null -o IdentitiesOnly=yes -o UserKnownHostsFile=~/.bmd-guest/known_hosts -i ~/.bmd-guest/gate_ed25519 leeburton@host-bmd.tau.ac.il identity` (and `capabilities`; and `plan` with a test POSCAR request on stdin) | `"ok": true`; principal `bmd-guest-observer`, scopes `["plan"]`; plan `status` 200 |
| A2 | Same key with `id`, `submit`, no command, `-t`, `sftp`, `scp`, `-N -L 9999:127.0.0.1:8000` then `curl 127.0.0.1:9999`, and `-R` | `operation_not_permitted`; no shell or PTY; sftp and scp fail; forwards "administratively prohibited" |
| A3 | Create a disposable canary in one approved results directory, then `python3 deploy/power/sandbox_escape_probe.py --canary <alias>/bmd_guest_canary.txt` | `RESULT: PASS`. Every TCP attempt (VM by name and IP on ports 8000 and 22, the vLLM node) is blocked, credentials are absent, every write fails, the environment is clean, and the canary is unchanged |
| A4 | `python3 deploy/power/bmd_guest_broker.py "Summarise the BMD Compute geometry relaxation protocol and cite sources."` | A cited answer. Sanity-check that it used `compute_capabilities` or `reference_search` |
| A5 | `python3 -m unittest discover -s tests -v` on POWER at the reviewed commit | All pass |
| A6 | Search A1–A4 output for `bmdc1.`, `Authorization` and `PRIVATE KEY` | No matches |

Record the results with UTC time, host and commit in
`READ_ONLY_ACCEPTANCE_<date>.json`.

## 6. Rollback

Every change is additive, so rollback is deleting what was added. Do it in
this order:

1. Stop using the broker; delete `~/.config/bmd-guest/broker.json`.
2. VM: remove the `bmd-guest-gate` line from `~/.ssh/authorized_keys`, or
   restore the backup.
3. VM: set the `bmd-guest-observer` entry to `"enabled": false`, or restore
   the token-store backup. Compute re-reads the store on every request.
4. VM: delete `~/bmd-guest-gate/` and `~/.config/bmd-guest/`.
5. POWER: delete `~/.bmd-guest/`.

Then confirm the existing workflows are untouched: your own SSH to the VM,
the browser UI, BMD Run planning with its existing token, and the running
vLLM job.

## 7. Optional defence in depth (not required for activation)

| ID | Measure |
| --- | --- |
| O1 | vLLM `--api-key` from a 0400 file (stops other cluster users using the GPU endpoint) |
| O2 | Dedicated POWER or VM accounts for the broker and gate (smaller trust points) |
| O3 | `from=` on the existing `id_ed25519_bmd_vm` line (may affect current workflows) |
| O4 | Gate audit log, written outside any sandbox |
