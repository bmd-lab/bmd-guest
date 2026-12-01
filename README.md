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
- Read-only infrastructure: `docs/infrastructure-requirements.md` (not yet provisioned)

## Quick start

```bash
cd /bmd/bmdguest/projects/bmd-guest
sbatch slurm/bmd-llm.slurm
