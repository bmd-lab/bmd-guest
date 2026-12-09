# Restricted scientific planning participant channel

Status: implementation for PI review. Not deployed by this change.

The December 9 retest established that the existing model loop and three-word
VM gate already support the connection. Missing live items are the dedicated
observer token, gate installation, restricted SSH key/host-key pin, and a
participant channel allowed to request a plan. BMD Run is not on this path.

## Code and authority

The new `deploy/power/bmd_guest_planning_session.py` is a separate forced-command
entrypoint, using the existing session validators, policy verifier, broker and
network-less sandbox. Its only SSH operation is `ask`. It selects the planning
prompt and fixed identity/capabilities/plan set on the server. Requests cannot
select a channel, participant, config, destination, command or credentials.

The existing onboarding/relay entrypoint still supplies
`ONBOARDING_GATE_WORDS = {"identity", "capabilities"}`; it never enables planning.
Do not change its authorized-key lines, relay operations or session files.

Planning replies include `tool_trace`: raw model responses, real gate calls
and responses, failures, and tool-result messages sent back to the model.
This is returned only to the authenticated participant. It is not a server
audit log, shared memory or coordination feed. Plan bodies/digests are copied
from Compute, not created by this entrypoint. A successful SSH/session exit
does not establish a successful plan: check each response's status and body.

There is no new daemon, HTTP service, generic tool, scientific implementation,
quota or model-specific parser. Existing runtime bounds remain in force.

## Apply only after PI approval of the exact review commit and live steps

Use the established S5–S8/L1–L4 mechanisms in
[infrastructure-requirements.md](infrastructure-requirements.md).
Do not change the Compute listener, inference job, existing credentials,
permissions, onboarding configuration or relay.

1. **VM token and gate (S5–S6).** Verify the live application's PID, checkout,
   interpreter and token-store path. Back up the token store privately with
   the same protected mode. Use the existing `compute_api.tokens` CLI with
   only `--principal bmd-guest-observer --scope plan`. Capture its stdout in
   operator-process memory: it contains a secret and must never reach a
   terminal, transcript or shell trace. Extract and validate the token and
   entry; save only the token to the dedicated mode-600 observer token file,
   and append only the matching entry to the existing token store. Preserve
   every pre-existing entry unchanged. Do not use an execution token or an
   environment fallback. Install this review commit's unmodified VM gate and
   its exact four-field config, pointing to the live Compute checkout and
   interpreter. Run its identity check: the principal must match and scopes
   must be exactly `["plan"]`.

2. **POWER gate key (S7).** Generate a new dedicated gate key in the configured
   gate-key location, never reusing the broad VM operator key. Pin the VM host
   key from the existing verified known-hosts entry, independently comparing
   its fingerprint over the already authenticated operator route. Add one
   VM authorized-key entry with `restrict`, a fixed gate forced command and
   `from=` restricted to the observed POWER source addresses. No shell,
   PTY, agent, sftp/scp or forwarding. Test actual SSH denial, not just the
   client allowlist. This key may request only identity/capabilities/plan.

3. **POWER science configuration.** Install the exact reviewed GitHub commit
   into a separate versioned checkout. Reuse the existing runtime interpreter,
   bubblewrap and model endpoint. Create a separate planning broker config,
   with no evidence roots and the existing Compute reference library mounted
   read-only. Its credential-path preflight must include the execution token,
   broad VM operator key and new gate key. Pin the planning session's own
   verified policy copy to v0.3.2 and its released manifest digest:
   `sha256:49c3e8738bb1eeab0e2a92ea79ce47cc6ac832a9d9c779543b5e8f23376b7846`.
   Existing session JSON files are not edited. The new session config uses the
   existing five fields: broker_config, policy_root, policy_version,
   manifest_digest, require_released.

4. **Participant authentication.** Provision a distinct key for this
   researcher's agent and this channel, with private material outside
   repositories and readable only by its owner. Add a POWER authorized-key
   entry like the following, using actual approved absolute paths:

   ```text
   restrict,command="<PYTHON> -I <REVIEWED_CHECKOUT>/deploy/power/bmd_guest_planning_session.py --participant <FIXED_PARTICIPANT> --config <PLANNING_SESSION_JSON>" ssh-ed25519 <PUBLIC_KEY> <COMMENT>
   ```

   Keep existing participant/onboarding keys unchanged. The client uses SSH
   with BatchMode, IdentitiesOnly, StrictHostKeyChecking, ClearAllForwardings,
   no agent forwarding and no PTY. It cannot choose another participant or
   word. This does not depend on changing the relay or its TLS trust setup.

Until policy L7.15 locality/access protections have been independently
verified, this channel is restricted operationally to public or explicitly
synthetic test inputs. It does not authorize unpublished research data.

## Acceptance: real model, real API, no calculations

Use the same synthetic Si2 POSCAR from the December 9 retest. Send one
authenticated `ask` request with ordinary user text asking for current identity,
capability discovery and a `relaxed_energy` plan. Do not seed tool results,
manually dispatch a plan, supply canned responses or replace the broker.

Record:

- independently selected model actions, actual gate requests and responses;
- identity principal/scopes, Compute source and capability source;
- the model-generated silicon request, HTTP plan status, full plan body and
  server plan digest;
- the next model input showing receipt of the real plan, and its final answer
  reporting that same digest correctly.

Retrieve capability sections if the runtime reports truncation. Preserve
Compute's validation/release caveats. No plan is a scientific result.

Verify the boundaries before declaring the channel operational:

- With the dedicated observer token, verify exact plan-only identity first.
  As an operator-only negative test, PUT an **empty invalid body** to a fresh
  `/api/v1/attempts/<uuid>` and require 403 insufficient_scope. A valid
  prepare/submit payload is never used. This cannot submit a calculation,
  even if authorization unexpectedly regresses: required inputs are absent.
  The gate itself never exposes this diagnostic operation.
- Attempt plan via the unchanged onboarding channel: require
  `gate_word_not_offered`, with zero downstream planning calls.
- Verify actual SSH forced-command denials and forwarding refusal for both
  new keys. Run the existing exact-sandbox Linux checks and escape probe:
  credentials hidden, read-only mounts, clean environment, no network.
- Retain raw transcript privately, scan for actual token/private-key leakage,
  and record source hashes. Never print or log a token for that check.
- A failed tool, missing digest, promise to call a tool, or plausible settings
  in model prose does not pass acceptance.

## Rollback

Remove only the new participant and gate authorized-key lines; disable only
the new observer principal. Remove the new planning configs, new gate key
and versioned planning checkout after preserving acceptance evidence.
Leave existing tokens, keys, inference, Compute, onboarding and relay intact.
A backup of a shared file is for recovery, not permission to overwrite
unrelated changes made after the backup.

## Verification before deployment

`python3 -B -m unittest discover -s tests -v`: 168 tests, 163 passed,
5 Linux/bubblewrap checks skipped on macOS. These include the real runtime's
parsing/dispatch, with explicitly mock external model/API responses,
onboarding denial, mutation/prompt-injection rejection and preserved tool
errors/provenance. They do not establish live SSH/OS permissions or a real
Compute plan. Run the skipped checks on POWER as part of approved deployment.

AI disclosure: OpenAI Codex implemented and tested this change for Lee Burton.
PI review and live deployment approval remain pending.
