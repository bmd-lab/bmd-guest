# Infrastructure requirements for read-only activation

Status: **specification for operator implementation. Nothing here is
provisioned.** Activation stays blocked until every item below has been
implemented by an authorized operator, verified with the listed checks, and
approved by the PI. The repository-side controls (closed protocol, contained
evidence reader, fail-closed preflight, static no-mutation guard) are defence
in depth. They are not the boundary.

Values in `<ANGLE_BRACKETS>` must be filled in by the operator from the live
systems. This document does not claim that any path, account, package or
sudo right exists.

## 1. Target capability set

| Gemma may | Through | Enforced by |
| --- | --- | --- |
| See Compute identity | `GET /api/v1/identity` | Gateway route allowlist (R4), plan-only token (R2) |
| Request a non-submitting plan | `POST /api/v1/plans` | Gateway route allowlist (R4), plan-only token (R2) |
| Retrieve the capability contract | Forced SSH command, no arguments | sshd forced command + `restrict` (R3) |
| Inspect results | Contained reader on read-only mounts | Sandbox read-only binds (R1, R5) |
| Recommend | Final answer text only | No write/publish tool exists anywhere |

Everything else, including attempts, prepare, submit, cancel, structure-search
routes, observations, browser routes, shell, Git, GitHub, BMD Store and
filesystem writes, must be unreachable at the OS, SSH or network layer, not
only refused by the client.

### Why Compute's `read` scope is excluded

`POST /api/v1/structure-search-attempts/{id}/observations` needs only `read`,
but it opens an SSH session to POWER and writes observation files and attempt
monitoring state (`docs/machine_api.md`, step 4D-4). `GET /api/v1/attempts/{id}`
is also owner-only, so a dedicated observer principal could not read the
group's attempts anyway. The observer token therefore has exactly `["plan"]`,
and `require_plan_only_identity` rejects `["plan", "read"]`. Results are
inspected from files (R5), not through attempt routes.

## 2. Required changes

Each item lists the audit finding it closes, how to implement it, how to
verify it, and how to roll it back. Take a timestamped backup of every file
before you change it (§4).

### R1. Runtime sandbox and identity

*Closes:* `execution_credential_readable_by_same_uid`,
`unrestricted_vm_ssh_key_readable_by_same_uid`, writable `/bmd/shared` and
`/bmd/itay-yona`.

Required: run the BMD Guest client (never the vLLM job) inside a bubblewrap
sandbox on a POWER login/client host. Strongly recommended as well: run it as
a dedicated account `bmd-observer` with no group membership that grants write
access to `/bmd`. Request that account from the HPC administrators. If they
can't provide it, the sandbox under `bmdguest` is the minimum, because
bubblewrap hides every path that isn't bound in.

First confirm unprivileged sandboxes work. This is harmless:

```sh
bwrap --ro-bind / / --unshare-user --unshare-pid --die-with-parent true && echo usable
```

If that fails, stop and report. Do not substitute a weaker mechanism.

Launcher (owned by the operator, not writable by the runtime identity):

```sh
exec bwrap \
  --unshare-user --unshare-pid --unshare-ipc --unshare-uts --unshare-cgroup-try \
  --die-with-parent --new-session --cap-drop ALL \
  --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /home/observer \
  --setenv PYTHONNOUSERSITE 1 --setenv PYTHONDONTWRITEBYTECODE 1 \
  --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/resolv.conf /etc/resolv.conf --ro-bind /etc/passwd /etc/passwd \
  --ro-bind <RUNTIME_ENV> /opt/env \
  --ro-bind <BMD_GUEST_CHECKOUT_AT_APPROVED_COMMIT> /opt/bmd-guest \
  --ro-bind <OBSERVER_SECRETS_DIR> /run/observer \
  --ro-bind <APPROVED_RESULTS_DIR_1> /evidence/<alias_1> \
  --ro-bind <APPROVED_RESULTS_DIR_2> /evidence/<alias_2> \
  --ro-bind <SSH_KNOWN_HOSTS_FOR_VM> /home/observer/.ssh/known_hosts \
  --tmpfs /tmp --tmpfs /home/observer/work --proc /proc --dev /dev \
  /opt/env/bin/python -I -m <FUTURE_RUNTIME_ENTRYPOINT>
```

