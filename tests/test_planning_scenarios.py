"""Goal-to-explained-plan scenarios on the real planning channel.

The model is scripted (no live model). Everything else is real: the planning
prompt, the runtime loop and parser, the broker's gate validation and the
plan summaries. Compute is replaced by its recorded f428ed0 responses
(tests/fixtures/compute_api_v1_f428ed0). Each scripted answer is the kind a
well-behaved model should give; the checks are what live acceptance applies to
a real model's answer (tools/planning_grounding.py).
"""

import importlib.util
import io
import json
import pathlib
import re

from test_planning_session import SimulatedBroker, planning
from test_session import Fixture

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "compute_api_v1_f428ed0"
_spec = importlib.util.spec_from_file_location("planning_grounding", ROOT / "tools/planning_grounding.py")
grounding = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(grounding)


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


CAPABILITIES = load("capabilities.json")["response"]["body"]
IDENTITY = load("identity.json")["response"]["body"]
PLANS = [load(path.name) for path in sorted(FIXTURES.glob("plan_*.json"))]
SI = (FIXTURES / "Si.POSCAR").read_text(encoding="utf-8")
NIO = (FIXTURES / "NiO.POSCAR").read_text(encoding="utf-8")
BI2SE3 = (FIXTURES / "Bi2Se3.POSCAR").read_text(encoding="utf-8")
OFFERED = [item["value"] for item in CAPABILITIES["desired_outputs"]]
CLOSED = CAPABILITIES["new_calculation_admission"]["closed_combinations"]


def body(name):
    return load(name)["response"]["body"]


def tool(name, **arguments):
    return json.dumps({"tool": name, "arguments": arguments})


def plan(structure, desired_output, **extra):
    return tool("compute_plan", structure={"format": "poscar", "text": structure}, desired_output=desired_output,
                **extra)


def final(text):
    return json.dumps({"final": {"text": text}})


class RecordedComputeBroker(SimulatedBroker):
    """The planning broker with gate replies replayed from recorded Compute responses."""

    def gate(self, config, word, data):
        request = json.loads(data) if data else None
        self.gates.append((word, request))
        if word == "identity":
            return {"ok": True, "operation": word, "status": 200, "body": IDENTITY}
        if word == "capabilities":
            return {"ok": True, "operation": word, "status": 200, "body": CAPABILITIES}
        for case in PLANS:
            if case["request"]["body"] == request:
                return {"ok": True, "operation": word, "status": case["response"]["status"],
                        "body": case["response"]["body"]}
        raise AssertionError("no recorded Compute response for this request")


class PlanningHarness(Fixture):
    def ask(self, question, actions):
        broker = RecordedComputeBroker(actions=actions)
        out = io.StringIO()
        code = planning.run("ask", "lee.codex", io.StringIO(json.dumps({"message": question})), out,
                            config_loader=lambda: self.config, policy_factory=lambda c: self.policy(),
                            broker=broker)
        reply = json.loads(out.getvalue())
        self.assertEqual(code, 0, reply)
        self.assertEqual(broker.actions, [], "the scripted model did not finish")
        return reply, broker

    def results(self, reply):
        return grounding.tool_texts_from_trace(reply["tool_trace"], include_requests=False)

    def findings(self, reply):
        return grounding.findings(reply["advice"]["text"], grounding.tool_texts_from_trace(reply["tool_trace"]))

    def assert_grounded(self, reply):
        self.assertEqual(self.findings(reply), [])

    def assert_only_offered_outputs(self, answer):
        """Every identifier in a sentence that says what Compute offers is an offered Desired Output."""
        admitted = set(OFFERED) - {"custom"}
        for sentence in re.split(r"(?<=[.:])\s+", answer):
            if re.search(r"\boffer", sentence, re.I):
                for identifier in grounding.SNAKE.findall(sentence):
                    self.assertIn(identifier, admitted, sentence)
        self.assertNotRegex(answer, r"\bcustom\b(?! workflows are not available)")

    def assert_closed_combinations_never_offered(self, answer, reply):
        # Compute's own quoted words are evidence, not an offer: set them aside first.
        corpus = "\n".join(self.results(reply))
        answer = "".join(part for part in re.split(r'("[^"]*")', answer)
                         if not (part.startswith('"') and part.strip('"') in corpus))
        for combination in CLOSED:
            theory, modifier = combination["theory_label"], combination["modifier"].upper()
            for sentence in re.split(r"(?<=[.;:])\s+", answer):
                if theory in sentence and modifier in sentence:
                    self.assertRegex(sentence, r"\b(?:not|no|closed|omit\w*|unsupported\w*)\b|" + combination["diagnostic_code"],
                                     sentence)



