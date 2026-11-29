# BMD Guest development boundary

BMD Guest/Gemma is an observer and adviser. It has no authority to change any
BMD repository, file, configuration, credential, service, workflow, result or
running calculation. Recommendations may be written in conversation; the model
cannot apply them, open write-capable tools, delegate implementation or deploy.

Human-directed development takes place on GitHub review branches. PI review and
explicit approval are required before merging a change for deployment or
deploying it. Do not change the working inference service, accounts, permissions
or credentials as a side effect of client development.

The runtime must enforce this boundary independently of model instructions:

- Use a closed, reviewed tool catalogue. Unknown operations and extra authority
  arguments fail closed. Initially allow only identity, capability retrieval and
  non-submitting planning.
- Do not expose prepare, submit, cancel, generic writes, shell, arbitrary SSH,
  Git, GitHub writes, deployment or implementation-agent invocation.
- Never use or fall back to execution credentials or unrestricted VM SSH keys.
  Planning credentials must be isolated from broader credentials at the OS
  boundary, not merely selected by a Python argument.
- A capability SSH key must be restricted by the SSH server to the approved
  read-only operation, without shell, forwarding, PTY, agent or command choice.
- Verify real filesystem and network restrictions. A fixed client allowlist,
  a configuration flag or a successful unit test is not isolation evidence.
- Future BMD Check, BMD Store and reference-library tools inherit the same rule.

Keep scientific decisions in BMD Compute. Do not duplicate its admission,
cutoff, convergence, recovery or exception logic in this client. Keep tools,
knowledge, state, permissions and tests independent of the central model.

The `bmd_guest.readonly_protocol` module is an inert protocol-validation
foundation, not a live connector. It intentionally has no transports,
credentials, model client or deployment entrypoint. Do not activate an
integration until the deployment acceptance requirements in `SECURITY.md`
have been independently verified and approved by the PI.
