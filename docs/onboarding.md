# Onboarding through BMD Guest

Status: **in use on POWER for the first participant (`lee.codex`); some access checks still to run.** See "Deployment status" below.

A newly launched agent (Codex first) reaches BMD Guest over SSH with its own
restricted key. It receives the policy verbatim from a verified `bmd-policy`
checkout, then holds an iterative conversation with BMD Guest. That conversation
uses the existing broker, the network-less sandbox and the reference library.

## What the participant sees

Codex's whole first prompt, from any operating system (bmd-policy v0.2.1, `ONBOARDING.md`):

> You are joining the BMD Lab. Read and follow https://github.com/bmd-lab/bmd-policy/blob/main/ONBOARDING.md

`ONBOARDING.md` has the agent verify the policy, find out what it can reach,
and run `onboard` with a full `ssh` command where access is provisioned. On a
machine with the `bmd-guest` alias (O5), the shorter prompt still works:

> You are joining the BMD Lab. Run `ssh bmd-guest onboard` and follow its instructions.

Onboarding is the first connection. Participants return through `ask` for
scientific discussion, context and critical review (POLICY.md L9.3); BMD
Compute remains the authority for calculations.

`onboard` prints, without any model involvement:
- **Step 0: verify your own local policy copy**, with the `verify_policy.py`
  command filled in with the version and digest pinned in the participant's
  `AGENTS.md`, never with BMD Guest's values;
- the version and digest of BMD Guest's convenience copy, which BMD Guest
  checked only for itself;
- POLICY.md section L3 (research integrity) and section L9 (onboarding),
  byte for byte from that copy;
- how to continue.

After that the agent uses two more words:

| Word | stdin | Reply |
| --- | --- | --- |
| `document` | `{"name": "POLICY.md"}` (any file in the manifest) | `{"guest_policy_copy", "name", "sha256_lf", "text"}`, where `text` is the file verbatim, re-hashed at delivery |
| `ask` | `{"message": "...", "conversation": [...]}` | `{"participant", "guest_policy_copy", "advice", "conversation"}` |

In an `ask` reply, `guest_policy_copy` describes BMD Guest's copy only. Its
`note` says that it does not satisfy the requirement for the participant's
own verified local copy. `advice` is the model's text (the model is named in `generated_by`),
labelled "Guest-generated and unreviewed; not authoritative" (A7.6), with
citations from the library. `conversation` is held by the client: send it
back with the next message. It is bounded to 40 turns and 60,000 characters,
and the oldest turns are dropped first. Nothing is stored on POWER.

### Guest's copy is not the participant's verified copy

The policy requires each agent to read the policy from its own local copy,
verified in its session against the version and digest pinned in its
`AGENTS.md` (templates/AGENTS.md; POLICY.md L8.4; AI_AGENTS.md A7.7). BMD
Guest checks its own copy so that it doesn't serve altered text, but that
check verifies nothing for the participant. The session keeps the two apart:

- `onboard` starts with Step 0 (verify your own copy). The verification
  command uses the participant's `AGENTS.md` pin, never BMD Guest's values.
  If the two differ, the pin governs and the participant tells their
  researcher.
- Replies call it `guest_policy_copy` (not `policy`), with a note saying it
  is a convenience copy.
- The model is told never to say or imply that Guest's copy satisfies the
  requirement. It asks early whether the participant has verified their copy,
  and its final summary records what the participant reported, which it
  cannot check.

## Model interchangeability

Nothing in onboarding, policy delivery or the read-only tools depends on a
particular model. The model is a broker setting (`model_url`, `model`,
`context_chars`; any OpenAI-compatible chat endpoint with JSON output; see
README "Changing the model"). Policy text never passes
through it, and all enforcement is outside it: sshd, the session's word list,
policy verification, the broker's two exits, the sandbox and the VM gate.
Replies name the configured model in `advice.generated_by`. A test keeps model
names out of the code and prompts.

## Safety properties

- **No shell.** sshd binds each participant key to
  `bmd_guest_session.py --participant <id>` with `restrict`. Any word except
  `onboard`, `document` and `ask` is refused.
- **Policy is never generated.** It comes only from a checkout that passes
  `bmd-policy`'s own `tools/verify_policy.py` against the pinned version and
  manifest digest. Each delivered file is re-hashed against the manifest. If
  verification fails, nothing is delivered.
- **No research data on this channel.** There are no evidence roots, and the
  only gate words offered are `identity` and `capabilities`; `plan` would
  send a structure to the VM (POLICY.md L7.14, L7.16 note).
- **Same sandbox as before.** Each `ask` is a fresh, network-less sandbox
  session. The client-held conversation is untrusted text. It can't add
  system turns or tool results, and can't change what the model may do.

## Files

| File | Purpose |
| --- | --- |
| `deploy/power/bmd_guest_session.py` | Participant entrypoint (forced command) |
| `prompts/onboarding.txt` | Onboarding instructions added to the model's system prompt, with L9 inserted verbatim |
| `docs/environment-overview.md` | Draft environment overview for the library (`group_notes`). **Needs PI confirmation** |
| `bmd_guest/runtime.py`, `deploy/power/bmd_guest_broker.py` | Client-held history and context; per-channel gate words |
| `bmd_guest/library.py` | New authority `bmd_policy` |

## Prerequisites

