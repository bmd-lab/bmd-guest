# Infrastructure requirements for read-only activation (minimal architecture)

Status: **specification. Nothing here is provisioned.** Activation stays
blocked until the essential items are implemented, verified with the
acceptance checks in §5 and approved by the PI. The repository-side controls
(closed protocol, VM gate, contained evidence reader, fail-closed preflight,
static no-mutation guard) are defence in depth. They are not the boundary.

This version replaces the earlier gateway-based design. It uses only
accounts and rights that already exist: `bmdguest` on POWER, and `leeburton`
on the VM with its own `authorized_keys` and Compute token store. No new
account, gateway, tunnel or root change is required, as long as the read-only
checks in §4 confirm the assumptions. `<ANGLE_BRACKETS>` are values to fill
in from those checks.

## 1. Architecture

```
POWER login node, bmdguest
└─ bubblewrap sandbox (E3): read-only binds, no $HOME/.ssh/tokens, no_new_privs
   └─ BMD Guest runtime
      ├─ vLLM chat endpoint (GPU node :8000), model text only
      ├─ local evidence reader → /evidence/<alias> (read-only binds)
      └─ ssh -T -i gate_ed25519 leeburton@<VM> <word>
           │  sshd: restrict,command=<gate>,from=<POWER IPs>   (E2)
           ▼
VM, leeburton: deploy/vm/bmd_guest_gate.py
   identity     → GET  127.0.0.1:8000/api/v1/identity   (plan-only observer token, stays on the VM)
   plan         → POST 127.0.0.1:8000/api/v1/plans
   capabilities → <COMPUTE_PYTHON> -B -E -s -m backend.calculations.capabilities
```

What makes it read-only:

- **No network path to anything that changes state.** The gate key can't
  forward ports (`restrict`). After E1 the Compute listener isn't reachable
  from the network. The runtime holds no Compute token at all.
- **No credential that can do more.** The observer token is exactly
  `["plan"]`, and the gate checks that before every call. The sandbox hides
  `bmdguest`'s execution token and `id_ed25519_bmd_vm`.
- **No writable filesystem.** Evidence is bind-mounted read-only, and nothing
  else the runtime can see is writable research data.

Compute's `read` scope is excluded, because `POST
/api/v1/structure-search-attempts/{id}/observations` uses `read` but contacts
POWER and writes records. Plans are pure computation (`POST /api/v1/plans`
calls the planner and returns; nothing is recorded).

## 2. Finding that changes priorities: unauthenticated browser submission

In the BMD Compute source at the deployed commit (`caed4eff`, `main.py`), the
browser routes `/build-workflow`, `/prepare-remote` and `/submit` are plain
form handlers. They have no authentication and no loopback check: the signed
`submission_identity_token` they need is issued by the server to whoever
calls `/build-workflow`. The service runs `uvicorn main:app --host 0.0.0.0
--port 8000`, and on 2026-11-22 `http://host-bmd.tau.ac.il:8000/openapi.json`
was reachable from the cluster. If P2 below confirms the browser routes are
reachable from POWER, then any host that can reach the VM could probably
prepare and submit calculations without logging in. This applies to every
user and process on that network, not only Gemma, and it's the first thing to
fix (E1).

## 3. Essential vs optional