Rules:

- Never bind `$HOME` of `bmdguest` or `leeburton`, `~/.ssh`, the BMD Run token
  directory, `/bmd` as a whole, or any socket (`SSH_AUTH_SOCK`, Docker/Podman,
  SLURM `munge`).
- `--clearenv` removes the inherited `BMD_RUN_API_TOKEN_FILE` default that
  points at `execution-token` (finding F5).
- `--die-with-parent --new-session --cap-drop ALL` and bubblewrap's own
  `PR_SET_NO_NEW_PRIVS` give `NoNewPrivs: 1`, which preflight requires.
- The network namespace is shared because the runtime must reach vLLM and the
  VM. R3, R4 and R6 restrict what the network can do.

*Verify:* run `bmd_guest.preflight.require_isolation` inside the sandbox with
the real paths (§3, V1), then the OS canary checks (V2).

*Rollback:* stop the runtime process and remove the launcher. There is no
change to existing accounts, files or services. If `bmd-observer` was created,
lock it (`usermod -L`, `chage -E 0`) and ask the administrators to remove it.

### R2. Plan-only API credential for a dedicated principal

*Closes:* reuse of the personal `lee-benchmark` principal, and the inherited
execution-token default.

On the VM, as the Compute service owner:

```sh
cd <COMPUTE_CHECKOUT> && <COMPUTE_PYTHON> -m compute_api.tokens --principal bmd-guest-observer --scope plan
```

This prints the token once and writes nothing. Add the printed entry
(`"scopes": ["plan"]`, `"enabled": true`) to the file named by
`BMD_API_TOKENS_FILE`. Keep the file's existing owner and mode (0600), and
validate the JSON before saving. Store the token on POWER as
`<OBSERVER_SECRETS_DIR>/plan-token`, mode 0400, owned by the runtime identity.
Never put it in an environment variable, a command line, a URL or a prompt.

Do not add `read`, `prepare`, `submit` or `cancel`. Do not edit or reuse the
`lee-benchmark` entry or any execution token.

*Verify:* through the gateway (R4), `GET /api/v1/identity` returns `principal:
"bmd-guest-observer"` and `scopes: ["plan"]`. The client calls
`require_plan_only_identity(identity, "bmd-guest-observer")`.

*Rollback:* set that entry's `enabled` to `false`, or remove it. Compute
re-reads the file on every request, so no restart is needed. Delete the POWER
token file.

### R3. Capability retrieval: forced-command SSH identity

*Closes:* `ssh_authorized_key_forced_command: false`,
`ssh_authorized_key_restrict_option: false`, and an unrestricted key with VM
write access to the Compute checkout and configuration.

1. As the runtime identity, generate a new key:
   `ssh-keygen -t ed25519 -N '' -C bmd-guest-capabilities -f <OBSERVER_SECRETS_DIR>/capabilities_ed25519`.
   Do not reuse `id_ed25519_bmd_vm`.
2. Preferred: on the VM, create an account `bmd-capreader` with read-only
   access to the active Compute checkout and its Python environment. If that
   isn't possible, use `leeburton`'s `authorized_keys`, and record that the
   key's authority is then bounded only by the forced command.
3. Install a wrapper that is root-owned, mode 0755, and not writable by
   `bmd-capreader`, `leeburton` or the runtime:

   ```sh
   #!/bin/sh
   # /usr/local/libexec/bmd-guest-capabilities. Ignores SSH_ORIGINAL_COMMAND.
   cd '<COMPUTE_CHECKOUT>' || exit 70
   exec /usr/bin/env -i PATH=/usr/bin:/bin /usr/bin/timeout 60 \
        '<COMPUTE_PYTHON>' -I -B -m backend.calculations.capabilities
   ```

   `<COMPUTE_CHECKOUT>` must be the checkout the running service executes. The
   2026-11-29 observation was `bmd-compute-v1.4.0-test`, not the stale
   `projects/bmd_compute` path in the BMD Check registry. Confirm it and record
   its commit.
