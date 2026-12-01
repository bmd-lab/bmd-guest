# Deployment review: no activation is authorized

The earlier client-only integration proposal is superseded by the strict
read-only security requirement. A fixed command constructed by a client does
not restrict an unrestricted SSH key. A planning token does not constrain a
separate anonymous browser route. Existing operator or shared guest identities
must not be assumed to be suitable runtime identities.

The protocol library in this branch is deliberately disconnected. Do not add a
live executor until the following architecture and provisioning have passed PI
review, been applied by an authorized operator, and passed deployment acceptance
tests. No production provisioning commands or service changes are included here.

## Proposed boundaries

1. Run the client under a dedicated observer identity or an independently
   verified OS sandbox. Mount only the required program and evidence sources,
   read-only. Do not expose the broader guest/operator home, execution token,
   unrestricted SSH keys, SSH agents, host process filesystem or control sockets.
   Deny access to existing mutation-capable network endpoints. Disable privilege
   escalation and escape paths. If this context cannot be demonstrated, stop.
2. Publish capability JSON through a dedicated SSH identity whose server-side
   configuration forces precisely the approved capability producer. No model
   argument may influence command, destination, environment, module, checkout
   or interpreter. Deny shell/subsystem selection, PTY, user RC, agent, X11 and
   all forwarding for that identity. Keep its authorization and forced command
   outside the runtime identity's write permissions. The existing unrestricted
   operator key is not an acceptable substitute.
3. Provide planning through an independently enforced read/planning transport
   boundary. The endpoint reachable from the observer context must expose only
   the approved identity/capability reads and non-submitting plan method. It must
   not also expose browser, attempt, prepare, submit, cancel or administration
   routes. A server-side route-restricted listener/gateway using the existing
   Compute implementation is one possible deployment. If SSH forwarding is used,
   use a separate forward-only identity restricted by the SSH server to that
   read-only listener, with shell, other destinations, reverse forwarding,
   Unix-socket forwarding, agent, PTY and subsystem access denied. Do not forward
   the general application port and rely only on the client URL allowlist.
4. Use exactly a planning-only API credential at that boundary. The observer
   context must be unable to read an execution credential through another path.
   Verify the real authenticated identity and scopes. A broader inherited token
   or a missing restriction is a startup failure, never a fallback opportunity.
5. Only after those boundaries are accepted, attach a model-independent client
   dispatcher. It may accept only the literal reviewed operations. Validated
   model arguments remain data. There is no generic process, SSH, HTTP, Git,
   deployment, store-write or implementation-agent operation. Future evidence
   readers require the same scrutiny, including symlinks and credential files.

Any restricted listener, SSH account/key configuration, firewall/sandbox policy
or approval setting is a separate reviewed infrastructure change. The precise
mechanism depends on administrator-supported facilities. This proposal does not
claim such facilities are configured or approved today, and does not silently
replace the working inference or Compute service.

## Keep existing scientific authority

Compute continues to construct and validate plans. The connector transports its
values and diagnostics; it does not reproduce cutoffs, convergence exceptions,
resource estimates, Custodian recovery rules or method-admission decisions.
Experimental/unvalidated fields and deployment/provenance limitations remain
visible. Missing capabilities are reported as missing. Numerical answers from
the model are not executable decisions.

The runtime, tools, approved knowledge and review tests remain outside model
weights. Replacing Gemma changes the model adapter, not its access rights.

## Review and release sequence

1. Review this security/protocol branch through GitHub. Designate the PI's review
   identity and establish the repository and deployment approval controls. An
   unprotected branch or a policy statement is not an approval mechanism.
2. Have the PI review the exact OS/network and server-side SSH/API enforcement
   design before an operator provisions it. No model or model tool performs
   provisioning. Keep the existing working services unchanged during review.
3. In an isolated acceptance environment, verify the deployed restrictions and
   run the cases in `tests/deployment_acceptance_cases.json`. Use disposable
   operator-owned canaries; do not test mutation denial by modifying production.
4. Review a separate executor/client change. It must not load unrestricted
   credentials or reach general service listeners, even when inherited settings
   suggest them. Correct BMD Run identity/projection compatibility in its own
   reviewed repository change; do not monkeypatch its closed endpoint table.
5. Require PI approval of the reviewed revisions and acceptance evidence before
   deployment. If a required restriction is absent or later lost, do not expose
   tools. No general-shell or broader-credential fallback is permitted.

## Outstanding work

There is no live model adapter or executor in this branch. Dedicated runtime
isolation, restricted SSH identities, a restricted planning channel, actual
permission tests, GitHub approval enforcement and deployment approval have not
been implemented here. The operator specification for them, with verification
and rollback steps, is `docs/infrastructure-requirements.md`. It supersedes
the gateway and tunnel proposal in this document with a forced-command VM gate. The offline tests must not be described as evidence
that any of those outstanding requirements has passed.