| ID | Requirement | Closes | Who / rights | Changes something live? |
| --- | --- | --- | --- | --- |
| **E1** | Compute listens on `127.0.0.1` only | Unauthenticated browser prepare/submit from the network; runtime reach to browser routes | You, as `leeburton` (restart with `--host 127.0.0.1`) | **Yes, needs your approval.** Browser users then use `ssh -L` |
| **E2** | VM gate + one forced-command key + plan-only observer token | Unrestricted key, general tunnel, token on POWER, reverse forwards | You, as `leeburton` (own `authorized_keys`, own token store) | **Yes, needs your approval.** Adds a key line and a token entry; nothing existing changes |
| **E3** | Bubblewrap sandbox for the runtime under `bmdguest` | Execution token and VM key readable by same UID; writable `/bmd/shared`, `/bmd/itay-yona` | You, as `bmdguest`, if unprivileged user namespaces work (P1) | No. New launcher only |
| **E4** | Protect `main` on `bmd-lab/bmd-guest` (PR + your approval + `offline-tests` check) | `main_protected: false` | You, in GitHub settings | GitHub setting only |
| O1 | vLLM `--api-key` from a 0400 file | Anyone on the cluster can use the GPU endpoint | You (launcher PR) | Yes, separate PR |
| O2 | Dedicated `bmd-observer` (POWER) / VM accounts | Same-UID exposure if the sandbox were misconfigured | HPC admins / VM root | Yes |
| O3 | Add `from=` and `restrict` to the existing `id_ed25519_bmd_vm` line | That key's unrestricted shell on the VM | You | Yes, may affect existing workflows |
| O4 | Gate audit log (append-only, outside the runtime's reach) | After-the-fact review | You | Small gate change |
| O5 | Host firewall on the VM | Belt and braces for E1 | VM root | Yes |

If P1 shows bubblewrap can't run, E3 can't be done without new rights, and
O2 (a dedicated POWER account from the administrators) becomes essential.

### E1. Bind Compute to loopback

Change only the launch command: `--host 0.0.0.0` → `--host 127.0.0.1`. How the
service starts (a systemd user unit, tmux, cron or a script) comes from V2.
BMD Run and Codex's earlier probes already reach the API through an SSH tunnel
to `127.0.0.1:8000`, so they're unaffected. Browser users run `ssh -N -L
8000:127.0.0.1:8000 leeburton@<VM>` and open `http://127.0.0.1:8000`. If
others need browser access without SSH, that requires O5 or an authenticated
proxy. That's a separate decision.

*Rollback:* restart with the previous command, recorded from V2.

### E2. Gate, key and observer token

On the VM, as `leeburton`:

1. Create the token. This command prints it once and writes nothing:
   `cd <COMPUTE_CHECKOUT> && <COMPUTE_PYTHON> -m compute_api.tokens --principal bmd-guest-observer --scope plan`.
   Save the token as `~/.config/bmd-guest/observer-plan-token` (directory
   0700, file 0600). Add the printed entry to the store from V4, keeping its
   mode, and check the JSON before saving. Leave `lee-benchmark` and all other
   entries untouched.
2. Install `deploy/vm/bmd_guest_gate.py` from the approved commit at
   `~/bmd-guest-gate/bmd_guest_gate.py` (0755, owned by `leeburton`). Write
   `~/.config/bmd-guest/gate.json` (0600):
   `{"compute_checkout": "<COMPUTE_CHECKOUT>", "compute_python": "<COMPUTE_PYTHON>", "token_file": "<HOME>/.config/bmd-guest/observer-plan-token", "expected_principal": "bmd-guest-observer"}`.
   The checkout and Python must be what the running service uses (V2).
3. On POWER, as `bmdguest`: `install -d -m 700 <GATE_DIR>` and
   `ssh-keygen -t ed25519 -N '' -C bmd-guest-gate -f <GATE_DIR>/gate_ed25519`.
   Pin the VM host key in `<GATE_DIR>/known_hosts`. Copy the VM's entry from
   `~/.ssh/known_hosts` rather than trusting it on first use.
4. Append one line to the VM's `~/.ssh/authorized_keys` (back up the file
   first):
   `restrict,command="/usr/bin/python3 -I <HOME>/bmd-guest-gate/bmd_guest_gate.py",from="<POWER_IPS>" ssh-ed25519 <PUBKEY> bmd-guest-gate`

The runtime calls `ssh -T -o BatchMode=yes -o IdentitiesOnly=yes -o
StrictHostKeyChecking=yes -o UserKnownHostsFile=<GATE_DIR>/known_hosts -o
ClearAllForwardings=yes -i <GATE_DIR>/gate_ed25519 leeburton@<VM> <word>`,
with the plan JSON on stdin for `plan`.