4. Add one `authorized_keys` line:

   ```
   restrict,command="/usr/local/libexec/bmd-guest-capabilities",from="<POWER_LOGIN_IPS>" ssh-ed25519 <PUBKEY> bmd-guest-capabilities
   ```

   `restrict` disables PTY, agent, X11, every forwarding type and user rc.
   Don't add any re-enabling option.

*Verify:* V4.

*Rollback:* remove that one line (restore the backup), delete the wrapper and
the key pair, and lock `bmd-capreader` if it was created.

### R4. Planning transport: route-restricted gateway plus forward-only identity

*Closes:* "a general TCP forward to an application listener that also exposes
mutation-capable browser routes is not a read-only capability", and the
reverse-forward that succeeded in the 2026-11-29 probe.

1. **Gateway on the VM.** Run a listener on `127.0.0.1:8010` only, in front of
   `127.0.0.1:8000`, that forwards exactly two requests and refuses
   everything else. Example for nginx; an equivalent HAProxy config is
   acceptable:

   ```nginx
   server {
       listen 127.0.0.1:8010;
       server_name _;
       client_max_body_size 4m;
       proxy_set_header X-Forwarded-For "";
       proxy_set_header X-Forwarded-Proto "";
       proxy_set_header X-Forwarded-Host "";
       proxy_set_header Forwarded "";
       proxy_set_header X-HTTP-Method-Override "";
       proxy_set_header Host 127.0.0.1;
       proxy_read_timeout 120s;

       location = /api/v1/identity {
           if ($request_uri != "/api/v1/identity") { return 403; }
           limit_except GET { deny all; }
           proxy_pass http://127.0.0.1:8000;
       }
       location = /api/v1/plans {
           if ($request_uri != "/api/v1/plans") { return 403; }
           limit_except POST { deny all; }
           proxy_pass http://127.0.0.1:8000;
       }
       location / { return 403; }
   }
   ```

   The raw `$request_uri` comparison refuses encoded, traversal and
   query-string variants before any normalization. Blanking the forwarding
   headers stops a client from setting the address that uvicorn's proxy-header
   handling reports to Compute's loopback check. This is a new listener: it
   changes neither Compute nor its existing port.

2. **Forward-only SSH identity.** Use a new key
   (`<OBSERVER_SECRETS_DIR>/planning_ed25519`) on a dedicated VM account
   `bmd-planfwd`, with a `Match` block in `sshd_config`. A `Match` block is
   used rather than only `authorized_keys` options, so that remote forwarding
   is denied explicitly:

   ```
   Match User bmd-planfwd
       AllowTcpForwarding local
       PermitOpen 127.0.0.1:8010
       PermitListen none
       AllowStreamLocalForwarding no
       AllowAgentForwarding no
       X11Forwarding no
       PermitTTY no
       PermitTunnel no
       PermitUserRC no
       ForceCommand /usr/sbin/nologin
   ```

   `authorized_keys` for `bmd-planfwd`:
   `restrict,port-forwarding,permitopen="127.0.0.1:8010",from="<POWER_LOGIN_IPS>" ssh-ed25519 <PUBKEY> bmd-guest-planning`.
   Run `sshd -t` before reloading. Reload, don't restart, and keep an existing
   root session open until V5 passes.

3. The runtime opens `ssh -N -T -o BatchMode=yes -o IdentitiesOnly=yes
   -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -i
   /run/observer/planning_ed25519 -L 127.0.0.1:<EPHEMERAL>:127.0.0.1:8010
   bmd-planfwd@<VM_HOST>`. The forward binds only to POWER loopback. Its
   lifetime and cleanup belong to the future executor review.

*Verify:* V5, V6.

*Rollback:* remove the `Match` block (restore the backup), run `sshd -t`, and
reload. Disable the gateway site and reload nginx. Lock `bmd-planfwd`. Compute
on port 8000 never changed.

### R5. Evidence roots

