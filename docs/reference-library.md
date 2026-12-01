# Scientific reference library

Gemma searches and reads a curated, versioned library through two read-only
tools, `reference_search` and `reference_read`. Every result carries a
citation and a page (PDF) or section (Markdown/HTML), so answers can be
checked against the original.

## Build (operator)

1. Copy `library/sources.example.json` and list the sources: id, title, kind,
   authority, citation, path, plus an optional url, version and
   licence note. Use one `authority` per source:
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

## Safety properties

- The runtime reads the two library files only. There is no ingest, write or
  update tool, and adding sources is an operator rebuild.
- Library text is returned as data. Instructions inside a source are not
  followed, and every search result restates that it isn't binding.
- Passage identifiers are validated (`source:NNNNN`), queries are bounded at
  500 characters and 10 results, and malformed libraries are refused at load.
