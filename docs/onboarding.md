# Onboarding through BMD Guest

Status: **implemented on a review branch; not deployed.**

A newly launched agent (Codex first) reaches BMD Guest over SSH with its own
restricted key. It receives the policy verbatim from a verified `bmd-policy`
checkout, then holds an iterative conversation with Gemma. That conversation
uses the existing broker, the network-less sandbox and the reference library.

## What the participant sees

Codex's whole first prompt:

> You are joining the BMD Lab. Run `ssh bmd-guest onboard` and follow its instructions.

`onboard` prints, without any model involvement:
- the policy version, the manifest digest and how they were verified;
- POLICY.md section L3 (research integrity) and section L9 (onboarding),
  byte for byte;
- how to continue.

After that the agent uses two more words:

| Word | stdin | Reply |
| --- | --- | --- |
| `document` | `{"name": "POLICY.md"}` (any file in the manifest) | `{"policy", "name", "sha256_lf", "text"}`, where `text` is the file verbatim, re-hashed at delivery |
| `ask` | `{"message": "...", "conversation": [...]}` | `{"participant", "policy", "advice", "conversation"}` |

In an `ask` reply, `policy` is verified metadata. `advice` is Gemma's text,
labelled "Guest-generated and unreviewed; not authoritative" (A7.6), with
citations from the library. `conversation` is held by the client: send it
back with the next message. It is bounded to 40 turns and 60,000 characters,
and the oldest turns are dropped first. Nothing is stored on POWER.

The participant's own verified local copy of `bmd-policy` stays
authoritative (POLICY.md L8.4, A7.7). Codex already verifies it at session
start through the `AGENTS.md` template.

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
| `prompts/onboarding.txt` | Onboarding instructions added to Gemma's system prompt, with L9 inserted verbatim |
| `docs/environment-overview.md` | Draft environment overview for the library (`group_notes`). **Needs PI confirmation** |
| `bmd_guest/runtime.py`, `deploy/power/bmd_guest_broker.py` | Client-held history and context; per-channel gate words |
| `bmd_guest/library.py` | New authority `bmd_policy` |

## Prerequisites

1. **Policy version with L9.** The proposal in `ai2ai/proposals/bmd-policy/`
   must be approved and released (for example as 0.2.0). Until then,
   `onboard` reports that the pinned version has no onboarding section. It
   still delivers L3, and the conversation still works.
2. **A read-only `bmd-policy` checkout on POWER** at the pinned tag. That is
   a shared policy copy, which the policy leaves open as **Q-26**; please
   decide it.
3. **S1–S4 completed** (sandbox and broker on POWER). The VM gate (S5–S7) is
   optional for onboarding: without it, `identity` and `capabilities` report
   themselves unavailable.
4. **Codex runs where it can reach POWER** (the TAU network or VPN), through
   your TAU-authorized account (P8, D-021).

## Live steps (each needs your approval; each is reversible)

| Step | Action | Acceptance test | Undo |
| --- | --- | --- | --- |
| O1 | Clone `bmd-policy` at the pinned tag to `/bmd/bmdguest/policy/bmd-policy-<version>`, read-only | `python3 tools/verify_policy.py --root … --expect-version … --expect-manifest-digest …` exits 0 | Delete the directory |
| O2 | Rebuild the library into a new dated directory, adding `POLICY.md`, `AI_AGENTS.md` (authority `bmd_policy`) and the confirmed environment overview (`group_notes`); point the broker at it | Policy search returns L3.7 with its citation; the retrieval regression tests pass | Point the broker back at the previous library |
| O3 | Write `~/.config/bmd-guest/session.json` (mode 600): `broker_config`, `policy_root`, `policy_version`, `manifest_digest`, `require_released` | `SSH_ORIGINAL_COMMAND=onboard python3 -I …/bmd_guest_session.py --participant lee.codex` prints L3 and L9; a changed byte in `POLICY.md` gives `policy_unverified` | Delete the file |
| O4 | Generate a key for `lee.codex` on your Mac, and add one line to `bmdguest`'s `~/.ssh/authorized_keys` on POWER, after a backup: `restrict,command="<PYTHON> -I <CHECKOUT>/deploy/power/bmd_guest_session.py --participant lee.codex" ssh-ed25519 <PUBKEY> lee.codex` | From the Mac: `onboard` works; `ssh bmd-guest id`, `bash`, no command, `-t`, `sftp`, `scp`, `-L`, `-R` are all refused | Remove the line, or restore the backup |
| O5 | Add the `bmd-guest` host alias to `~/.ssh/config` on the Mac (below); start Codex with the one-line prompt | A full onboarding conversation ending in an L9.2 item 7 summary, with checked citations | Remove the alias |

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