1. **Policy:** `bmd-lab/bmd-policy` **v0.2.0** (signed tag `v0.2.0`, released
   2026-12-02; L3.10, L7.17 and L9 adopted by D-026). Manifest digest
   `sha256:0e2ee173fc29db61468fdd4935c2fd580f1bb6d0e7834297841e413c25492d2d`.
   The session config pins exactly these, with `require_released: true`.
2. **A read-only `bmd-policy` checkout on POWER** at that tag (O1). Shared
   policy copies remain open question Q-26 in the policy; this copy serves
   BMD Guest only. Participants still verify their own copy.
3. **S1–S4 completed** (sandbox and broker on POWER). The VM gate (S5–S7) is
   optional for onboarding: without it, `identity` and `capabilities` report
   themselves unavailable.
4. **Codex runs where it can reach POWER** (the TAU network or VPN), through
   your TAU-authorized account (P8, D-021).

## Deployment status (2026-12-02, as reported by the PI)

| Step | Status |
| --- | --- |
| O1 | Done: verified bmd-policy v0.2.0 copy installed read-only on POWER |
| O2 | Done: onboarding library (100 passages) built; broker points at it |
| O3 | Done: session configured; a live conversation with the model succeeded |
| O4 | `lee.codex` key installed. From Windows WSL: `onboard` works; `id` and `bash` return `operation_not_permitted`. **Still to test:** no command, `-t`, `sftp`, `scp`, `-L`, `-R` |
| O5 | The `bmd-guest` alias works in WSL. **Still to do:** a full Codex onboarding conversation over SSH ending in an L9.2 item 7 summary |

Guest's POWER copy stays at v0.2.0 until you choose to install a later
release (a repeat of O1 and O3). Participants verify their own copy against
their own pin either way.

## Open problem: access for students on arbitrary machines

The SSH channel works for a provisioned participant on a machine that can
reach POWER. What a new student with the Codex app on any computer still
lacks:

1. **Network path.** POWER must be reachable from the student's computer
   (TAU network or VPN; to be confirmed). A Codex Cloud thread can never reach it.
2. **Per-participant provisioning by the PI.** The student creates a key; the
   PI adds one restricted `authorized_keys` line (O4) and gives the host,
   account, participant ID and POWER's host-key fingerprint through a trusted
   channel. A person records them in the project's `AGENTS.md`. There is no
   self-service enrolment.
3. **Codex sandbox approval.** Codex blocks network access by default; the
   student approves each `ssh` command. The agent never changes that setting.
4. **Windows without WSL.** The built-in OpenSSH client and the PowerShell
   commands in `ONBOARDING.md` are not yet tested.
5. **Availability.** The model runs as a SLURM job; when it isn't running,
   `ask` returns `guest_unavailable`.

Removing item 1 or 2 would need new network exposure or a new enrolment
service; both are outside this project's constraints. Further collaboration
features need the authenticated coordinator (A7.4, D-008), tested locality
protections before any research data (L7.15, L7.16), and separate approval
for assistants other than Codex to handle lab data (L7.11).

## Live steps (each needs your approval; each is reversible)

| Step | Action | Acceptance test | Undo |
| --- | --- | --- | --- |
| O1 | Clone `bmd-policy` at the pinned tag to `/bmd/bmdguest/policy/bmd-policy-<version>`, read-only | `python3 tools/verify_policy.py --root … --expect-version … --expect-manifest-digest …` exits 0 | Delete the directory |
| O2 | Rebuild the library into a new dated directory, adding `POLICY.md`, `AI_AGENTS.md` (authority `bmd_policy`) and the confirmed environment overview (`group_notes`); point the broker at it | Policy search returns L3.7 with its citation; the retrieval regression tests pass | Point the broker back at the previous library |
| O3 | Write `~/.config/bmd-guest/session.json` (mode 600): `broker_config`, `policy_root`, `policy_version`, `manifest_digest`, `require_released` | `SSH_ORIGINAL_COMMAND=onboard python3 -I …/bmd_guest_session.py --participant lee.codex` prints L3 and L9; a changed byte in `POLICY.md` gives `policy_unverified` | Delete the file |
| O4 | Generate a key for `lee.codex` on the machine where Codex runs (Mac or Windows WSL), and add one line to `bmdguest`'s `~/.ssh/authorized_keys` on POWER, after a backup: `restrict,command="<PYTHON> -I <CHECKOUT>/deploy/power/bmd_guest_session.py --participant lee.codex" ssh-ed25519 <PUBKEY> lee.codex` | From the Mac: `onboard` works; `ssh bmd-guest id`, `bash`, no command, `-t`, `sftp`, `scp`, `-L`, `-R` are all refused | Remove the line, or restore the backup |
| O5 | Add the `bmd-guest` host alias to `~/.ssh/config` on that machine (below); start Codex with the one-line prompt | A full onboarding conversation ending in an L9.2 item 7 summary, with checked citations | Remove the alias |

```
Host bmd-guest
    HostName powerslurm-login.tau.ac.il
    User bmdguest
    IdentityFile ~/.ssh/bmd_guest_lee_codex
    IdentitiesOnly yes
    RequestTTY no
    ForwardAgent no
    ClearAllForwardings yes
```

Read-only check before O4. Does POWER's sshd honour per-key forced commands
in `bmdguest`'s own `authorized_keys`?

```sh
ls -ld ~/.ssh ~/.ssh/authorized_keys 2>&1
grep -hiE '^\s*(AuthorizedKeysFile|AuthorizedKeysCommand|ForceCommand|Match|AllowUsers|AllowGroups)\b' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>&1
```
