"""Record BMD Compute responses for BMD Guest's offline planning tests.

Development tool only: never deployed, never imported by bmd_guest, never run
by the tests. It records the cases bmd-run's f428ed0 set does not cover
(tests/fixtures/compute_api_v1_f428ed0/README.md lists both sources).

Run it with the interpreter of a separate BMD Compute test environment, given
as an absolute path, against a Compute checkout at the reference commit::

    /abs/compute-venv/bin/python tools/record_compute_fixtures.py record \
        --compute-checkout /abs/bmd-compute
    /abs/compute-venv/bin/python tools/record_compute_fixtures.py compare \
        --compute-checkout /abs/bmd-compute

Nothing opens a network connection. Plan and identity requests go to Compute's
FastAPI application in-process (Starlette ``TestClient`` on a loopback client
address) with a principal holding exactly the ``plan`` scope, as the deployed
observer does. The capability payload comes from the same fixed producer the
VM gate runs (``python -B -E -s -m backend.calculations.capabilities``). The
token is generated for the run, kept in a temporary store and never recorded:
the recorder refuses to write a file that contains token material. No
normalisation is applied; files are Compute's JSON re-serialised with sorted
keys and two-space indentation.
"""

import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "compute_api_v1_f428ed0"
REFERENCE_COMMIT = "f428ed065a42cd2037de94f46f590de4495debcb"
PRINCIPAL = "bmd-guest-observer"
LOOPBACK = ("127.0.0.1", 50000)
PLAN_PATH = "/api/v1/plans"


def _compute_test_constant(compute, module, name):
    """A string constant from one of Compute's own test modules, read without importing it."""
    tree = ast.parse((compute / "tests" / (module + ".py")).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and [getattr(t, "id", None) for t in node.targets] == [name]:
            value = ast.literal_eval(node.value)
            if isinstance(value, str):
                return value
    raise SystemExit("%s not found in Compute tests/%s.py" % (name, module))


def _client(compute, workdir):
    sys.path[:0] = [str(compute)]
    os.chdir(compute)
    import main  # noqa: E402  (Compute's application, from the checkout)
    from compute_api import auth as api_auth  # noqa: E402
    from starlette.testclient import TestClient  # noqa: E402

    token, token_id, verifier = api_auth.generate_token()
    store = workdir / "api_tokens.json"
    store.write_text(json.dumps({"schema": "bmd_compute.api_tokens", "schema_version": 1, "principals": [
        {"principal": PRINCIPAL, "token_id": token_id, "verifier": verifier, "scopes": ["plan"],
         "enabled": True}]}), encoding="utf-8")
    os.chmod(store, 0o600)
    os.environ[api_auth.TOKENS_FILE_ENV] = str(store)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return TestClient(main.app, client=LOOPBACK), token


def _capabilities(compute):
    completed = subprocess.run(
        [sys.executable, "-B", "-E", "-s", "-m", "backend.calculations.capabilities"],
        cwd=str(compute), env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": os.path.expanduser("~")},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, shell=False)
    return json.loads(completed.stdout)


def record(compute):
    structures = {
        "Si.POSCAR": _compute_test_constant(compute, "test_input_reference_contract", "SI_POSCAR"),
        "Bi2Se3.POSCAR": _compute_test_constant(compute, "test_automatic_soc", "BI2SE3_POSCAR"),
    }
    si, bi2se3 = structures["Si.POSCAR"], structures["Bi2Se3.POSCAR"]
    cases = {"capabilities": {
        "case": "capabilities",
        "request": {"producer": "python -B -E -s -m backend.calculations.capabilities"},
        "response": {"body": _capabilities(compute)},
    }}
    with tempfile.TemporaryDirectory(prefix="bmd-guest-compute-fixtures-") as tmp:
        cwd = os.getcwd()
        try:
            client, token = _client(compute, Path(tmp))
            headers = {"Authorization": "Bearer " + token}

            def call(name, method, path, body=None):
                response = (client.get(path, headers=headers) if method == "GET"
                            else client.post(path, headers=headers, json=body))
                cases[name] = {"case": name,
                               "request": {"method": method, "path": path, "principal": PRINCIPAL, "body": body},
                               "response": {"status": response.status_code,
                                            "content_type": response.headers.get("content-type"),
                                            "body": response.json()}}

            def plan(structure, desired_output):
                return {"structure": {"format": "poscar", "text": structure},
                        "workflow": {"desired_output": desired_output}}

            call("identity", "GET", "/api/v1/identity")
            call("plan_bi2se3_poscar_electronic_band_structure", "POST", PLAN_PATH,
                 plan(bi2se3, "electronic_band_structure"))
            call("plan_si_poscar_unknown_desired_output", "POST", PLAN_PATH, plan(si, "band_gap"))
            call("plan_si_poscar_new_structure_desired_output", "POST", PLAN_PATH, plan(si, "new_structure"))
            call("plan_si_poscar_invalid_structure", "POST", PLAN_PATH,
                 plan("not a structure\n", "relaxed_energy"))
        finally:
            os.chdir(cwd)
    files = dict(structures)
    for name, case in cases.items():
        files[name + ".json"] = json.dumps(case, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    for name, text in files.items():
        if token in text or token.rsplit(".", 1)[-1] in text:
            raise SystemExit("refusing to write %s: it contains token material" % name)
    return files


def _manifest(directory, recorded):
    names = sorted(p.name for p in directory.iterdir()
                   if p.is_file() and p.name not in ("MANIFEST.json", "README.md"))
    return json.dumps({
        "schema": "bmd_guest.compute_fixtures", "schema_version": 1, "compute_commit": REFERENCE_COMMIT,
        "recorded_here": sorted(recorded),
        "files": {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in names},
    }, indent=2, sort_keys=True) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mode", choices=("record", "compare"))
    parser.add_argument("--compute-checkout", required=True, type=Path)
    args = parser.parse_args(argv)
    compute = args.compute_checkout
    if not compute.is_absolute() or not Path(sys.executable).is_absolute():
        raise SystemExit("use an absolute Compute checkout path and interpreter path")
    head = subprocess.run(["git", "-C", str(compute), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=False).stdout.strip()
    if head != REFERENCE_COMMIT:
        raise SystemExit("Compute checkout is at %s, expected %s" % (head or "unknown", REFERENCE_COMMIT))
    files = record(compute)
    if args.mode == "record":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (FIXTURES / name).write_text(text, encoding="utf-8")
        (FIXTURES / "MANIFEST.json").write_text(_manifest(FIXTURES, files), encoding="utf-8")
        print("recorded %d files into %s" % (len(files), FIXTURES))
        return 0
    differences = [name for name, text in files.items()
                   if not (FIXTURES / name).is_file() or (FIXTURES / name).read_text(encoding="utf-8") != text]
    for name in differences:
        print("DIFFERS: " + name)
    print("compare ok" if not differences else "compare FAILED")
    return 0 if not differences else 1


if __name__ == "__main__":
    raise SystemExit(main())
