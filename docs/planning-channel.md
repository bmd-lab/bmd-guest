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

## Plan summaries, section reads and goal guidance (milestone 1)

A full plan can exceed the runtime's 20,000-character tool-result budget (the
recorded NiO `relaxed_energy` reply is 20,063 characters), and truncation
drops whatever comes last. `compute_plan` therefore returns a bounded summary
built by `bmd_guest/plan_summary.py`:

- copied verbatim from Compute: the plan digest and digest version, request
  and desired output, stages (index, type, theory, modifiers), applied
  automatic treatments (consideration id, stage indices; the rule id is copied
  from the method consideration with the same id), omitted treatments with
  their codes and messages, method considerations (id, status,
  selection_state, triggers, rule id, policy version), resources, resource
  selection (sources, basis, explanation, recommendation) and policies;
- `codes`: every value under a code or diagnostic key anywhere in the plan,
  with its JSON path;
- `sections`: every top-level section with its size and whether it is in the
  summary verbatim, projected or omitted (for example `scientific_inputs`);
- `absent`: expected fields that the responding Compute did not send. Nothing
  is filled in. A null that Compute sends is copied as null.

Values are selected, never rewritten, ranked, defaulted or interpreted; the
tests compare every summary leaf with the plan at the same path. If the
summary would exceed the budget, descriptive detail, then structure and
software, are dropped (each stays readable as a section); a last-resort form
keeps the digest, codes and section list. Compute rejections (HTTP 422 with
`code`, `diagnostic_code`, `fields`) are passed through whole.

`compute_plan {..., "section": "<name>"}` returns one top-level section
verbatim with the digest. The runtime keeps each distinct plan request's gate
reply for the rest of that session (at most eight), so a section read never
asks Compute again and cannot mix two plans. `section` is removed before the
gate: the broker's `PLAN_FIELDS`, the gate words and the VM gate are unchanged.

`compute_capabilities` without `section` likewise no longer returns a
silently truncated contract when the payload exceeds the budget (the recorded
f428ed0 payload is 58,888 characters). It returns an index instead: every
section name with its size, the small sections (`schema_version`, `scope`,
`source`, `release_identity`, `validation`, `contract`) copied verbatim while
they fit, and a note to request sections by name. A payload that fits is
returned whole, as before. This is client-side selection in the runtime.

`prompts/planning.txt` now asks the model to map a goal to Compute's
`desired_outputs`, compare at most three plans when several fit, read
`new_calculation_admission` before suggesting a method, report closed
combinations with Compute's `diagnostic_code` and suggest only admitted
alternatives, repeat experimental/not_validated/not_asserted status as given,
cite only tool results, and never imply that anything ran or was permitted.

Offline evidence: `tests/test_plan_summary.py` (every recorded f428ed0 plan) and
`tests/test_planning_scenarios.py` (scripted model on the real planning channel
with recorded Compute responses). `tools/planning_grounding.py` checks an
answer against the tool results the model received; use it on live replies.
Fixtures and provenance: `tests/fixtures/compute_api_v1_f428ed0/README.md`.

## Scientific scope: does the plan answer the question?

On 12 Dec 2026, live acceptance of milestone 1 (deployed model, Compute 86bb508)
produced grounded plans with correct digests, rule ids and resources. Review
still found three reasoning failures that the grounding check could not see:

- the relaxed energy of a one-formula-unit cell with a ferromagnetic start was
  presented as a ground-state energy;
- a goal that no Desired Output provides was given a substitute plan and a
  post-processing route;
- physics omitted as unsupported was softened into "a qualitative estimate".

`prompts/planning.txt` now asks the model, once it has a plan, to say what the
plan computes and to answer "Does this plan answer your question?" with yes,
only under stated conditions, or no. It gives general checks for an
unsupported quantity (no substitute plan, no derivation claim), the structure
as Compute reports it, ordered and magnetic states (commensurate orderings,
initial moments from `scientific_inputs`, no ground-state claim without a
comparison), and omitted or unsupported physics (a different model, not an
approximation). Physical reasoning must be labelled as the model's inference
and is never presented as a Compute rule. The guidance names no material,
element or quantity, and a test enforces this. Compute remains the only
methodology authority. There is no new tool, runtime code or gate word.

`tools/planning_grounding.py` now also reports these patterns as `scope`
findings (`ground_state_claim`, `softened_omission`, `derivation_claim`,
`substitute_plan`), and exits non-zero on them. `tests/test_scientific_scope.py`
pins them to the real replies in `tests/fixtures/live_planning_20261212/`: the
three failures are flagged, and the correct HSE06+SOC reply is not. Scripted
answers that follow the guidance pass both checks on the recorded Compute
plans. Re-run the four acceptance goals on a live model after deployment.
Scope findings must then be empty or justified by a reviewer.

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
  reporting that same digest correctly;
- for the milestone 1 goals (band gap of Bi2Se3, NiO ground-state energy,
  HSE06+SOC band structure, a goal with no Desired Output), the output of
  `tools/planning_grounding.py` on each reply, which must report no findings,
  and a reviewer's reading of whether closed combinations, alternatives and
  status words match Compute's.

Retrieve capability sections named in the index the runtime returns. Preserve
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
