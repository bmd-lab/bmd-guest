# Scientific reference library

BMD Guest searches and reads a curated, versioned library through two read-only
tools, `reference_search` and `reference_read`. Every result carries a
citation and a page (PDF) or section (Markdown/HTML), so answers can be
checked against the original.

## Build (operator)

1. Copy `library/sources.example.json` and list the sources: id, title, kind,
   authority, citation, path, plus an optional url, version and
   licence note. Use one `authority` per source:
   - `bmd_policy`: files from a verified `bmd-policy` checkout at the
     pinned version. For citation in conversation only; the participant's own
     verified copy stays authoritative.
   - `bmd_compute_documentation`: the docs from the **deployed** Compute
     commit. Explanatory only; binding values still come from
     `compute_capabilities` and `compute_plan`.
   - `external_reference`: the VASP manual or wiki and software docs.
   - `literature`: textbooks and papers.
   - `group_notes`: reviewed lab notes.
2. Build into a new, dated directory. Libraries are never overwritten:
   `python3 tools/build_reference_library.py --sources sources.json --out /bmd/bmdguest/library/2026-12-01`
3. Bind that directory read-only into the sandbox, add it to
   `IsolationRequirements.evidence_roots`, and configure the runtime with its
   path. Roll back by pointing the runtime at the previous dated directory.

PDFs use `pdftotext` (poppler), with `pypdf` as a fallback. Scanned PDFs
without a text layer produce no passages and the build stops. Those need OCR
first. HTML navigation, scripts and styles are dropped. The manifest records
the SHA-256 of every original file.

## What to include first

The 2026-11-26 consultation suggested a small pilot. Start with the Compute
docs at the deployed commit, the VASP wiki pages for the INCAR tags the group
uses, and a few core textbooks or reviews that the lab has a licence to hold.
Then measure on a few dozen representative questions and resolved-job cases:
correctness, citation accuracy (does the page support the claim?), retrieval
coverage, abstention when evidence is missing, and latency. Add semantic
retrieval or reranking only if that evaluation shows plain BM25 missing
relevant passages.

## Retrieval behaviour

Search is BM25 over passages, with three refinements added after a POWER
session missed two documented rules (2026-12-01; regression tests in
`tests/test_retrieval_regression.py`, on the exact deployed library):

- **Term normalisation.** Simple plurals fold (`k-points` → `k-point`,
  `meshes` → `mesh`), and hyphenated terms also match their joined form
  (`KPOINTS` meets `k-points`). There is no other stemming.
- **Headings count three times.** A passage's heading names its topic, so
  `4. K-points` now outranks passages that only mention k-points.
- **The best two results come back as full text,** not snippets. Before
  this, the passage with the ENCUT rule ranked first, but its snippet showed
  the passage's opening paragraph and the model never read the rule. Later
  results are snippets of the best-matching window.

Tool-loop behaviour: the prompt asks for one search per sub-topic and a
re-search before claiming absence. If a final answer still says something is
undocumented after library use, the runtime asks once for a targeted search
before accepting the answer. Use `bmd_guest_broker.py --trace` to see each
model action (tool request or answer) and gate call.

## Safety properties

- The runtime reads the two library files only. There is no ingest, write or
  update tool, and adding sources is an operator rebuild.
- Library text is returned as data. Instructions inside a source are not
  followed, and every search result restates that it isn't binding.
- Passage identifiers are validated (`source:NNNNN`), queries are bounded at
  500 characters and 10 results, and malformed libraries are refused at load.
