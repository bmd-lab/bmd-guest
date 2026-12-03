#!/usr/bin/env python3
"""Build the BMD Guest reference library from an operator-curated source list.

Operator tool. It is never exposed to the model and is not part of the
read-only runtime package. It reads the sources listed in a JSON manifest and
writes `manifest.json` and `chunks.jsonl` into a new output directory, which is
then mounted read-only into the runtime sandbox.

    python3 tools/build_reference_library.py --sources library/sources.json --out /path/to/library-2026-12-01

Supported inputs: PDF (pdftotext, falling back to pypdf), Markdown, HTML and
plain text. PDF passages keep their page number. Markdown and HTML passages
keep their heading. Each source records the SHA-256 of the original file, so
an answer's citation can be checked against the exact document used.

Source entry fields: id, title, kind, authority, citation, path, and optional
url, version and license_note. `authority` is one of:
bmd_compute_documentation, external_reference, literature, group_notes.
"""

import argparse
import datetime
import hashlib
import html.parser
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from bmd_guest.library import AUTHORITIES, MAX_CHUNK_CHARS, SCHEMA, SCHEMA_VERSION  # noqa: E402

TARGET_CHARS = 2400
_SOURCE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
REQUIRED = {"id", "title", "kind", "authority", "citation", "path"}
OPTIONAL = {"url", "version", "license_note"}


