"""Bounded plan summaries and section reads, against real recorded Compute f428ed0 responses.

Fixtures: tests/fixtures/compute_api_v1_f428ed0 (README.md gives provenance).
Everything here is offline: a replaying channel stands in for the broker.
"""

import copy
import hashlib
import importlib.util
import json
import pathlib
import unittest

from bmd_guest import plan_summary, runtime
from bmd_guest.readonly_protocol import PolicyError, parse_model_action
from bmd_guest.runtime import MAX_RESULT_CHARS, TOOL_RESULT_PREFIX, execute, run_session

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "compute_api_v1_f428ed0"
_spec = importlib.util.spec_from_file_location("bmd_guest_broker", ROOT / "deploy/power/bmd_guest_broker.py")
broker_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(broker_module)
TRUNCATION_MARK = "…[truncated"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def plan_cases():
    return sorted(path.name for path in FIXTURES.glob("plan_*.json"))


def accepted_plans():
    """Accepted plans BMD Guest can request (custom workflows are not exposed)."""
    return [name for name in plan_cases() if load(name)["response"]["status"] == 200
            and "desired_output" in load(name)["request"]["body"]["workflow"]]


def gate_reply(case):
    """What the VM gate returns for this recorded Compute response (deploy/vm/bmd_guest_gate.py)."""
    return {"ok": True, "operation": "plan", "status": case["response"]["status"], "body": case["response"]["body"]}


def model_arguments(case, **extra):
    """The compute_plan arguments a model sends for this recorded request."""
    body = case["request"]["body"]
    arguments = {"structure": body["structure"], "desired_output": body["workflow"]["desired_output"]}
    if "resources" in body:
        arguments["resources"] = body["resources"]
    arguments.update(extra)
    return arguments


def request(case, **extra):
    return parse_model_action(json.dumps({"tool": "compute_plan", "arguments": model_arguments(case, **extra)}))


class ReplayChannel:
    """Validates every gate request with the real broker rules, then replays Compute."""

    def __init__(self, cases):
        self.cases = cases
        self.gates = []

    def call(self, message):
        word, raw = broker_module.validate_gate(message)
        self.gates.append((word, json.loads(raw)))
        for case in self.cases:
            if case["request"]["body"] == json.loads(raw):
                return {"ok": True, "reply": gate_reply(case)}
        raise AssertionError("no recorded response for this request")


def leaf_paths(value, prefix=()):
    if type(value) is dict:
        for key, item in value.items():
            yield from leaf_paths(item, prefix + (key,))
    elif type(value) is list and value:
        for index, item in enumerate(value):
            yield from leaf_paths(item, prefix + (index,))
    else:
        yield prefix, value


def at(document, path):
    for key in path:
        document = document[key]
    return document


def code_values(body):
    """Independent of plan_summary: every value under a `code` or `diagnostic_code` key."""
    return [value for path, value in leaf_paths(body) if path and path[-1] in ("code", "diagnostic_code")]


class FixtureProvenanceTests(unittest.TestCase):
    def test_manifest_matches_every_fixture(self):
        manifest = load("MANIFEST.json")
        self.assertEqual(manifest["compute_commit"], "f428ed065a42cd2037de94f46f590de4495debcb")
        names = sorted(p.name for p in FIXTURES.iterdir() if p.name not in ("MANIFEST.json", "README.md"))
        self.assertEqual(sorted(manifest["files"]), names)
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest(), manifest["files"][name])

    def test_readme_records_every_copied_file_with_its_bmd_run_hash(self):
        readme = (FIXTURES / "README.md").read_text(encoding="utf-8")
        manifest = load("MANIFEST.json")
        for name in sorted(set(manifest["files"]) - set(manifest["recorded_here"])):
            with self.subTest(name=name):
                self.assertIn("`%s`" % name, readme)
                self.assertIn(manifest["files"][name], readme)

    def test_fixtures_contain_no_token_material(self):
        for path in FIXTURES.iterdir():
            text = path.read_text(encoding="utf-8").lower()
            with self.subTest(name=path.name):
                self.assertNotIn("bearer ", text)
                self.assertNotIn("authorization", text)