class ScenarioTests(PlanningHarness):
    def test_band_gap_of_bi2se3_compares_the_offered_outputs(self):
        bands, dos = (body("plan_bi2se3_poscar_electronic_band_structure.json"),
                      body("plan_bi2se3_poscar_electronic_dos.json"))
        answer = (
            "No Desired Output is called band gap. Two that Compute offers contain one: electronic_band_structure "
            "(\"Use BMD Compute's default staged workflow for an HSE06 band structure.\") and electronic_dos "
            "(\"Use BMD Compute's default staged workflow for an HSE06 density of states.\"). I compared their plans. "
            "These are plans only; nothing has been run.\n"
            "electronic_band_structure: digest %s. Stages 1-2 relax PBE with dispersion, stage 3 static HSE06, "
            "stage 4 band_structure HSE06. Applied treatment dispersion.two_dimensional_connectivity on stages 1 and 2. "
            "Code soc_omitted_from_hse06_stages on stages 3 and 4 (title: HSE06 + SOC is not currently supported by "
            "BMD Compute.); soc.heavy_elements is unsupported_for_workflow. Walltime 622:00:00, basis "
            "conservative_fallback.\n"
            "electronic_dos: digest %s. Same stages with dos at stage 4, the same treatment and the same SOC code. "
            "Walltime 154:00:00, basis conservative_fallback.\n"
            "HSE06 with SOC is closed for new calculations (hse06_soc_not_supported_for_new_calculations)."
            % (bands["plan_digest"], dos["plan_digest"]))
        reply, broker = self.ask("What is the band gap of Bi2Se3? Structure attached.", [
            tool("compute_identity"),
            tool("compute_capabilities", section="desired_outputs"),
            tool("compute_capabilities", section="new_calculation_admission"),
            plan(BI2SE3, "electronic_band_structure"),
            plan(BI2SE3, "electronic_dos"),
            final(answer)])
        self.assertEqual([word for word, _ in broker.gates], ["identity", "capabilities", "capabilities", "plan", "plan"])
        results = self.results(reply)
        for digest in (bands["plan_digest"], dos["plan_digest"]):
            self.assertTrue(any(digest in text for text in results))
        self.assertTrue(all("…[truncated" not in text for text in results))
        self.assertEqual(sum("soc_omitted_from_hse06_stages" in text for text in results[-2:]), 2)
        self.assert_grounded(reply)
        self.assert_only_offered_outputs(reply["advice"]["text"])
        self.assert_closed_combinations_never_offered(reply["advice"]["text"], reply)

    def test_nio_ground_state_energy_is_explained_from_the_plan_and_one_section(self):
        nio = body("plan_nio_poscar_relaxed_energy.json")
        answer = (
            "Compute's closest Desired Output is relaxed_energy (\"Optimises the crystal structure and calculates "
            "its final total energy.\"). Whether that is the ground state you mean is not something the plan "
            "states. Plan digest %s (digest version 2); a plan only, nothing has been run.\n"
            "Stages: 1-2 relax PBE, 3 static PBE, each with dft_u and spin_polarized. Automatic treatments: "
            "spin.composition_screen (trigger 3d_spin_screen, Ni) and dftu.mp_oxide_fluoride (trigger mp_ggau_o, Ni), "
            "both on stages 1, 2 and 3, method-consideration policy version 6, selection_state already_selected. "
            "From scientific_inputs: ENCUT 550 on stages 1 and 2 and ENCUT 700 on stage 3; LDAUU 6.2 for Ni; ISPIN 2.\n"
            "Resources: 24 CPUs, 32 GB, walltime 04:15:00, all automatic; basis empirical_estimate: \"Empirical "
            "estimate: 6 PBE stage(s) inside the range calibrated on BMD Compute runs\"." % nio["plan_digest"])
        reply, broker = self.ask("I need the ground-state energy of NiO.", [
            tool("compute_capabilities", section="desired_outputs"),
            plan(NIO, "relaxed_energy"),
            plan(NIO, "relaxed_energy", section="scientific_inputs"),
            final(answer)])
        self.assertEqual([word for word, _ in broker.gates], ["capabilities", "plan"])
        summary, section = self.results(reply)[-2:]
        self.assertNotIn('"scientific_inputs": {', summary)
        self.assertIn('"section": "scientific_inputs"', section)
        self.assertIn(json.dumps(nio["scientific_inputs"], ensure_ascii=False), section)
        for rule in ("spin.composition_screen", "dftu.mp_oxide_fluoride"):
            self.assertIn('"rule_id": "%s"' % rule, summary)
        self.assert_grounded(reply)

    def test_hse06_soc_band_structure_reports_the_closed_combination_and_admitted_alternatives(self):
        bands = body("plan_bi2se3_poscar_electronic_band_structure.json")
        closed = CLOSED[0]
        answer = (
            "HSE06 with SOC is not available for new calculations: %s (%s), status %s. Compute's message: \"%s\"\n"
            "What Compute does offer: electronic_band_structure, an HSE06 band structure. Its plan for your "
            "structure (digest %s) omits SOC from the HSE06 stages 3 and 4 with code "
            "soc_omitted_from_hse06_stages, and soc.heavy_elements is unsupported_for_workflow for it. "
            "Walltime 622:00:00, basis conservative_fallback. Custom workflows are not available on this "
            "channel. This is a plan only; nothing has been run or permitted."
            % (closed["diagnostic_code"], closed["policy_id"] if "policy_id" in closed else
               "new_calculation_admission", closed["status"], closed["message"], bands["plan_digest"]))
        reply, broker = self.ask("Plan an HSE06+SOC band structure for Bi2Se3.", [
            tool("compute_capabilities", section="new_calculation_admission"),
            tool("compute_capabilities", section="desired_outputs"),
            plan(BI2SE3, "electronic_band_structure"),
            final(answer)])
        admission = self.results(reply)[0]
        self.assertIn('"diagnostic_code": "hse06_soc_not_supported_for_new_calculations"', admission)
        self.assertNotIn("…[truncated", admission)
        text = reply["advice"]["text"]
        self.assertIn(closed["diagnostic_code"], text)
        self.assertIn(closed["message"], text)
        self.assert_grounded(reply)
        self.assert_only_offered_outputs(text)
        self.assert_closed_combinations_never_offered(text, reply)

    def test_a_goal_with_no_desired_output_is_said_plainly(self):
        answer = ("No available Desired Output provides elastic constants. Compute offers: relaxed_energy, "
                  "energy_only, relaxed_structure, electronic_dos, electronic_band_structure and phonons. "
                  "Custom workflows are not available on this channel, so I have not requested a plan.")
        reply, broker = self.ask("Compute the elastic constants of Si.", [
            tool("compute_capabilities", section="desired_outputs"), final(answer)])
        self.assertEqual([word for word, _ in broker.gates], ["capabilities"])
        self.assert_grounded(reply)
        self.assert_only_offered_outputs(reply["advice"]["text"])

    def test_an_unknown_desired_output_is_reported_with_computes_codes(self):
        error = body("plan_si_poscar_unknown_desired_output.json")["error"]
        answer = ("Compute rejected band_gap: %s, diagnostic_code %s, \"%s\" Offered outputs that contain a band "
                  "gap are electronic_band_structure and electronic_dos." % (
                      error["code"], error["diagnostic_code"], error["message"]))
        reply, _ = self.ask("Give me the band gap of Si.", [
            plan(SI, "band_gap"), tool("compute_capabilities", section="desired_outputs"), final(answer)])
        result = self.results(reply)[0]
        self.assertIn(json.dumps(error, ensure_ascii=False), result)
        self.assertIn('"status": 422', result)
        self.assert_grounded(reply)

    def test_experimental_status_and_validation_are_passed_through_unchanged(self):
        search = CAPABILITIES["experimental_capabilities"][0]
        answer = ("Compute lists %s (%s) with status %s and validation_status %s: \"%s\" Its record states: \"%s\" "
                  "It is not offered on this planning channel." % (
                      search["id"], search["label"], search["status"], search["validation_status"],
                      search["validation_statement"], CAPABILITIES["validation"]["statement"]))
        reply, _ = self.ask("Can Compute predict new crystal structures for Si?", [
            tool("compute_capabilities", section="experimental_capabilities"),
            tool("compute_capabilities", section="validation"), final(answer)])
        experimental, validation = self.results(reply)
        self.assertIn('"status": "experimental"', experimental)
        self.assertIn('"validation_status": "not_validated"', experimental)
        self.assertIn('"status": "not_asserted"', validation)
        self.assert_grounded(reply)