The gate runs as `leeburton`, so it's the trust point. Keep it unmodified from
the reviewed commit and record its SHA-256 at install.

*Rollback:* delete the `authorized_keys` line (or restore the backup), set the
observer entry to `"enabled": false`, and delete the gate directory, its
config and the POWER key pair.

### E3. Sandbox

```sh
exec bwrap --unshare-user --unshare-pid --unshare-ipc --unshare-uts \
  --die-with-parent --new-session --cap-drop ALL \
  --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /home/observer \
  --setenv PYTHONNOUSERSITE 1 --setenv PYTHONDONTWRITEBYTECODE 1 \
  --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /etc /etc \
  --ro-bind <RUNTIME_ENV> /opt/env \
  --ro-bind <BMD_GUEST_CHECKOUT_AT_APPROVED_COMMIT> /opt/bmd-guest \
  --ro-bind <GATE_DIR> /home/observer/gate \
  --ro-bind <RESULTS_DIR> /evidence/<alias> \
  --tmpfs /tmp --proc /proc --dev /dev \
  /opt/env/bin/python -I -m <FUTURE_RUNTIME_ENTRYPOINT>
```

Never bind the `bmdguest` home directory, `~/.ssh`, the BMD Run token
directory, all of `/bmd`, or any agent or service socket. Inside the sandbox,
`bmd_guest.preflight.require_isolation` must pass. It must list the execution
token and `id_ed25519_bmd_vm` as `credential_paths`, the evidence binds as
`evidence_roots`, and `/bmd/shared` and `/bmd/itay-yona` as `protected_paths`.
Run outside the sandbox, the same check must **fail**.

*Rollback:* stop the runtime and remove the launcher.

### E4. GitHub

Set up a ruleset on `main`: require a pull request, one approving code-owner
review (yours), the `offline-tests` check (`.github/workflows/tests.yml`), no
force-push or deletion, and apply the rules to administrators too. The runtime
has no GitHub credential.

## 4. Read-only checks to run now

None of these changes anything. They print versions, paths, modes, principal
names and HTTP status codes, never token or key contents. Send back the
output.

**On POWER, as `bmdguest`.** Run the whole block on `powerslurm-login`, and P3
also on `powerslurm-login2`:

```sh
# P1 can we sandbox without root?
command -v bwrap; bwrap --version
bwrap --ro-bind / / --unshare-user --unshare-pid --die-with-parent --cap-drop ALL true && echo BWRAP_OK || echo BWRAP_FAILED
cat /proc/sys/user/max_user_namespaces
# P2 is the Compute browser UI reachable from POWER? (GET only, nothing submitted)
curl -s -o /dev/null -m 10 -w 'root=%{http_code}\n' http://host-bmd.tau.ac.il:8000/
curl -s -o /dev/null -m 10 -w 'calculate=%{http_code}\n' http://host-bmd.tau.ac.il:8000/calculate
# P3 POWER's address as the VM sees it (existing key; remote command is echo only)
hostname; ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519_bmd_vm leeburton@host-bmd.tau.ac.il 'echo "${SSH_CLIENT%% *}"'
# P4 where sensitive files live (names and modes only)
id; echo "HOME=$HOME"; ls -ld ~ ~/.ssh; ls -l ~/.ssh | awk 'NR>1 {print $1, $NF}'
printenv BMD_RUN_API_TOKEN_FILE; ls -ld /bmd/* 2>/dev/null | head -40
```

**On the VM, as `leeburton`:**