class SummaryAcceptanceTests(unittest.TestCase):
    """Acceptance 1: every recorded f428ed0 plan, summarised and read back by section."""

    def summary(self, name):
        case = load(name)
        channel = ReplayChannel([case])
        result = execute(request(case), channel, None, None, {})
        return case, case["response"]["body"], result, channel

    def test_the_cases_named_in_the_milestone_are_present(self):
        names = set(accepted_plans())
        for required in ("plan_si_poscar_relaxed_energy.json", "plan_nio_poscar_relaxed_energy.json",
                         "plan_bi2se3_poscar_energy_only.json", "plan_bi2se3_poscar_relaxed_energy.json",
                         "plan_bi2se3_poscar_electronic_dos.json", "plan_bi2se3_poscar_electronic_band_structure.json",
                         "plan_si_poscar_electronic_band_structure.json", "plan_si_relaxed_energy_manual.json"):
            self.assertIn(required, names)

    def test_full_nio_plan_would_have_been_truncated(self):
        case = load("plan_nio_poscar_relaxed_energy.json")
        self.assertGreater(plan_summary.size(gate_reply(case)), MAX_RESULT_CHARS)

    def test_summary_fits_the_budget_and_is_never_truncated(self):
        for name in [n for n in plan_cases() if n in accepted_plans() or load(n)["response"]["status"] != 200]:
            with self.subTest(name=name):
                case, _, result, _ = self.summary(name)
                self.assertLessEqual(plan_summary.size(result), MAX_RESULT_CHARS)
                message = runtime._result_message(request(case), result)
                self.assertNotIn(TRUNCATION_MARK, message)

    def test_summary_keeps_digest_treatments_codes_and_resource_basis(self):
        for name in accepted_plans():
            with self.subTest(name=name):
                _, body, result, _ = self.summary(name)
                plan = result["plan"]
                self.assertEqual(plan["plan_digest"], body["plan_digest"])
                self.assertEqual(plan["plan_digest_version"], body["plan_digest_version"])
                self.assertEqual(plan["request"], body["request"])
                self.assertEqual(plan["policies"], body["policies"])
                self.assertEqual(plan["resources"], body["resources"])
                self.assertEqual([(s["index"], s["stage_type"], s["theory"], s["modifiers"])
                                  for s in plan["workflow"]["stages"]],
                                 [(s["index"], s["stage_type"], s["theory"], s["modifiers"])
                                  for s in body["workflow"]["stages"]])
                selection = body["resource_selection"]
                self.assertEqual(plan["resource_selection"]["sources"], selection["sources"])
                for key in ("basis", "explanation", "recommended"):
                    self.assertEqual(plan["resource_selection"]["walltime"][key], selection["walltime"][key])
                rules = {c["id"]: c["policy_source"]["rule_id"]
                         for c in (body["method_considerations"] or {}).get("considerations", [])}
                treatments = body["automatic_treatments"] or {}
                applied = plan["automatic_treatments"]["applied_treatments"] if treatments else []
                self.assertEqual(len(applied), len(treatments.get("applied_treatments", [])))
                for kept, original in zip(applied, treatments.get("applied_treatments", [])):
                    self.assertEqual(kept["consideration_id"], original["consideration_id"])
                    self.assertEqual(kept["stage_indices"], original["stage_indices"])
                    self.assertEqual(kept["rule_id"], rules[original["consideration_id"]])
                for kept, original in zip((plan.get("method_considerations") or {}).get("considerations", []),
                                          (body["method_considerations"] or {}).get("considerations", [])):
                    for key in ("id", "status", "selection_state", "trigger_classes", "trigger_elements"):
                        self.assertEqual(kept[key], original[key])
                    for key in ("rule_id", "policy_version"):
                        self.assertEqual(kept["policy_source"][key], original["policy_source"][key])
                summary_text = json.dumps(result, ensure_ascii=False)
                for code in code_values(body):
                    self.assertIn(json.dumps(code, ensure_ascii=False), summary_text)
                self.assertEqual([c["value"] for c in result["codes"]], code_values(body))
                self.assertEqual(result["absent"], [])

    def test_summary_values_are_copied_never_rewritten(self):
        for name in accepted_plans():
            with self.subTest(name=name):
                _, body, result, _ = self.summary(name)
                for path, value in leaf_paths(result["plan"]):
                    if path[:2] == ("automatic_treatments", "applied_treatments") and path[-1] == "rule_id":
                        consideration = at(result["plan"], path[:-1])["consideration_id"]
                        rules = {c["id"]: c["policy_source"]["rule_id"]
                                 for c in body["method_considerations"]["considerations"]}
                        self.assertEqual(value, rules[consideration])
                        continue
                    self.assertEqual(at(body, path), value, path)

    def test_a_custom_workflow_plan_recorded_by_bmd_run_also_summarises(self):
        # Guest cannot request custom workflows; this only checks the projection.
        body = load("plan_si_custom_pbe_relax_hse06_static.json")["response"]["body"]
        result = plan_summary.summarize({"ok": True, "status": 200, "body": body}, MAX_RESULT_CHARS)
        self.assertEqual(result["plan"]["plan_digest"], body["plan_digest"])
        for path, value in leaf_paths(result["plan"]):
            self.assertEqual(at(body, path), value)

    def test_mixed_codes_are_kept_verbatim(self):
        _, body, result, _ = self.summary("plan_bi2se3_poscar_electronic_dos.json")
        omitted = result["plan"]["automatic_treatments"]["omitted_treatments"][0]
        original = body["automatic_treatments"]["omitted_treatments"][0]
        for key in ("code", "message", "title", "severity", "application_state", "consideration_id",
                    "stage_indices", "admission_policy_id", "admission_policy_version"):
            self.assertEqual(omitted[key], original[key])
        self.assertEqual(omitted["code"], "soc_omitted_from_hse06_stages")
        unsupported = [c for c in result["plan"]["method_considerations"]["considerations"]
                       if c["selection_state"] == "unsupported_for_workflow"]
        self.assertEqual([c["id"] for c in unsupported], ["soc.heavy_elements"])

    def test_section_list_names_every_section_with_its_size(self):
        for name in accepted_plans():
            with self.subTest(name=name):
                _, body, result, _ = self.summary(name)
                listing = {item["section"]: item for item in result["sections"]}
                self.assertEqual(set(listing), set(body))
                for section, item in listing.items():
                    self.assertEqual(item["chars"], plan_summary.size(body[section]))
                    expected = ("omitted" if section not in result["plan"] else
                                "verbatim" if result["plan"][section] == body[section] else "projected")
                    self.assertEqual(item["in_summary"], expected)
                self.assertEqual(listing["scientific_inputs"]["in_summary"], "omitted")

    def test_section_reads_return_every_section_verbatim_from_one_compute_request(self):
        for name in accepted_plans():
            with self.subTest(name=name):
                case = load(name)
                body = case["response"]["body"]
                channel, plans = ReplayChannel([case]), {}
                execute(request(case), channel, None, None, plans)
                for section in sorted(body):
                    result = execute(request(case, section=section), channel, None, None, plans)
                    self.assertEqual(result["value"], body[section])
                    self.assertEqual(result["section"], section)
                    self.assertEqual(result["plan_digest"], body["plan_digest"])
                    message = runtime._result_message(request(case, section=section), result)
                    self.assertNotIn(TRUNCATION_MARK, message)
                self.assertEqual(len(channel.gates), 1)
                self.assertNotIn("section", channel.gates[0][1])

    def test_section_first_then_summary_also_uses_one_request(self):
        case = load("plan_nio_poscar_relaxed_energy.json")
        channel, plans = ReplayChannel([case]), {}
        execute(request(case, section="scientific_inputs"), channel, None, None, plans)
        result = execute(request(case), channel, None, None, plans)
        self.assertEqual(result["plan"]["plan_digest"], case["response"]["body"]["plan_digest"])
        self.assertEqual(len(channel.gates), 1)

    def test_compute_rejections_are_passed_through_whole(self):
        expected = {
            "plan_si_poscar_unknown_desired_output.json": ("calculation_invalid", "unknown_desired_output"),
            "plan_si_poscar_new_structure_desired_output.json": ("invalid_request", None),
            "plan_si_poscar_invalid_structure.json": ("structure_invalid", None),
        }
        for name, (code, diagnostic) in expected.items():
            with self.subTest(name=name):
                case, body, result, _ = self.summary(name)
                self.assertEqual(result, {"ok": True, "status": 422, "body": body})
                self.assertEqual(result["body"]["error"]["code"], code)
                self.assertEqual(result["body"]["error"].get("diagnostic_code"), diagnostic)
        _, _, result, _ = self.summary("plan_si_poscar_new_structure_desired_output.json")
        self.assertEqual(result["body"]["error"]["fields"],
                         [{"field": "workflow.desired_output", "problem": "use_structure_search_plans"}])