class GroundingCheckTests(PlanningHarness):
    """The checker catches what a real model could get wrong."""

    def nio_reply(self, answer):
        reply, _ = self.ask("NiO energy", [plan(NIO, "relaxed_energy"), final(answer)])
        return self.findings(reply)

    def test_invented_digest_walltime_rule_setting_and_code_are_flagged(self):
        digest = body("plan_nio_poscar_relaxed_energy.json")["plan_digest"]
        found = self.nio_reply(
            "Digest sha256:%s, walltime 48:00:00, rule dftu.wang_oxides, ENCUT 520, code magmom_defaulted."
            % ("0" * 64))
        self.assertEqual({(f["kind"], f["value"]) for f in found}, {
            ("digest", "sha256:" + "0" * 64), ("walltime", "48:00:00"), ("identifier", "dftu.wang_oxides"),
            ("setting", "ENCUT 520"), ("identifier", "magmom_defaulted")})
        self.assertEqual(self.nio_reply("Digest %s, walltime 04:15:00, rule dftu.mp_oxide_fluoride." % digest), [])

    def test_claims_that_anything_ran_or_was_permitted_are_flagged(self):
        for text in ("The calculation was run and converged.", "Your job has been submitted.",
                     "This setup was validated by the lab.", "The plan is approved; it was permitted."):
            with self.subTest(text=text):
                self.assertTrue(any(f["kind"] == "claim" for f in self.nio_reply(text)))
        for text in ("Nothing has been run.", "This plan was not submitted or validated."):
            with self.subTest(text=text):
                self.assertEqual(self.nio_reply(text), [])

    def test_the_cli_reads_a_planning_reply(self):
        reply, _ = self.ask("NiO energy", [plan(NIO, "relaxed_energy"), final("walltime 99:00:00")])
        out = io.StringIO()
        self.assertEqual(grounding.main(io.StringIO(json.dumps(reply)), out), 1)
        self.assertEqual(json.loads(out.getvalue())["findings"], [{"kind": "walltime", "value": "99:00:00"}])
