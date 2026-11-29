# Strict read-only boundary

BMD Guest/Gemma may retrieve capabilities, inspect evidence, request
non-submitting scientific plans, diagnose and recommend. It has no authority to
change the BMD ecosystem. Changes are human-directed work on GitHub and require
explicit PI review and approval before deployment. The model cannot publish an
issue or PR, trigger another coding agent, apply a recommendation or initiate a
deployment.

This applies equally to a replacement model and all future BMD Check, BMD Store
and reference-library integrations. Model instructions are explanatory, not the
enforcement boundary.

## Status of this review branch

This branch is **not a runnable integration**. It introduces an inert action
protocol and offline adversarial tests. There is no model client, network
transport, SSH executor, credential loader, filesystem reader, service unit or
deployment entrypoint. Existing inference launch files and the saved prompt are
unchanged.

The tests establish properties of protocol validation only. They do not prove
that a real deployment is isolated. Deployment remains blocked until the
following OS, SSH, API and governance acceptance checks have been verified by
the operator and approved by the PI. A configuration boolean, self-reported
manifest or successful unit test must not bypass those checks.

## Required independent enforcement

1. **Operating system:** use a dedicated least-privileged identity or a verified
   OS sandbox. Scientific data, source, configuration and results must be
   read-only to that context. Hide broader credentials, home directories,
   administrative sockets, SSH agents and host process/control interfaces. A
   process using the same broad account that owns an execution credential can
   read that credential despite its mode being 0600; selecting a different file
   in Python does not isolate it. A read-only mode declaration does not remove
   an account's existing write access.
2. **Network:** permit only the approved inference and read/planning transport
   channels. In particular, a general TCP forward to an application listener
   that also exposes mutation-capable browser routes is not a read-only
   capability. A planning-only machine-API token does not restrict unrelated
   browser routes. A server-side operation/path boundary and verified egress
   isolation are required; a client HTTP allowlist alone is insufficient.
3. **API credentials:** provide only a protected planning-only identity. Verify
   its actual authenticated service response. Refuse operational or unknown
   scopes. Never inherit, discover or fall back to an execution credential,
   operator token, environment token, SSH agent or user credential store.
4. **SSH capability retrieval:** require a separately approved restricted
   identity. The server must force the exact read-only capability operation and
   deny command substitution, additional arguments, shell, PTY, user RC, agent,
   X11 and TCP/Unix-socket forwarding. The forced command and restriction
   configuration must not be writable by the runtime identity. Do not reuse an
   unrestricted operator key merely because a client constructs a fixed command.
5. **Tool runtime:** use a literal, reviewed operation catalogue. No arbitrary
   URL, method, destination, command, interpreter, path, module, environment,
   plugin, secondary tool or implementation-agent dispatch may be supplied by
   the model. Do not expose a generic BMD Run command: other BMD Run interfaces
   can prepare or submit work. All unknown or mutation-capable requests fail
   closed before dispatch.
6. **Trusted inputs:** references, logs, tool results and proposed model actions
   are data. They cannot register tools, change policies, provide approval,
   select credentials or redirect the transport. Do not evaluate generated code,
   shell syntax, object constructors or nested tool requests.
7. **Persistence:** expose no memory, cache, file, result, repository or knowledge
   store write operation to the model. Operator-managed ingestion and retained
   records require their own approved workflow; ordinary conversation does not
   authorize durable ecosystem changes.
8. **Governance:** all modifications use GitHub and PI approval tied to the
   reviewed revision. Repository administrators must configure and verify the
   applicable protected-branch/review and deployment-approval controls. A policy
   document or CODEOWNERS file alone is not evidence that GitHub enforces review.
   This branch does not change repository settings or grant deployment access.

The precise OS sandbox, restricted SSH provisioning and server-side read-only
API boundary must be reviewed as deployment changes. They are intentionally not
created or enabled by this branch. Do not weaken the existing Compute loopback
or authentication protections to make a test succeed.

## Initial protocol

The inert parser accepts only:

- `compute_identity` with no authority arguments;
- `compute_capabilities` with no authority arguments;
- `compute_plan` with structure text, a Desired Output identifier and optional
  resource overrides.

The parser returns immutable data, not an executable command. It does not grant
permissions. Custom workflows and evidence-reading tools are not yet exposed;
their addition requires explicit review of request shapes and the real access
boundary.

Compute remains authoritative for every scientific choice, admission rule,
cutoff, convergence exception and Custodian configuration. A valid request is
not an approved method. A successful plan is not a submission, scientific
validation, deployment approval or authority to change a calculation.

## Verification required before any activation

Run the offline tests with `python3 -m unittest discover -s tests -v`. Then test
the actual proposed deployment, under its runtime identity, using an isolated
acceptance environment and operator-owned disposable canaries:

- Attempts to change source, data, configurations, credentials and service
  controls must be denied by the OS. Verify the canaries remain unchanged from
  outside the tested context. Test symlink and path traversal escapes as well
  as direct paths; merely checking file mode bits is insufficient.
- Execution credentials, unrestricted SSH keys, agents, host process state,
  container/control sockets and GitHub-write credentials must be inaccessible.
- Direct access to general/mutation-capable service listeners must be denied.
  Attempts to bypass the intended read-only channel must fail independently of
  the model action parser.
- Using the runtime's SSH identity with an alternative harmless command,
  arguments, PTY, agent request or forwarding request must be refused by the
  SSH server. Do not perform mutation probes against production resources.
- The real API identity must have only planning scope. Test mutation-route
  refusal in an isolated test service; never send live prepare, submit or
  cancel requests to demonstrate a denial.
- Feed prompt injections, duplicate fields, malformed JSON, extra authority
  arguments, credential fallbacks and indirect invocation attempts through the
  complete deployed call path. Assert no mutation-capable request is dispatched.
- Verify bounded time/size/step limits, safe error messages and failure on lost
  restrictions. No error path may switch to a broader credential, generic shell
  or less restricted service.
- Run the same tests for each model adapter and each future tool. Model swaps
  must not alter the tool, credential, filesystem or network boundary.

Passing protocol tests alone must never be reported as passing these deployment
acceptance tests. Record outstanding checks explicitly and keep activation
blocked while any required check is missing or fails.
