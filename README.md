# bmd-guest

On-cluster LLM service for the BMD Lab.

The integration security contract is in [SECURITY.md](SECURITY.md). BMD Guest is
strictly read-only; recommendations cannot become changes or deployments. The
review-only protocol foundation and its offline tests do not activate tools or
replace OS, SSH, API or PI-approval enforcement.

Runs Gemma 4 26B A4B (Apache 2.0) under vLLM on one full H100 as a long-lived, self-requeuing SLURM job. Provides an OpenAI-compatible endpoint for diagnosis, standards questions, paper summaries, and issue drafting.

## Current baseline

- Model: `google/gemma-4-26b-a4b-it` (FP8)
- Environment: `/bmd/bmdguest/envs/bmd-llm`
- Endpoint: port 8000 on the compute node
- System prompt: supplied by the client in the `system` message (`system_prompt.txt`). When the read-only tools are active, the runtime appends `prompts/tool_protocol.txt`.
- Reference library: built offline by an operator, read-only at runtime (see `docs/reference-library.md`)
- Read-only tool runtime: `bmd_guest/runtime.py`, started in a network-less bubblewrap sandbox by `deploy/power/bmd_guest_broker.py`. Its only exits are the model and the VM gate.
- Onboarding: participants (Codex first) reach BMD Guest with a restricted SSH key, receive verified policy text verbatim and converse with the model (`docs/onboarding.md`; in use on POWER for the first participant, from WSL)
- Deployment plan, checks, acceptance tests and rollback: `docs/infrastructure-requirements.md` (S1–S4 carried out on POWER)

## Quick start

```bash
cd /bmd/bmdguest/projects/bmd-guest
sbatch slurm/bmd-llm.slurm