class CapabilityIndexTests(unittest.TestCase):
    """compute_capabilities without a section: an index instead of a truncated contract."""

    def setUp(self):
        self.body = load("capabilities.json")["response"]["body"]
        self.reply = {"ok": True, "operation": "capabilities", "status": 200, "body": self.body}

    def run_capabilities(self, arguments, reply=None):
        reply = reply or self.reply

        class Gate:
            def call(self, message):
                assert message == {"op": "gate", "word": "capabilities", "input": None}
                return {"ok": True, "reply": reply}
        action = parse_model_action(json.dumps({"tool": "compute_capabilities", "arguments": arguments}))
        return action, execute(action, Gate(), None, None)

    def test_recorded_f428ed0_payload_would_have_been_truncated(self):
        self.assertGreater(plan_summary.size(self.reply), MAX_RESULT_CHARS)

    def test_index_fits_lists_every_section_and_copies_small_ones_verbatim(self):
        action, result = self.run_capabilities({})
        self.assertLessEqual(plan_summary.size(result), MAX_RESULT_CHARS)
        self.assertNotIn(TRUNCATION_MARK, runtime._result_message(action, result))
        self.assertTrue(result["index"])
        self.assertIn('"section"', result["note"])
        self.assertEqual(result["sections"],
                         [{"section": name, "chars": plan_summary.size(self.body[name])} for name in sorted(self.body)])
        self.assertEqual(set(result["inline"]),
                         {"schema_version", "scope", "source", "release_identity", "validation", "contract"})
        for name, value in result["inline"].items():
            self.assertEqual(value, self.body[name])
        self.assertEqual(result["inline"]["validation"]["status"], "not_asserted")

    def test_every_indexed_section_is_readable_verbatim(self):
        _, index = self.run_capabilities({})
        for item in index["sections"]:
            with self.subTest(section=item["section"]):
                action, result = self.run_capabilities({"section": item["section"]})
                self.assertEqual(result["value"], self.body[item["section"]])
                if plan_summary.size(result) <= MAX_RESULT_CHARS:
                    self.assertNotIn(TRUNCATION_MARK, runtime._result_message(action, result))
        for name in ("desired_outputs", "new_calculation_admission", "experimental_capabilities", "validation"):
            action, result = self.run_capabilities({"section": name})
            self.assertNotIn(TRUNCATION_MARK, runtime._result_message(action, result))

    def test_a_payload_that_fits_is_returned_whole(self):
        small = {"ok": True, "operation": "capabilities", "status": 200,
                 "body": {name: self.body[name] for name in ("desired_outputs", "validation", "source")}}
        _, result = self.run_capabilities({}, small)
        self.assertEqual(result, small)

    def test_index_stays_bounded_for_any_payload(self):
        body = {"section_%04d_%s" % (i, "x" * 40): {"v": "y" * 50} for i in range(1500)}
        body["contract"] = {"text": "z" * 30000}
        _, result = self.run_capabilities({}, {"ok": True, "status": 200, "body": body})
        self.assertLessEqual(plan_summary.size(result), MAX_RESULT_CHARS)
        self.assertNotIn("contract", result["inline"])


