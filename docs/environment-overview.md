# BMD computing environment: overview

Status: **draft for PI confirmation (2026-12-01).** Items marked **[CONFIRM]**
are not verified. Each statement names its source. This is orientation, not
policy: `bmd-lab/bmd-policy` is authoritative for policy, and BMD Compute is
authoritative for its own methodology.

## Components and who is authoritative for what

| Component | What it is | Authoritative for | Source |
| --- | --- | --- | --- |
| **POWER** | TAU's PowerSLURM HPC cluster. Login nodes include `powerslurm-login` and `powerslurm-login2`. Accounts are resolved centrally (LDAP/SSSD), for example `bmdguest`, UID 961275 | The files that actually executed (INCAR, KPOINTS, POSCAR, POTCAR, OUTCAR, `vasprun.xml`, Custodian logs) and SLURM accounting are the authoritative record of a calculation | POLICY.md L1.3, L3.1; 2026-11-29 audit; 2026-12-01 S4 |
| **SLURM** | POWER's scheduler. Group calculations use the account `power-leeburton-users_v2`. BMD Guest's GPU job runs in partition `gpu-leeburton-pool` | Job state and accounting | POLICY.md L6.1; `slurm/bmd-llm.slurm` |
| **BMD Compute** | The group's calculation service (`bmd-lab/bmd-compute`), with a browser interface and an authenticated machine API, running on the BMD VM (`host-bmd.tau.ac.il`). It prepares and submits VASP workflows on POWER as `bmdguest`, with a fixed account and partition | The group's standard computational methodology: Desired Outputs, stage settings, cutoffs, k-points, admission rules, resources and Custodian handling. Changes go through bmd-compute review | POLICY.md L2.1 (P1), L2.4, L2.10, A7.1; bmd-compute `docs/machine_api.md`, `docs/methodology.md` |
| **BMD Run** | Command-line client for BMD Compute's machine API | Not a methodology authority | bmd-compute `docs/machine_api.md`; POLICY.md L6 |
| **bmd-check** | Observes and reasons across sources; no action plane | Not a methodology authority | POLICY.md L1.3, A7.2 |
| **bmd-store** | Curated supporting evidence, datasets and tools | Curated evidence; it does not define methodology | POLICY.md L1.3 |
| **bmd-help** | Teaching material for people | Not a methodology authority | POLICY.md L1.3 |
| **BMD Guest** | The lab's central scientific AI agent, read-only. Its model is a deployment setting (currently Gemma 4 26B A4B, FP8, served by vLLM on one H100 in a self-requeuing 7-day SLURM job) | Nothing: its output is unreviewed advice (AI_AGENTS.md A7.3, A7.6) | `README.md`, `slurm/bmd-llm.slurm`, this repository |
| **bmd-policy** | The lab's policy repository: plain text, MIT, versioned with a manifest | Group policy | POLICY.md L8.5 (D-010) |

## BMD Compute in practice

- A **Desired Output** (for example `relaxed_energy`) selects a versioned
  workflow. BMD Compute resolves every setting. Values come from its
  capability contract or a plan it produces, not from papers or package
  defaults (POLICY.md L2.4).
- A **plan** is pure computation and never runs anything. Preparing and
  submitting are separate steps that need their own permissions (machine API
  scopes `read`, `plan`, `prepare`, `submit` and `cancel`; A7.1).
- The browser interface is reachable on the university network and VPN. By
  PI decision, that network is its access boundary (2026-12-01).
- Version on the VM: on 2026-11-29 the running service used the checkout
  `bmd-compute-v1.4.0-test` at commit `caed4eff` with local changes. Which
  Desired Outputs are validated in which release is recorded by BMD Compute,
  not here (POLICY.md L2.12). **[CONFIRM the current deployed release.]**

## BMD Guest in practice

- **What it can do:** search the reference library with citations, read
  approved result directories (not on the onboarding channel), and, once the
  VM gate is provisioned, retrieve BMD Compute's identity, capabilities and
  plans. It cannot prepare, submit, cancel or modify anything.
- **How it is isolated:** the tool runtime runs in a bubblewrap sandbox with
  no network, no credentials and read-only files. Its only exits are the
  model and the VM gate's three read-only words. It was tested on
  `powerslurm-login2` on 2026-12-01, at bmd-guest commit `61fe6da`: the escape
  probe passed, and a reference-library question was answered. The VM gate is
  not yet provisioned. The policy still does not describe Guest
  as compliant until the L7.15 mechanisms are verified (D-023 (9)); for
  example, the vLLM endpoint has no client authentication yet.
- **How to reach it:** participants use a per-person, per-tool SSH key that
  can only run the BMD Guest session (`onboard`, `document`, `ask`), never a
  shell (AI_AGENTS.md A2.2).
- **No research data on the onboarding channel:** no unpublished structures,
  results or files (POLICY.md L7.16 note).

## Where to find authoritative information

| Question | Source |
| --- | --- |
| Group policy | Your own verified local copy of `bmd-lab/bmd-policy` (`tools/verify_policy.py`) |
| How a calculation type is set up | BMD Compute: its capabilities and plans, and its docs at the deployed commit |
| What actually ran | The calculation's files on POWER and SLURM accounting (L3.1) |
| A project's scope, methods and permissions | The approved project record and agent profile (L2.14, A4.5). **[CONFIRM where approved records are kept until the profile registry exists (Q-31).]** |
| Resource limits for autonomous agents | D-007 in bmd-policy `DECISIONS.md` (4 jobs per project, 2 nodes, 7 days, arrays up to 20, one infrastructure retry), unless the approved profile sets others (AI_AGENTS.md A4.3) |
| Project history and results | **[CONFIRM: project repositories, run records and bmd-store locations]** |

## Not yet confirmed

These could probably be checked against bmd-help ("Working on the TAU
Supercomputer") and the local bmd-compute checkout, which were not readable
in this session.

- **[CONFIRM]** The group storage layout under `/bmd` (seen: `/bmd/bmdguest`,
  `/bmd/shared`, per-user directories such as `/bmd/itay-yona`). Which
  directories hold calculations, which are shared, and which Guest may read.
- **[CONFIRM]** Partitions and QOS available to researchers and agents
  beyond `gpu-leeburton-pool` (POLICY.md L6.1; Q-24). The policy mentions
  `leeburton-pool` for bmd-check's scheduler observation (A7.2).
- **[CONFIRM]** How new members obtain POWER accounts and access to the VPN
  and BMD Compute.
