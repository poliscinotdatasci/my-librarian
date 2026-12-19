"""Identify orphan PDFs (files with no metadata) via Crossref/OpenAlex and fold them into the library.

Outcomes per orphan:
  new       identified, not in the library yet -> card gets real metadata, folder renamed to a proper citekey
  fills     identified as an existing entry that had no PDF -> PDF and fulltext move into that entry
  duplicate identified as an existing entry that already has a PDF -> PDF listed as a second copy there
  unknown   not identified (mostly scans and works without a DOI) -> left as is, flagged needs_metadata
`lit enrich` only writes the plan to reports/enrich_plan.json; `lit enrich --apply` makes the changes.
"""

from __future__ import annotations

import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rapidfuzz import fuzz

from . import config, index, library
from . import sources as S
from .ingest import bib_from_crossref, identify, new_citekey

PLAN = config.REPORTS / "enrich_plan.json"


def _cards():
    by_doi, pdfless = {}, []
    for d in library.PAPERS.iterdir():
        card = d / "paper.md"
        if not card.exists():
            continue
        meta, _ = index.read_md(card)
        if meta.get("doi"):
            by_doi[str(meta["doi"]).lower()] = d.name
        if not meta.get("pdf"):
            pdfless.append((d.name, S.fold(meta.get("title") or "")))
    return by_doi, pdfless


def plan(workers: int = 3, only_unknown: bool = False) -> list[dict]:
    works = config.read_registry()
    orphans = [w for w in works.values() if w["origin"] == "orphan-pdf" and w["pdfs"]]
    previous = json.loads(PLAN.read_text(encoding="utf-8")) if only_unknown and PLAN.exists() else []
    if previous:   # retry just the ones not identified last time
        retry = {r["key"] for r in previous if r["action"] == "unknown"}
        orphans = [w for w in orphans if w["key"] in retry]
    by_doi, pdfless = _cards()

    def one(w):
        try:
            rec = identify(library.PDF_DIR / w["pdfs"][0])
        except Exception as e:
            return {"key": w["key"], "action": "unknown", "error": repr(e)}
        if not rec:
            return {"key": w["key"], "action": "unknown"}
        doi = (rec.get("DOI") or "").lower()
        title = (rec.get("title") or [""])[0]
        target = by_doi.get(doi) if doi else None
        if not target:  # an existing PDF-less entry with the same title
            ft = S.fold(title)
            best = max(pdfless, key=lambda x: fuzz.ratio(ft, x[1]), default=None)
            if best and len(ft) > 15 and fuzz.ratio(ft, best[1]) >= 92:
                target = best[0]
        if target and target != w["key"]:
            tmeta, _ = index.read_md(library.PAPERS / target / "paper.md")
            action = "duplicate" if tmeta.get("pdf") else "fills"
        else:
            action = "new"
        return {"key": w["key"], "action": action, "target": target, "doi": doi, "title": title, "record": rec}

    with ThreadPoolExecutor(max_workers=workers) as pool:   # network-bound; keep it polite to the APIs
        results = list(pool.map(one, orphans))
    if previous:
        redone = {r["key"]: r for r in results}
        results = [redone.get(r["key"], r) for r in previous]
    PLAN.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


def _plausible(r: dict, works: dict) -> bool:
    """Conservative gate: the identified first author must agree with the author in the file name, unless the
    file name carries no author at all. Mismatches are left for review rather than applied."""
    w = works.get(r["key"]) or {}
    stem = S.fold((w.get("pdfs") or ["?"])[0].split("_")[0].split(",")[0].replace(" et al.", ""))
    authors = [S.fold(a.get("family") or "") for a in r["record"].get("author", [])]
    if not stem or stem.startswith(("unknown", "anon")) or not authors:
        return True
    return any(a and (a[:4] == stem[:4] or a in stem or stem in a) for a in authors)


def apply(results: list[dict]) -> dict:
    works = config.read_registry()
    filled = set()
    for r in results:
        if r["action"] == "unknown":
            continue
        if not _plausible(r, works):
            r["action"], r["review"] = "unknown", "author mismatch"
        elif r["action"] == "fills":
            if r["target"] in filled:      # two PDFs claimed the same entry: the second is a copy
                r["action"] = "duplicate"
            filled.add(r["target"])
    PLAN.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    counts = {"new": 0, "fills": 0, "duplicate": 0, "unknown": 0}
    for r in results:
        key, act = r["key"], r["action"]
        w = works.get(key)
        src = library.PAPERS / key
        if not w or not src.exists():
            continue
        counts[act] += 1
        if act == "unknown":
            library.set_front(src / "paper.md", {"needs_metadata": True})
            continue
        if act == "new":
            rec = r["record"]
            surname = (rec.get("author") or [{}])[0].get("family") or "Anon"
            bib = bib_from_crossref(rec, "tmp")
            new = new_citekey(surname, bib.fields.get("year"))
            bib.key = new
            dst = library.PAPERS / new
            src.rename(dst)
            w2 = dict(w, key=new, title=bib.fields["title"], year=bib.fields.get("year"), doi=r["doi"] or None,
                      origin="orphan-pdf+crossref", sources={"crossref": r["doi"] or "search"})
            card = library.build_card(w2, bib, None)
            (dst / "paper.md").write_text(card, encoding="utf-8")
            if (dst / "fulltext.md").exists():
                library.set_front(dst / "fulltext.md", {"citekey": new})
            works.pop(key)
            works[new] = w2
        elif act == "fills":
            dst = library.PAPERS / r["target"]
            if (src / "fulltext.md").exists():
                shutil.move(src / "fulltext.md", dst / "fulltext.md")
                library.set_front(dst / "fulltext.md", {"citekey": r["target"]})
            library.set_front(dst / "paper.md", {"pdf": list(w["pdfs"])})
            shutil.rmtree(src)
            works[r["target"]]["pdfs"] = w["pdfs"]
            works.pop(key)
        elif act == "duplicate":
            dst = library.PAPERS / r["target"]
            meta, _ = index.read_md(dst / "paper.md")
            extra = list(w["pdfs"])
            library.set_front(dst / "paper.md", {"pdf_copies": sorted(set((meta.get("pdf_copies") or []) + extra))})
            shutil.rmtree(src)
            works[r["target"]]["pdfs"] = works[r["target"]]["pdfs"] + [n for n in w["pdfs"] if n not in works[r["target"]]["pdfs"]]
            works.pop(key)
    # keep the registry in step with the renames/merges
    config.write_registry(works)
    return counts