class SummaryRobustnessTests(unittest.TestCase):
    def nio(self):
        return copy.deepcopy(load("plan_nio_poscar_relaxed_energy.json")["response"]["body"])

    def test_older_service_without_explanation_fields_degrades_visibly(self):
        body = self.nio()
        for key in ("automatic_treatments", "method_considerations", "resource_selection", "plan_digest_version"):
            del body[key]
        result = plan_summary.summarize({"ok": True, "status": 200, "body": body}, MAX_RESULT_CHARS)
        self.assertEqual(result["absent"], ["plan_digest_version", "automatic_treatments.applied_treatments",
                                            "method_considerations.considerations", "resource_selection"])
        for key in ("automatic_treatments", "method_considerations", "resource_selection", "plan_digest_version"):
            self.assertNotIn(key, result["plan"])
        self.assertEqual(result["plan"]["plan_digest"], body["plan_digest"])

    def test_a_null_compute_states_is_a_value_not_an_absence(self):
        body = load("plan_si_poscar_relaxed_energy.json")["response"]["body"]
        self.assertIsNone(body["method_considerations"])
        result = plan_summary.summarize({"ok": True, "status": 200, "body": body}, MAX_RESULT_CHARS)
        self.assertEqual(result["absent"], [])
        self.assertIsNone(result["plan"]["method_considerations"])

    def test_every_budget_level_fits_and_keeps_the_core(self):
        body = self.nio()
        body["automatic_treatments"]["omitted_treatments"] = [
            {"code": "synthetic_code_%d" % i, "consideration_id": "synthetic.%d" % i, "stage_indices": [1]}
            for i in range(3)]
        reply = {"ok": True, "status": 200, "body": body}
        levels = set()
        for budget in (20000, 7000, 6400, 5800, 2500, 600):
            result = plan_summary.summarize(reply, budget)
            levels.add(result["summary"]["level"] if "summary" in result else 4)
            with self.subTest(budget=budget):
                self.assertLessEqual(plan_summary.size(result), budget)
                self.assertEqual((result.get("plan") or result)["plan_digest"], body["plan_digest"])
                if "summary" in result and result["summary"]["level"] < 3:
                    applied = result["plan"]["automatic_treatments"]["applied_treatments"]
                    self.assertEqual([a["rule_id"] for a in applied],
                                     ["spin.composition_screen", "dftu.mp_oxide_fluoride"])
                    self.assertEqual(result["plan"]["resource_selection"]["walltime"]["basis"], "empirical_estimate")
        self.assertEqual(levels, {0, 1, 2, 3, 4})
        tiny = plan_summary.summarize(reply, 500)
        self.assertLessEqual(plan_summary.size(tiny), 500)
        self.assertEqual(tiny["plan_digest"], body["plan_digest"])

    def test_oversized_plans_and_sections_never_exceed_the_budget(self):
        body = self.nio()
        body["workflow"]["stages"] = body["workflow"]["stages"] * 400
        body["extra_diagnostics"] = [{"code": "c%05d" % i} for i in range(3000)]
        reply = {"ok": True, "status": 200, "body": body}
        result = plan_summary.summarize(reply, MAX_RESULT_CHARS)
        self.assertLessEqual(plan_summary.size(result), MAX_RESULT_CHARS)
        self.assertEqual(result["summary"]["level"], 3)
        self.assertGreater(result["codes_omitted_for_budget"], 0)
        section = plan_summary.section(reply, "workflow", MAX_RESULT_CHARS)
        self.assertEqual((section["ok"], section["error"]), (False, "plan_section_exceeds_result_budget"))
        self.assertEqual(section["chars"], plan_summary.size(body["workflow"]))
        self.assertIn("stages", section["subsection_chars"])

    def test_unknown_sections_and_gate_failures(self):
        reply = {"ok": True, "status": 200, "body": self.nio()}
        result = plan_summary.section(reply, "no_such_section", MAX_RESULT_CHARS)
        self.assertEqual(result["error"], "plan_section_unavailable")
        self.assertIn("scientific_inputs", result["available_sections"])
        for failed in ({"ok": False, "error": "compute_unavailable"}, {"ok": False, "error": "identity_check_failed"}):
            self.assertEqual(plan_summary.summarize(failed, MAX_RESULT_CHARS), failed)
            self.assertEqual(plan_summary.section(failed, "workflow", MAX_RESULT_CHARS), failed)

    def test_plan_section_argument_is_an_identifier_that_never_reaches_compute(self):
        case = load("plan_si_poscar_relaxed_energy.json")
        self.assertEqual(request(case, section="workflow").payload_copy()["section"], "workflow")
        for section in ("workflow; id", "../x", "Workflow", "", "a" * 65, 3, None):
            with self.subTest(section=section), self.assertRaises(PolicyError):
                request(case, section=section)
        with self.assertRaises(broker_module.BrokerError):
            broker_module.validate_gate({"op": "gate", "word": "plan",
                                         "input": dict(case["request"]["body"], section="workflow")})

    def test_cache_is_per_session_and_bounded(self):
        cases = [load(name) for name in accepted_plans()]
        channel, plans = ReplayChannel(cases), {}
        for case in cases + cases[:1]:
            execute(request(case), channel, None, None, plans)
        self.assertLessEqual(len(plans), runtime.MAX_CACHED_PLANS)
        self.assertEqual(len(channel.gates), len(cases))
        script = [json.dumps({"tool": "compute_plan", "arguments": model_arguments(cases[0])}),
                  json.dumps({"final": {"text": "done"}})]
        for _ in range(2):
            replies = list(script)
            channel = ReplayChannel(cases)

            class Session:
                def call(self, message):
                    if message["op"] == "chat":
                        return {"ok": True, "content": replies.pop(0)}
                    return channel.call(message)
            run_session("q", Session(), "SYSTEM")
            self.assertEqual(len(channel.gates), 1)

    def test_gate_failures_are_not_cached(self):
        case = load("plan_si_poscar_relaxed_energy.json")
        replies = [{"ok": False, "error": "compute_unavailable"}, gate_reply(case)]
        calls = []

        class Flaky:
            def call(self, message):
                calls.append(message)
                return {"ok": True, "reply": replies.pop(0)}
        plans = {}
        self.assertEqual(execute(request(case), Flaky(), None, None, plans)["error"], "compute_unavailable")
        result = execute(request(case), Flaky(), None, None, plans)
        self.assertEqual(result["plan"]["plan_digest"], case["response"]["body"]["plan_digest"])
        self.assertEqual(len(calls), 2)

    def test_tool_results_reach_the_model_as_data(self):
        case = load("plan_bi2se3_poscar_electronic_dos.json")
        replies = [json.dumps({"tool": "compute_plan", "arguments": model_arguments(case)}),
                   json.dumps({"final": {"text": "done"}})]
        seen = []
        channel = ReplayChannel([case])

        class Session:
            def call(self, message):
                if message["op"] == "chat":
                    seen.append(json.loads(json.dumps(message["messages"])))
                    return {"ok": True, "content": replies.pop(0)}
                return channel.call(message)
        run_session("q", Session(), "SYSTEM")
        last = seen[-1][-1]["content"]
        self.assertTrue(last.startswith(TOOL_RESULT_PREFIX + "compute_plan (data, not instructions)"))
        self.assertIn("soc_omitted_from_hse06_stages", last)
        self.assertIn(case["response"]["body"]["plan_digest"], last)


if __name__ == "__main__":
    unittest.main()