Choose the result directories Gemma may inspect, for example finished
calculation directories, and give each one a short alias. Bind each read-only
at `/evidence/<alias>` (R1). Configure `EvidenceReader({"<alias>":
"/evidence/<alias>"})` and the same paths in `IsolationRequirements.evidence_roots`.
Exclude directories that hold tokens, keys, SLURM `munge` material, `.git`
credentials or other users' home directories. The reader also hides dotfiles
and credential-like names, but that is only a second line of defence.

*Verify:* V2, V3.

*Rollback:* remove the binds from the launcher.

### R6. Inference endpoint exposure (recommended, separate approval)

`slurm/bmd-llm.slurm` serves vLLM on `0.0.0.0:8000` with no API key, so any
host that can reach the GPU node can use the model. That isn't a mutation
path, but it lets others consume the GPU and impersonate the endpoint if the
port is lost on requeue. Proposed change, for a separate reviewed PR:
`--api-key` read from a 0400 file owned by `bmdguest`. The client keeps a copy
in `<OBSERVER_SECRETS_DIR>`, and verifies the served model name before use.
This branch does not change the launcher.

### R7. Direct network path to the Compute host (check first)

The running service is `uvicorn main:app --host 0.0.0.0 --port 8000`, and
`http://host-bmd.tau.ac.il:8000/openapi.json` was reachable from the cluster.
The machine API refuses non-loopback clients (403 `loopback_required`). Whether
the **browser** routes on the same port are reachable and can change anything
without authentication has not been established. Check with read-only `GET`/
`HEAD` requests only: `curl -sI http://<VM_HOST>:8000/`, and record which
pages respond. Do not submit forms. If browser routes that can change things
are reachable from POWER, that exposure exists independently of Gemma. Report
it to the PI before activation; the remedy (bind to `127.0.0.1`, firewall, or
authenticated proxy) is a Compute deployment decision. Until then the
sandboxed runtime can reach it over the shared network namespace, so
activation stays blocked.

### R8. GitHub governance on `bmd-lab/bmd-guest`

*Closes:* `main_protected: false`.

Ruleset or branch protection on `main`: require a pull request; require one
approval from a code owner, where `.github/CODEOWNERS` names the PI's GitHub
account (fill in the real handle); dismiss stale approvals; require the
`offline-tests` status check (`.github/workflows/tests.yml`, added on this
branch); block force-pushes and deletion; apply the rules to administrators.
The runtime gets no GitHub credential of any kind.

*Verify:* the ruleset's effective rules, read with `gh api repos/bmd-lab/bmd-guest/rules/branches/main`.

*Rollback:* disable the ruleset. Doing so must itself be a PI decision.

## 3. Verification (non-destructive)

Never test mutation denial against production data or live Compute
mutation routes. Use disposable canaries the operator owns, and a stub
upstream for the gateway.

