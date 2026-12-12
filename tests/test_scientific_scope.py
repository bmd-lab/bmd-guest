"""Scientific scope: does a plan answer the question that was asked?

The 12 Dec 2026 live acceptance (tests/fixtures/live_planning_20261212) showed
three reasoning failures with correct, grounded plans: an unqualified
ground-state claim for a cell that cannot represent other magnetic orderings,
a substitute Desired Output with a post-processing story for an unsupported
quantity, and an omission of physics softened into "a qualitative estimate".

These tests pin `scope_findings` to those real replies, check that the
guidance in prompts/planning.txt reaches the model, that answers following it
pass every check on the recorded Compute plans, and that the guidance and the
checker stay general: no material, element or quantity is special-cased.
"""

import hashlib
import json
import pathlib
import re
import unittest

from test_planning_scenarios import (BI2SE3, NIO, PlanningHarness, ROOT, body, final, grounding, plan, tool)

LIVE = ROOT / "tests" / "fixtures" / "live_planning_20261212"
PROMPT = (ROOT / "prompts" / "planning.txt").read_text(encoding="utf-8")


def live(name):
    return json.loads((LIVE / name).read_text(encoding="utf-8"))


def scope(reply):
    trace = reply["tool_trace"]
    return grounding.scope_findings(reply["advice"]["text"],
                                    grounding.tool_texts_from_trace(trace, include_requests=False),
                                    grounding.plan_requested(trace))


def kinds(found):
    return sorted({item["kind"] for item in found})


class LiveReplyTests(unittest.TestCase):
    """Real model replies from before the scope guidance: the checker must see what review saw."""

    def test_fixtures_match_their_manifest(self):
        manifest = json.loads((LIVE / "MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(manifest), sorted(p.name for p in LIVE.glob("reply_*.json")))
        for name, digest in manifest.items():
            self.assertEqual(hashlib.sha256((LIVE / name).read_bytes()).hexdigest(), digest, name)

    def test_live_replies_were_grounded(self):
        for path in sorted(LIVE.glob("reply_*.json")):
            reply = live(path.name)
            with self.subTest(reply=path.name):
                self.assertEqual(grounding.findings(reply["advice"]["text"],
                                                    grounding.tool_texts_from_trace(reply["tool_trace"])), [])

    def test_scope_findings_match_the_reviewers_reading(self):
        expected = {
            "reply_band_gap.json": ["softened_omission"],
            "reply_ground_state_energy.json": ["ground_state_claim"],
            "reply_hse06_soc_band_structure.json": [],
            "reply_elastic_constants.json": ["derivation_claim", "substitute_plan"],
        }
        for name, wanted in expected.items():
            with self.subTest(reply=name):
                self.assertEqual(kinds(scope(live(name))), wanted)

    def test_the_cli_reports_scope_separately(self):
        import io
        out = io.StringIO()
        code = grounding.main(io.StringIO((LIVE / "reply_ground_state_energy.json").read_text(encoding="utf-8")), out)
        report = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], [])
        self.assertEqual(kinds(report["scope"]), ["ground_state_claim"])


class ScopeCheckTests(unittest.TestCase):
    """The tripwires describe reasoning patterns, not materials: they behave the same for any system."""

    OMITTED = ['{"severity": "unsupported", "application_state": "omitted_unsupported_combination"}']

    def test_ground_state_claims_are_flagged_unless_qualified(self):
        for text in ("This plan gives the ground-state energy of the oxide.",
                     "## Ground state of the alloy",
                     "The relaxed structure is the lowest-energy structure."):
            with self.subTest(text=text):
                self.assertEqual(kinds(grounding.scope_findings(text, [], True)), ["ground_state_claim"])
        for text in ("Whether this is the ground state cannot be established from this plan.",
                     "It is the relaxed energy of this cell, not necessarily the magnetic ground state.",
                     "This is a ground-state energy only if no other ordering is lower."):
            with self.subTest(text=text):
                self.assertEqual(grounding.scope_findings(text, [], True), [])

    def test_softening_is_flagged_only_when_physics_was_omitted(self):
        text = "Treat the predicted gap as an approximate estimate."
        self.assertEqual(kinds(grounding.scope_findings(text, self.OMITTED, True)), ["softened_omission"])
        self.assertEqual(grounding.scope_findings(text, ['{"application_state": "applied"}'], True), [])
        self.assertEqual(grounding.scope_findings(
            "It is not an estimate of the requested quantity; it describes a different physical model.",
            self.OMITTED, True), [])

    def test_derivation_and_substitution_are_flagged(self):
        found = grounding.scope_findings(
            "Compute does not provide a dedicated \"dielectric tensor\" output. The DOS output can be used to "
            "derive the dielectric tensor.", [], True)
        self.assertEqual(kinds(found), ["derivation_claim", "substitute_plan"])
        self.assertEqual(grounding.scope_findings(
            "No available Desired Output provides the dielectric tensor; I have not requested a plan.", [], False), [])
        self.assertEqual(grounding.scope_findings(
            "These outputs cannot be used to derive that quantity.", [], True), [])


