# BMD Guest development boundary

BMD Guest (whatever model it uses) is an observer and adviser. It has no authority to change any
BMD repository, file, configuration, credential, service, workflow, result or
running calculation. Recommendations may be written in conversation; the model
cannot apply them, open write-capable tools, delegate implementation or deploy.

Human-directed development takes place on GitHub branches. Only the PI merges
into `main` and approves deployment. Do not add reviewers, approval rules or
other restrictions on the PI's merge authority. Do not change the working inference service, accounts, permissions
or credentials as a side effect of client development.

The runtime must enforce this boundary independently of model instructions:

- Use a closed, reviewed tool catalogue. Unknown operations and extra authority
  arguments fail closed. Initially allow only identity, capability retrieval,
  non-submitting planning and contained read-only evidence inspection.
- Do not use Compute's `read` scope or attempt/observation routes: the
  observation route contacts POWER and writes records. The API identity must
  be exactly `["plan"]` for the dedicated observer principal.
- Do not expose prepare, submit, cancel, generic writes, shell, arbitrary SSH,
  Git, GitHub writes, deployment or implementation-agent invocation.
- Never use or fall back to execution credentials or unrestricted VM SSH keys.
  Planning credentials must be isolated from broader credentials at the OS
  boundary, not merely selected by a Python argument.
- A capability SSH key must be restricted by the SSH server to the approved
  read-only operation, without shell, forwarding, PTY, agent or command choice.
- Verify real filesystem and network restrictions. A fixed client allowlist,
  a configuration flag or a successful unit test is not isolation evidence.
- The runtime has no network. Its only exits are the broker's `chat` and
  `gate` requests. Never give the sandbox a network namespace, a writable
  bind, a credential or a new broker request type without explicit review.
- Do not change BMD Compute's listener or browser authentication as part of
  this project (PI decision 2026-12-01).
- Future BMD Check, BMD Store and reference-library tools inherit the same rule.

Keep scientific decisions in BMD Compute. Do not duplicate its admission,
cutoff, convergence, recovery or exception logic in this client. Keep tools,
knowledge, state, permissions and tests independent of the central model.

The `bmd_guest.readonly_protocol` module is an inert protocol-validation
foundation, not a live connector. It intentionally has no transports,
credentials, model client or deployment entrypoint. `bmd_guest.evidence` is the
only module that opens files, and only read-only. `bmd_guest.preflight` must
gate any future executor. `tests/test_no_mutation_capability.py` must keep
passing: never weaken it to fit a change. Do not activate an integration until
the deployment acceptance requirements in `SECURITY.md` and
`docs/infrastructure-requirements.md` have been independently verified and
approved by the PI.
