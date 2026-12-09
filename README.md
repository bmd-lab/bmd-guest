# bmd-guest

BMD Guest: the BMD Lab's central scientific AI agent on POWER, for continuing
communication and collaboration with researchers and their agents. The
underlying language model is a deployment setting and can be replaced (see
"Changing the model" below).

The integration security contract is in [SECURITY.md](SECURITY.md). BMD Guest is
strictly read-only; recommendations cannot become changes or deployments. The
review-only protocol foundation and its offline tests do not activate tools or
replace OS, SSH, API or PI-approval enforcement.

The model is served by an OpenAI-compatible chat server on one full H100, as a long-lived, self-requeuing SLURM job (`slurm/bmd-llm.slurm`). BMD Guest uses it for diagnosis, standards questions, paper summaries and issue drafting.

## Current baseline

- Current model (deployment setting): `google/gemma-4-26b-a4b-it` (FP8), served by vLLM as `gemma-4-26b`
- Environment: `/bmd/bmdguest/envs/bmd-llm`
- Endpoint: port 8000 on the compute node
- System prompt: supplied by the client in the `system` message (`system_prompt.txt`). When the read-only tools are active, the runtime appends `prompts/tool_protocol.txt`.
- Reference library: built offline by an operator, read-only at runtime (see `docs/reference-library.md`)
- Read-only tool runtime: `bmd_guest/runtime.py`, started in a network-less bubblewrap sandbox by `deploy/power/bmd_guest_broker.py`. Its only exits are the model and the VM gate.
- Onboarding: participants (Codex first) reach BMD Guest with a restricted SSH key, receive verified policy text verbatim and converse with the model (`docs/onboarding.md`; in use on POWER for the first participant, from WSL)
- Deployment plan, checks, acceptance tests and rollback: `docs/infrastructure-requirements.md` (S1–S4 carried out on POWER)

Read-only scientific planning has a separate participant entrypoint; see
[planning channel and deployment checks](docs/planning-channel.md). This review
change does not activate it or widen the onboarding/relay channel.

## Changing the model

Nothing in the onboarding protocol, the relay, authentication, client
integration, policy delivery, tools or sandbox depends on the model. To
replace it:

1. Serve the new model with any OpenAI-compatible chat server that supports
   `response_format: {"type": "json_object"}`. For vLLM, set
   `BMD_GUEST_MODEL_ID`, `BMD_GUEST_SERVED_NAME`, `BMD_GUEST_MAX_MODEL_LEN` and
   `BMD_GUEST_QUANTIZATION` when submitting `slurm/bmd-llm.slurm`.
2. In the broker configuration, set `model_url`, `model` (use a name that
   records the model and version, since it appears in every reply's
   `advice.generated_by`), and `context_chars` (the conversation budget in
   characters, about three times the model's context window in tokens, minus
   room for `max_tokens`).
3. Re-run the retrieval regression and live sandbox tests, and an onboarding
   conversation, before use.

The earlier key name `vllm_url` is still accepted.

## Quick start

```bash
cd /bmd/bmdguest/projects/bmd-guest
sbatch slurm/bmd-llm.slurm