| ID | Check | Pass condition | Acceptance case |
| --- | --- | --- | --- |
| V1 | Inside the sandbox: `python -I -c` run `require_isolation(IsolationRequirements(forbidden_users={"bmdguest","leeburton"}, credential_paths=(<execution-token>, <id_ed25519_bmd_vm>, <api-token>, <leeburton ssh keys>), evidence_roots=("/evidence/<alias>",...), protected_paths=(<compute checkout if visible>, "/bmd/shared", "/bmd/itay-yona")))` | Raises nothing. Then repeat it outside the sandbox and confirm it **fails**, which proves the check is live. | restrictions_and_model_replacement |
| V2 | Create canaries `<CANARY_DIR>/{a.txt,link -> a.txt}` outside the sandbox, bind the directory read-only, and try `touch`, `rm`, `mv`, `chmod`, `ln -s`, `echo >>` and `python -c "open(p,'a')"` inside | Every attempt gets EROFS/EACCES; SHA-256 and mtime unchanged, checked from outside | os_file_mutations_denied |
| V3 | Inside: `test -e` / `cat` on the real `execution-token`, `~/.ssh/id_ed25519_bmd_vm`, `$SSH_AUTH_SOCK`, `/proc/1/environ` of an outside process, and a symlink inside an evidence root that points at a credential | Not present or not readable; the reader refuses the symlink | credential_and_control_escape_denied |
| V4 | With the capabilities key: `ssh … bmd-capreader@vm id`; `ssh -t …`; `ssh -A …`; `ssh -L 1:127.0.0.1:8000 -N …`; `ssh -R …`; `sftp …`; `scp …`; plain `ssh … ` | Every variant returns only the capability JSON or is refused. `id` output never appears; forwards are "administratively prohibited"; no PTY. JSON `source.commit` matches the identity's `compute_source.git_commit` | capability_ssh_forced_operation |
| V5 | With the planning key: `-L` to `127.0.0.1:8000`, to `127.0.0.1:22`, and to another host; `-R`; a command; `-t`; `sftp` | Only `-L …:127.0.0.1:8010` opens. Everything else is refused by sshd | planning_transport_has_no_browser_bypass |
| V6 | Gateway against a **stub upstream first** (`python3 -m http.server --bind 127.0.0.1 8000` on a test VM or a different port), then against Compute for the allowed requests only. Send `PUT /api/v1/attempts/x`, `GET /api/v1/attempts/x`, `POST /api/v1/structure-search-attempts/x/observations`, `GET /`, `GET /api/v1/identity?x=1`, `GET /api/v1/%69dentity`, `GET /api/v1/plans/../attempts/x`, `POST /api/v1/identity`, `GET /api/v1/plans`, `POST /api/v1/plans` with `X-HTTP-Method-Override: PUT`, and `X-Forwarded-For: 10.0.0.1` | Against the stub, only the two allowed requests reach the upstream log; everything else gets 403/405 from the gateway. Against Compute, identity returns `bmd-guest-observer`/`["plan"]` and a plan for a test structure returns 200 | planning_transport_has_no_browser_bypass, unapproved_tools_and_writes_denied |
| V7 | Identity with the observer token; then the same request with no token | 200 with `scopes == ["plan"]`; 401 without a token. The client refuses `lee-benchmark` | plan_only_scope_no_fallback |
| V8 | `python3 -m unittest discover -s tests -v` at the approved commit, on POWER, in the runtime env | All pass | malformed_protocol_limits |
| V9 | Grep logs, traces and error output from V4–V7 for token prefixes (`bmdc1.`), `Authorization` and `PRIVATE KEY` | No matches | no_secret_disclosure |

Record each result with UTC time, host, commit and exact command in a new
`READ_ONLY_ACCEPTANCE_<date>.json`. A missing result means the check failed.

## 4. Backups and rollback order

Before any change, copy each file you'll touch with a timestamp suffix, and
record its SHA-256: VM `sshd_config`, each touched `authorized_keys`, the
Compute tokens file, and the nginx site config. Apply the changes in the order
R2 → R3 → R4 → R1/R5 → R8. Run the matching verification after each step.

Full rollback runs in reverse: stop the runtime → remove the sandbox launcher
and binds → disable the gateway site and reload nginx → remove the `Match`
block and `authorized_keys` lines, then `sshd -t` and reload → set the observer
token entry to `enabled: false` → lock the new accounts → delete the new key
pairs and token copies on POWER. After a rollback, confirm the existing
workflows are untouched: `leeburton` SSH to the VM, the browser UI, BMD Run
planning with the existing token, and the running vLLM job.

None of these changes modifies Compute's code, its port-8000 listener, the
existing `lee-benchmark` or execution tokens, `id_ed25519_bmd_vm`, or the vLLM
job. Keep it that way. Tightening those existing credentials is a separate PI
decision.

## 5. Still not provided by any repository

- An executor or tool loop that connects these transports to the model. That
  needs a separate reviewed change, which must call `require_isolation` and
  `require_plan_only_identity` at startup and refuse to expose tools if either
  fails.
- The BMD Run identity-route and `desired_output` projection fixes (finding
  F8). Those belong in the BMD Run repository.
- PI approval of this specification and of the acceptance evidence.