class BuildError(Exception):
    pass


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def pdf_pages(path):
    """Return one text per page. pdftotext separates pages with form feeds."""
    if shutil.which("pdftotext"):
        completed = subprocess.run(["pdftotext", "-enc", "UTF-8", path, "-"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=600)
        if completed.returncode != 0:
            raise BuildError("pdftotext failed for " + path)
        pages = completed.stdout.decode("utf-8", "replace").split("\f")
        if pages and not pages[-1].strip():
            pages.pop()
        return pages
    try:
        import pypdf
    except ImportError:
        raise BuildError("Install poppler (pdftotext) or pypdf to read PDFs.") from None
    return [page.extract_text() or "" for page in pypdf.PdfReader(path).pages]


def markdown_sections(text):
    sections, heading, lines = [], None, []
    fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        match = None if fence else re.match(r"#{1,4}\s+(.*\S)", line)
        if match:
            if any(item.strip() for item in lines):
                sections.append((heading, "\n".join(lines)))
            heading, lines = match.group(1).strip("# "), []
        else:
            lines.append(line)
    if any(item.strip() for item in lines):
        sections.append((heading, "\n".join(lines)))
    return sections


class _HtmlText(html.parser.HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer"}
    BLOCK = {"p", "div", "li", "pre", "table", "tr", "br", "h1", "h2", "h3", "h4", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections, self.heading, self.buffer = [], None, []
        self.skip_depth, self.in_heading, self.heading_text = 0, False, []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag in ("h1", "h2", "h3"):
            self._flush()
            self.in_heading, self.heading_text = True, []
        elif tag in self.BLOCK:
            self.buffer.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif tag in ("h1", "h2", "h3") and self.in_heading:
            self.in_heading = False
            self.heading = " ".join("".join(self.heading_text).split()) or self.heading
        elif tag in self.BLOCK:
            self.buffer.append("\n")

    def handle_data(self, data):
        if self.skip_depth:
            return
        (self.heading_text if self.in_heading else self.buffer).append(data)

    def _flush(self):
        text = "".join(self.buffer)
        if text.strip():
            self.sections.append((self.heading, text))
        self.buffer = []

    def result(self):
        self._flush()
        return self.sections


def split_passages(text, target=TARGET_CHARS):
    """Split at blank lines into passages of about `target` characters."""
    paragraphs = [" ".join(block.split()) for block in re.split(r"\n\s*\n", text)]
    passages, current = [], ""
    for paragraph in filter(None, paragraphs):
        while len(paragraph) > MAX_CHUNK_CHARS:
            cut = paragraph.rfind(" ", 0, target) if " " in paragraph[:target] else target
            cut = cut if cut > 0 else target
            if current:
                passages.append(current)
                current = ""
            passages.append(paragraph[:cut])
            paragraph = paragraph[cut:].strip()
        if current and len(current) + len(paragraph) + 2 > target:
            passages.append(current)
            current = paragraph
        else:
            current = (current + "\n\n" + paragraph) if current else paragraph
    if current:
        passages.append(current)
    return passages


def extract(path):
    """Yield (page, section, text) tuples for one source file."""
    lower = path.lower()
    if lower.endswith(".pdf"):
        for number, page in enumerate(pdf_pages(path), start=1):
            yield number, None, page
        return
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    if lower.endswith((".md", ".markdown")):
        for heading, body in markdown_sections(text):
            yield None, heading, body
    elif lower.endswith((".html", ".htm")):
        parser = _HtmlText()
        parser.feed(text)
        for heading, body in parser.result():
            yield None, heading, body
    elif lower.endswith((".txt", ".text", ".rst")):
        yield None, None, text
    else:
        raise BuildError("Unsupported source format: " + os.path.basename(path))


def validate_source(source, base):
    if type(source) is not dict or not REQUIRED <= set(source) or not set(source) <= REQUIRED | OPTIONAL:
        raise BuildError("Each source needs exactly: %s (+ optional %s)" % (sorted(REQUIRED), sorted(OPTIONAL)))
    if _SOURCE_ID.fullmatch(source["id"]) is None:
        raise BuildError("Invalid source id: %r" % source["id"])
    if source["authority"] not in AUTHORITIES:
        raise BuildError("Invalid authority for %s" % source["id"])
    path = source["path"] if os.path.isabs(source["path"]) else os.path.join(base, source["path"])
    if not os.path.isfile(path):
        raise BuildError("Missing source file for %s" % source["id"])
    return path


def build(sources_path, out_dir):
    with open(sources_path, encoding="utf-8") as handle:
        document = json.load(handle)
    sources = document.get("sources") if type(document) is dict else None
    if type(sources) is not list or not sources:
        raise BuildError("The sources file must contain a non-empty 'sources' list.")
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise BuildError("Output directory must be new or empty; libraries are versioned, never overwritten.")
    base = os.path.dirname(os.path.abspath(sources_path))
    seen, manifest_sources, chunk_lines = set(), [], []
    for source in sources:
        path = validate_source(source, base)
        if source["id"] in seen:
            raise BuildError("Duplicate source id: " + source["id"])
        seen.add(source["id"])
        count = 0
        for page, section, text in extract(path):
            for passage in split_passages(text):
                if count >= 99999:
                    raise BuildError("Too many passages in " + source["id"])
                count += 1
                chunk_lines.append(json.dumps({"id": "%s:%05d" % (source["id"], count), "source": source["id"],
                                               "page": page, "section": section, "text": passage},
                                              ensure_ascii=False))
        if count == 0:
            raise BuildError("No text extracted from %s (scanned PDF? needs OCR)" % source["id"])
        entry = {key: source[key] for key in ("id", "title", "kind", "authority", "citation")}
        entry.update({key: source[key] for key in OPTIONAL if key in source})
        entry.update(file_name=os.path.basename(path), file_sha256=sha256(path), passages=count)
        manifest_sources.append(entry)
    os.makedirs(out_dir, exist_ok=True)
    manifest = {"schema": SCHEMA, "schema_version": SCHEMA_VERSION,
                "built_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "sources": manifest_sources}
    with open(os.path.join(out_dir, "chunks.jsonl"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(chunk_lines) + "\n")
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sources", required=True, help="JSON file listing the sources")
    parser.add_argument("--out", required=True, help="new, empty output directory")
    args = parser.parse_args(argv)
    try:
        manifest = build(args.sources, args.out)
    except BuildError as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    for source in manifest["sources"]:
        print("%-32s %6d passages  %s" % (source["id"], source["passages"], source["file_sha256"][:12]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