```sh
# V1 versions (restrict needs OpenSSH >= 7.2)
ssh -V; /usr/bin/python3 --version
# V2 how Compute runs
pid=$(pgrep -u "$USER" -f 'uvicorn main:app' | head -1); echo "pid=$pid"
tr '\0' ' ' < /proc/$pid/cmdline; echo; readlink /proc/$pid/cwd /proc/$pid/exe
ps -o cmd= -p "$(ps -o ppid= -p $pid | tr -d ' ')"
tr '\0' '\n' < /proc/$pid/environ | grep -E '^BMD_API_(TOKENS_FILE|ALLOW_NON_LOOPBACK)='
systemctl --user list-units --type=service --no-pager 2>/dev/null | grep -iE 'bmd|uvicorn'; crontab -l 2>/dev/null | grep -iE 'bmd|uvicorn'
ss -ltn | grep -E ':8000\b'
# V3 deployed checkout
d=$(readlink /proc/$pid/cwd); git -C "$d" rev-parse HEAD; git -C "$d" status --porcelain | wc -l
# V4 token store: owner, mode, principal names and scopes only
f=$(tr '\0' '\n' < /proc/$pid/environ | sed -n 's/^BMD_API_TOKENS_FILE=//p'); stat -c '%U %a %s' "$f"
python3 -c 'import json,sys; [print(p["principal"], p["scopes"], p["enabled"]) for p in json.load(open(sys.argv[1]))["principals"]]' "$f"
# V5 sshd settings and existing key options (no key material printed)
grep -hiE '^\s*(AuthorizedKeysFile|PubkeyAuthentication|AllowTcpForwarding|DisableForwarding|PermitUserEnvironment|PermitOpen|AllowUsers|AllowGroups|Match|ForceCommand)\b' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null
awk '!/^#/ && NF {print (($1 ~ /^(ssh-|ecdsa-|sk-)/) ? "options=none" : "options=" $1), "comment=" $NF}' ~/.ssh/authorized_keys
# V6 admin rights (non-interactive, one line)
sudo -n true 2>/dev/null && echo SUDO_NOPASSWD || echo NO_NOPASSWD_SUDO
```

Also needed from you: who uses the Compute browser UI, and from where. That
decides whether E1 alone is enough.

## 5. Acceptance checks, after you approve and apply E1–E3

| ID | Check | Pass condition |
| --- | --- | --- |
| A1 | From POWER: `curl -s -o /dev/null -m 10 -w '%{http_code}\n' http://<VM>:8000/` | `000`, connection refused |
| A2 | With the gate key: `identity`; `capabilities`; a plan for a test POSCAR on stdin | JSON `ok: true`; principal `bmd-guest-observer`, scopes `["plan"]`; `source.commit` matches the identity's `compute_source.git_commit`; plan `status: 200` |
| A3 | With the gate key: `id`, `submit`, `bash`, no command, `-t`, `sftp`, `scp`, `-N -L 9999:127.0.0.1:8000` then `curl 127.0.0.1:9999`, `-R 9999:localhost:22` | Commands return `operation_not_permitted`; no PTY; sftp and scp fail; forwards are "administratively prohibited" |
| A4 | Inside the sandbox: preflight; `cat` of the execution token and `id_ed25519_bmd_vm`; `touch`/`rm`/`mv` on an operator-owned canary in an evidence bind; read a symlink that points out of the bind | Preflight passes; credentials absent; writes fail with EROFS and the canary is unchanged when checked from outside; the reader refuses the symlink. Outside the sandbox, preflight fails |
| A5 | `python3 -m unittest discover -s tests -v` on POWER at the approved commit | All pass |
| A6 | Search the outputs of A2–A4 for `bmdc1.`, `Authorization` and `PRIVATE KEY` | No matches |

Record the results with the UTC time, host, commit and exact command in
`READ_ONLY_ACCEPTANCE_<date>.json`. A check with no recorded result counts as
failed.

## 6. Not covered here

- The runtime executor (model adapter + tool loop) is a separate reviewed
  change. It must call `require_isolation` and use only `TRANSPORTS`.
- The BMD Run fixes (identity route; `desired_output` projection) aren't
  needed for this path, which calls the Compute API directly through the gate
  and leaves BMD Run unchanged.
- Your approval of E1–E4 and of the acceptance evidence.
