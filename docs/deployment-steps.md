# Live deployment: small, reversible steps

Each step is approved separately, has its own acceptance test, and can be
undone on its own. Nothing touches BMD Compute's listener, the running
model-serving job or its project directory (`/bmd/bmdguest/projects/bmd-guest`),
or any existing key or token. The new runtime lives in a separate directory.

`<…>` values come from the read-only checks (S1).

## S1. Read-only checks (no change)

On POWER, as `bmdguest`, on each login node you'll use:

```sh
cat /etc/os-release | head -2; uname -r
command -v bwrap && bwrap --version && stat -c '%A %U %n' "$(command -v bwrap)"   # setuid bit shows as 's'
bwrap --help 2>&1 | grep -q -- '--ro-bind-data' && echo RO_BIND_DATA_OK || echo RO_BIND_DATA_MISSING   # needs bubblewrap >= 0.3
cat /proc/sys/user/max_user_namespaces 2>/dev/null; cat /proc/sys/kernel/unprivileged_userns_clone 2>/dev/null
# 1 full isolation without root (expect OK)
bwrap --ro-bind / / --unshare-all --die-with-parent --new-session --dev /dev --proc /proc true && echo SANDBOX_OK || echo SANDBOX_FAILED
# 2 only loopback inside (expect: lo)
bwrap --ro-bind / / --unshare-all --die-with-parent --dev /dev --proc /proc cat /proc/net/dev | awk -F: 'NR>2{print $1}'
# 3 the VM's Compute port by IP: reachable outside (TCP handshake only, no HTTP), unreachable inside
ip=$(getent hosts host-bmd.tau.ac.il | awk '{print $1; exit}'); echo "vm_ip=$ip"
timeout 5 bash -c "exec 3<>/dev/tcp/$ip/8000" && echo OUTSIDE_REACHABLE
bwrap --ro-bind / / --unshare-all --die-with-parent --dev /dev --proc /proc timeout 5 bash -c "exec 3<>/dev/tcp/$ip/8000" && echo INSIDE_REACHABLE_FAIL || echo INSIDE_BLOCKED
# 4 read-only binds really are read-only (nothing is created; expect "Read-only file system")
bwrap --ro-bind / / --unshare-all --die-with-parent --dev /dev --proc /proc touch /usr/bmd_guest_probe
# 5 the runtime's Python works inside (3.8+)
bwrap --ro-bind / / --unshare-all --die-with-parent --dev /dev --proc /proc <PYTHON> -c 'import sys; print(sys.version)'
# 6 POWER address as the VM sees it (existing key; remote command is echo only)
hostname; ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519_bmd_vm leeburton@host-bmd.tau.ac.il 'echo "${SSH_CLIENT%% *}"'
```

On the VM, as `leeburton`, run checks V1–V5 from
`docs/infrastructure-requirements.md` §3. Also run `bash --version | head -1`
and `bash -lc true </dev/null | wc -c`, which must print `0`: no output from
login files.

*Accept when:* `SANDBOX_OK`; `RO_BIND_DATA_OK`; only `lo`; `INSIDE_BLOCKED`; touch fails with
"Read-only file system"; Python works; OpenSSH is 7.2 or later on the VM;
sshd has no override of key options.

## S2. Reviewed checkout and tests on POWER

```sh
git clone --branch claude/isolated-runtime https://github.com/bmd-lab/bmd-guest /bmd/bmdguest/projects/bmd-guest-runtime
cd /bmd/bmdguest/projects/bmd-guest-runtime && git rev-parse HEAD && <PYTHON> -m unittest discover -s tests
```

*Accept when:* the commit equals the reviewed one and all tests pass.
*Undo:* delete `/bmd/bmdguest/projects/bmd-guest-runtime`.

## S3. Sandbox escape probe with the real paths (no keys yet)

Create a scratch evidence directory with a canary file, and a broker config
whose `gate_key` and `known_hosts` point at paths that don't exist yet.
`credential_paths` lists the execution token and `id_ed25519_bmd_vm`. Then:

```sh
mkdir -p ~/bmd-guest-scratch/results && echo canary > ~/bmd-guest-scratch/results/canary.txt
<PYTHON> deploy/power/sandbox_escape_probe.py --config ~/.config/bmd-guest/broker.json --canary results/canary.txt
```

*Accept when:* `RESULT: PASS`, including TCP to the VM by IP on ports 8000
and 22.
*Undo:* delete the config and the scratch directory.

## S4. First conversation: library and evidence only, no VM access

Build the library (`docs/reference-library.md`) into
`/bmd/bmdguest/library/<date>`. Point `evidence` at one approved results
directory. Leave the gate key absent: gate calls will fail and be reported to
the model.

```sh
<PYTHON> deploy/power/bmd_guest_broker.py "Summarise BMD Compute's geometry relaxation protocol, citing sources."
```

*Accept when:* the answer cites library passages, and any `compute_*`
attempt shows as unavailable rather than invented.
*Undo:* none needed.

## S5. VM: plan-only observer token

Follow `infrastructure-requirements.md` §4 L1, backing up the token store
first.

*Accept when:* V4 lists `bmd-guest-observer ['plan'] True`, and
`lee-benchmark` and the other entries are unchanged (compare with the S1
output).
*Undo:* set that entry's `enabled` to `false`, or restore the backup.

## S6. VM: install the gate and test it locally (no key yet)

Follow L2. Then, on the VM:

```sh
cd ~ && SSH_ORIGINAL_COMMAND=identity /usr/bin/python3 -I ~/bmd-guest-gate/bmd_guest_gate.py
SSH_ORIGINAL_COMMAND=submit /usr/bin/python3 -I ~/bmd-guest-gate/bmd_guest_gate.py
SSH_ORIGINAL_COMMAND=capabilities /usr/bin/python3 -I ~/bmd-guest-gate/bmd_guest_gate.py | head -c 300; echo
sha256sum ~/bmd-guest-gate/bmd_guest_gate.py
```

*Accept when:* `identity` returns `ok: true` with principal
`bmd-guest-observer` and scopes `["plan"]`; `submit` returns
`operation_not_permitted`; `capabilities` returns the contract JSON; the
SHA-256 matches the reviewed file.
*Undo:* delete `~/bmd-guest-gate` and `~/.config/bmd-guest/gate.json`.

## S7. Restricted key

Follow L3: generate the key on POWER, pin the host key, and append one
`restrict,command=…,from=…` line on the VM, after taking a backup.

*Accept when:* acceptance tests A1 and A2 (`infrastructure-requirements.md`
§5) pass. `identity`, `capabilities` and `plan` work. `id`, `submit`, no
command, `-t`, `sftp`, `scp`, `-L` and `-R` are all refused.
*Undo:* remove the line (or restore the backup) and delete `~/.bmd-guest`
on POWER.

## S8. Full read-only BMD Guest

Set `gate_key` and `known_hosts` in the broker config. Re-run the escape
probe (S3). Then hold a real scientific conversation that uses
`compute_capabilities`, `compute_plan` and the library.

*Accept when:* the probe passes; the answers' cutoff and convergence values
match the plan BMD Compute returned (not the model's own arithmetic); citations
check out; A6 finds no secrets in the output.
*Undo:* remove `gate_key` from the config (S4 state), or undo S7.

Merging into `main` is the PI's alone; this plan adds no GitHub reviewers or
branch rules.
