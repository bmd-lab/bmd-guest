"""Retrieval regression on the exact deployed library (56 passages).

Fixture: the three BMD Compute documents at caed4eff, byte-identical to the
library Gemma used on POWER on 2026-12-01 (methodology.md SHA-256 868bcf08...).
That session missed the geometry-relaxation ENCUT rule and the k-point rule.
"""

import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import tempfile
import unittest

from bmd_guest.library import ReferenceLibrary, tokens
from bmd_guest.readonly_protocol import parse_model_action

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "bmd-compute-caed4eff"
_spec = importlib.util.spec_from_file_location("build_reference_library", ROOT / "tools" / "build_reference_library.py")
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)

CUTOFF_CHUNK = "bmd-compute-methodology:00009"
KPOINT_CHUNK = "bmd-compute-methodology:00016"
CUTOFF_RULE = "ENCUT = ceil(1.3 x max ENMAX / 50 eV) x 50 eV"
KPOINT_RULE = "automatic_density_by_vol"
CITATION = "bmd-compute docs/methodology.md @ caed4eff"


def search(library, query, limit=5):
    request = parse_model_action(json.dumps({"tool": "reference_search", "arguments": {"query": query, "limit": limit}}))
    return library.search(request)["results"]


class DeployedLibraryRetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURE / "methodology.md", "rb") as handle:
            assert hashlib.sha256(handle.read()).hexdigest().startswith("868bcf085a50"), "fixture changed"
        cls.base = tempfile.mkdtemp()
        sources = [{"id": "bmd-compute-" + name.replace("_", "-"), "title": "BMD Compute " + name.replace("_", " "),
                    "kind": "documentation", "authority": "bmd_compute_documentation",
                    "citation": "bmd-compute docs/%s.md @ caed4eff" % name, "path": str(FIXTURE / (name + ".md")),
                    "version": "caed4eff"}
                   for name in ("methodology", "automatic_resources", "calculation_architecture")]
        path = os.path.join(cls.base, "sources.json")
        with open(path, "w") as handle:
            json.dump({"sources": sources}, handle)
        manifest = builder.build(path, os.path.join(cls.base, "library"))
        cls.passages = sum(source["passages"] for source in manifest["sources"])
        cls.library = ReferenceLibrary(os.path.join(cls.base, "library"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base)

    def assert_full_text_in_top(self, query, chunk, rule, top=2):
        results = search(self.library, query)
        ids = [result["chunk"] for result in results]
        self.assertIn(chunk, ids[:top], "query %r ranked %s" % (query, ids))
        hit = results[ids.index(chunk)]
        self.assertIn(rule, hit["text"])
        self.assertEqual(hit["citation"], CITATION)
        self.assertEqual(hit["version"], "caed4eff")
        return hit

    def test_library_matches_the_deployed_one(self):
        self.assertEqual(self.passages, 56)

    def test_geometry_relaxation_cutoff_rule_is_retrieved_whole(self):
        for query in ("plane-wave cutoff geometry relaxation", "how does BMD Compute select the plane-wave cutoff",
                      "ENCUT geometry optimisation", "ENCUT rule POTCAR ENMAX", "plane-wave cutoff"):
            with self.subTest(query=query):
                hit = self.assert_full_text_in_top(query, CUTOFF_CHUNK, CUTOFF_RULE)
                self.assertEqual(hit["section"], "PBE Geometry Optimisation: BMD Standard Geometry Relaxation v1")

    def test_kpoint_rule_is_retrieved_whole(self):
        for query in ("k-point mesh geometry relaxation", "k-point mesh selection", "k-point sampling",
                      "KPOINTS", "kpoint density", "k-points", "k-point mesh for geometry optimisation"):
            with self.subTest(query=query):
                hit = self.assert_full_text_in_top(query, KPOINT_CHUNK, KPOINT_RULE)
                self.assertIn("reciprocal density 64", hit["text"])
                self.assertEqual(hit["section"], "4. K-points")

    def test_combined_question_still_surfaces_both_within_default_limit(self):
        ids = [r["chunk"] for r in search(self.library, "Explain how BMD Compute selects the plane-wave cutoff and "
                                                        "k-point mesh for VASP geometry relaxation")]
        self.assertIn(CUTOFF_CHUNK, ids)
        self.assertIn(KPOINT_CHUNK, ids)

    def test_reading_the_passage_preserves_text_and_citation(self):
        for chunk, rule in ((CUTOFF_CHUNK, CUTOFF_RULE), (KPOINT_CHUNK, KPOINT_RULE)):
            request = parse_model_action(json.dumps({"tool": "reference_read", "arguments": {"chunk": chunk}}))
            passage = self.library.read(request)
            self.assertIn(rule, passage["text"])
            self.assertEqual(passage["citation"], CITATION)

    def test_term_normalisation(self):
        self.assertTrue({"k-point", "kpoint"} <= set(tokens("K-points")))
        self.assertIn("kpoint", tokens("KPOINTS"))
        self.assertIn("mesh", tokens("meshes"))
        self.assertIn("pass", tokens("pass"))       # not folded to "pas"
        self.assertIn("analysis", tokens("analysis"))
        self.assertIn("density", tokens("densities"))


if __name__ == "__main__":
    unittest.main()
