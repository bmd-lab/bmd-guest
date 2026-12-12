# BMD Compute f428ed0 responses for BMD Guest planning tests

Responses of BMD Compute `f428ed065a42cd2037de94f46f590de4495debcb` (main, 8 Dec
2026). Test fixtures only: never edit them; add a new directory for a newer
Compute commit. `MANIFEST.json` gives every file's SHA-256 and is checked by
`tests/test_plan_summary.py`. Structures are Compute's own public test
structures. No file contains token material.

The plan request, schema and projection code is identical in Compute 86bb508
(the version deployed on the VM when these were recorded) and f428ed0; the
only capability-payload difference is
`experimental_capabilities[structure_search].defaults_policy.policy_version`
(1 at 86bb508, 2 at f428ed0).

## Copied from bmd-run

Copied byte for byte from bmd-lab/bmd-run
`tests/fixtures/compute_api_v1_main_f428ed0/` at bmd-run commit
`3c36579d59bdefff1bc00adab18eccbf469b92ae`; see its `RECORDING.md`. bmd-run
recorded them in process (Starlette `TestClient`, Compute's in-memory fake
POWER, no network or SSH) with a principal holding the `plan` and `read`
scopes. Each was re-requested here as the plan-only principal and the
response was identical. SHA-256 values below equal bmd-run's `MANIFEST.json`.

| File | Request | SHA-256 |
|---|---|---|
| `NiO.POSCAR` | `NIO_POSCAR` from Compute `tests/test_input_reference_contract.py` | `1b7dd427ec1e9dc84153b000742cc50cdad0a45fba4620527e0b99b44c85a33b` |
| `plan_bi2se3_poscar_electronic_dos.json` | Bi2Se3, `electronic_dos` (`soc_omitted_from_hse06_stages`; `soc.heavy_elements` is `unsupported_for_workflow`) | `b39b647b7206a3383d0ac28ce7021b0a327cc90b26c32ba237396277d38d0f18` |
| `plan_bi2se3_poscar_energy_only.json` | Bi2Se3, `energy_only` (automatic SOC + dispersion) | `05761b506cfc27997e9c585a7984c710fcc79afca1191fc6834802acdfc61d8c` |
| `plan_bi2se3_poscar_relaxed_energy.json` | Bi2Se3, `relaxed_energy` | `38c6403444b5ea535686b979b40c2778eef1987a7fe69dd268879f8f8481b4e0` |
| `plan_nio_poscar_relaxed_energy.json` | NiO, `relaxed_energy` (automatic DFT+U and spin); the full reply exceeds the 20,000-character result budget | `1ce87293b9aa6b22066a25e2bb0684dfcf6d6242b869491f1b92dae9c400ec6a` |
| `plan_si_custom_pbe_relax_hse06_static.json` | Si, custom PBE relax -> HSE06 static (BMD Guest cannot request custom workflows; used only to test the projection) | `0015447a01e6b169fb7aef6c0717f99aeb74931c2cd31015b53a69e6daea2c08` |
| `plan_si_poscar_electronic_band_structure.json` | Si, `electronic_band_structure` | `89cff73cb9abcdf7b2e889817dd106430dee58d7fae1a70b592bf2c21ccfa14a` |
| `plan_si_poscar_relaxed_energy.json` | Si, `relaxed_energy`, automatic resources | `fc06ce9e267f32694dc2c4afc2c3723414df0dc8131dfa00f892955ee210eda4` |
| `plan_si_relaxed_energy_manual.json` | Si, `relaxed_energy`, 48 CPUs, 64 GB, 12:00:00 | `4a807b19b01c039887ce8040c04ad09c935b8715cff3f844b0006cbb243ae269` |

## Recorded here

Recorded by `tools/record_compute_fixtures.py` (12 Dec 2026) in process against
Compute's FastAPI application with a principal holding exactly the `plan`
scope: no network, no SSH, no POWER, no tokens written. `compare` mode
re-records and reported `compare ok`.

| File | Request |
|---|---|
| `Bi2Se3.POSCAR` | `BI2SE3_POSCAR` from Compute `tests/test_automatic_soc.py` |
| `Si.POSCAR` | `SI_POSCAR` from Compute `tests/test_input_reference_contract.py` |
| `capabilities.json` | the capability payload, from the producer the VM gate runs (`python -B -E -s -m backend.calculations.capabilities`) |
| `identity.json` | `GET /api/v1/identity` as the plan-only principal `bmd-guest-observer` |
| `plan_bi2se3_poscar_electronic_band_structure.json` | Bi2Se3, `electronic_band_structure` (HSE06 band structure; `soc_omitted_from_hse06_stages`) |
| `plan_si_poscar_invalid_structure.json` | unreadable POSCAR: 422 `structure_invalid` |
| `plan_si_poscar_new_structure_desired_output.json` | Si, `new_structure`: 422 `invalid_request`, problem `use_structure_search_plans` |
| `plan_si_poscar_unknown_desired_output.json` | Si, `band_gap`: 422 `calculation_invalid`, `diagnostic_code` `unknown_desired_output` |

Environment (separate from BMD Guest, which stays standard-library only):

    git clone https://github.com/bmd-lab/bmd-compute /abs/bmd-compute
    git -C /abs/bmd-compute checkout f428ed065a42cd2037de94f46f590de4495debcb
    uv venv --seed --python 3.12 /abs/compute-venv
    uv pip install --python /abs/compute-venv/bin/python fastapi uvicorn jinja2 \
        python-multipart paramiko httpx pytest \
        "bmd-agent @ git+https://github.com/bmd-lab/bmd-check@5e3a202eabd481dfb3622a9c6a84f47cd8ed4f4d" \
        -r /abs/bmd-compute/constraints/scientific-runtime.txt
    /abs/compute-venv/bin/python tools/record_compute_fixtures.py record \
        --compute-checkout /abs/bmd-compute

Use absolute paths throughout.
