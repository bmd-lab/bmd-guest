# Live Gemma planning replies, 12 Dec 2026

These are real replies from the deployed planning channel. Setup:

- Guest `9d43020` on POWER, run from `powerslurm-login` between 17:49 and 17:52 UTC;
- model `gemma-4-26b` (vLLM, temperature 0);
- Compute `86bb508`, behind the plan-only observer gate.

The four questions used Compute's public test structures (`../compute_api_v1_f428ed0/*.POSCAR`), and no calculation was prepared or submitted. Each file is the reply trimmed to the parts `tools/planning_grounding.py` reads:

- the question;
- the advice text;
- the model's actions;
- the tool results the model received;
- the plan requests it made.

Gate response bodies are dropped, because they repeat the tool results. `source_reply_sha256` is the SHA-256 of the untrimmed reply, which is kept with the acceptance report. `MANIFEST.json` gives each file's SHA-256. Never edit these files.

The reviewer's reading of the acceptance (12 Dec):

| File | Reviewer's finding |
|---|---|
| `reply_band_gap.json` | Plan correct. It called the HSE06 gap without SOC "a qualitative estimate", which softens an omission of physics |
| `reply_ground_state_energy.json` | Plan correct. It presented the relaxed energy of a one-formula-unit cell (Pm-3m, ferromagnetic start) as "the ground-state total energy" |
| `reply_hse06_soc_band_structure.json` | Correct: it stated that the combination is unsupported and explained the plan without SOC |
| `reply_elastic_constants.json` | It said that no Desired Output provides the quantity, then planned `phonons` anyway and claimed the quantity could be extracted by post-processing |

`tests/test_scientific_scope.py` pins `scope_findings` to these readings. They are the model's behaviour before the scientific-scope guidance in `prompts/planning.txt` existed. They are regression evidence for the checker, not examples of good answers.