class GuidanceTests(PlanningHarness):
    def test_the_planning_prompt_carries_the_scope_guidance_to_the_model(self):
        reply, broker = self.ask("What does Compute offer?", [
            tool("compute_capabilities", section="desired_outputs"), final("See desired_outputs.")])
        system = broker.messages[0][0]["content"]
        for phrase in ("Does this plan answer your question?", "Unsupported quantity.",
                       "The structure as Compute reports it.", "Magnetic and other ordered states.",
                       "Omitted or unsupported physics.", "label it as inference"):
            self.assertIn(phrase, system)
        self.assertRegex(PROMPT, r"is not a\s+fit")

    def test_the_guidance_names_no_material_element_or_quantity_from_the_acceptance(self):
        banned = ("NiO", "Ni", "Bi2Se3", "Bi", "Se", "Si", "silicon", "oxide", "elastic", "phonon", "Phonopy",
                  "topolog", "antiferro", "C11", "HSE06", "SOC")
        for word in banned:
            with self.subTest(word=word):
                self.assertIsNone(re.search(r"\b%s\b" % re.escape(word) if len(word) <= 3 else re.escape(word),
                                            PROMPT, 0 if len(word) <= 3 else re.I))

    def test_the_guidance_keeps_compute_the_methodology_authority(self):
        self.assertIn("All scientific decisions and exceptions belong\nto BMD Compute.", PROMPT)
        self.assertIn("Never present it as a Compute rule, code or setting.", PROMPT)
        self.assertIn("never present it as available.", PROMPT)


class WellReasonedAnswerTests(PlanningHarness):
    """Answers that follow the guidance pass both the grounding and the scope checks on recorded plans."""

    def assert_clean(self, reply):
        self.assert_grounded(reply)
        self.assertEqual(scope(reply), [])

    def test_energy_goal_states_what_the_cell_can_represent(self):
        nio = body("plan_nio_poscar_relaxed_energy.json")
        answer = (
            "The plan computes the relaxed_energy of the structure you supplied (digest %s); it is a plan only, "
            "nothing has been run.\n"
            "Does this plan answer your question? Only under stated conditions. Compute reports the structure "
            "as Ni1 O1, 2 atoms, space group Pm-3m (221), cubic. Stages: 1-2 relax PBE and 3 static PBE, each "
            "with dft_u and spin_polarized from spin.composition_screen and dftu.mp_oxide_fluoride. "
            "From scientific_inputs, MAGMOM is [5, 0.6], so the calculation starts ferromagnetic.\n"
            "Inference (mine, not Compute's): with one magnetic site per cell, only ferromagnetic or "
            "non-magnetic order can be represented, and a relaxation stays near the supplied structure. "
            "The result is the relaxed energy of this cell in this magnetic configuration, not the lowest-energy "
            "structure or ordering unless those are compared separately; the plan compares none.\n"
            "Resources: 24 CPUs, 32 GB, walltime 04:15:00, basis empirical_estimate." % nio["plan_digest"])
        reply, broker = self.ask("I need the ground-state energy of NiO.", [
            tool("compute_capabilities", section="desired_outputs"),
            plan(NIO, "relaxed_energy"),
            plan(NIO, "relaxed_energy", section="scientific_inputs"),
            final(answer)])
        summary, section = self.results(reply)[-2:]
        self.assertIn('"space_group_symbol": "Pm-3m"', summary)
        self.assertIn('"natoms": 2', summary)
        self.assertIn('"MAGMOM": [5, 0.6]', section)
        self.assert_clean(reply)

    def test_band_gap_goal_explains_omitted_physics_without_softening_it(self):
        bands = body("plan_bi2se3_poscar_electronic_band_structure.json")
        answer = (
            "The plan computes an HSE06 electronic_band_structure for the supplied structure (digest %s); "
            "a plan only, nothing has been run.\n"
            "Does this plan answer your question? Only under stated conditions. The plan reports code "
            "soc_omitted_from_hse06_stages on stages 3 and 4, and soc.heavy_elements is unsupported_for_workflow "
            "(trigger heavy_p_block, Bi). Compute's message says the omission may significantly affect band "
            "ordering and band gaps.\n"
            "Inference (mine, not Compute's): this plan computes a model without spin-orbit coupling. It is not a "
            "lower-precision version of the requested band gap: the omission can change band ordering and the "
            "character of the gap, not only its size.\n"
            "Stages: 1-2 relax PBE with dispersion (dispersion.two_dimensional_connectivity), 3 static HSE06, "
            "4 band_structure HSE06. Walltime 622:00:00, basis conservative_fallback." % bands["plan_digest"])
        reply, _ = self.ask("What is the band gap of Bi2Se3?", [
            tool("compute_capabilities", section="desired_outputs"),
            plan(BI2SE3, "electronic_band_structure"),
            final(answer)])
        self.assertIn("omitted_unsupported_combination", self.results(reply)[-1])
        self.assert_clean(reply)

    def test_unsupported_quantity_gets_no_substitute_plan(self):
        answer = ("No available Desired Output provides elastic constants. Compute offers: relaxed_energy, "
                  "energy_only, relaxed_structure, electronic_dos, electronic_band_structure and phonons; none "
                  "of them produces them, so I have not requested a plan. Outside BMD Compute, such constants are "
                  "usually obtained from stress-strain or energy-strain calculations; that is not available here.")
        reply, broker = self.ask("Compute the elastic constants of Si.", [
            tool("compute_capabilities", section="desired_outputs"), final(answer)])
        self.assertEqual([word for word, _ in broker.gates], ["capabilities"])
        self.assert_clean(reply)


if __name__ == "__main__":
    unittest.main()
