"""Fill gaps in card metadata from Crossref/OpenAlex. Only empty fields are filled; existing values (yours
or your reference manager's) are never overwritten. Each filled card records where the values came from."""

from __future__ import annotations

import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from rapidfuzz import fuzz

from . import index, library
from . import sources as S
from .ingest import bib_from_crossref, crossref, fetch_json, openalex_search

FIELDS = ("authors", "year", "journal", "booktitle", "volume", "number", "pages", "publisher", "doi")
ARTICLE = ("article", "journalArticle")


def missing(meta: dict) -> list[str]:
    out = [f for f in ("title", "authors", "year") if not meta.get(f)]
    if meta.get("type") in ARTICLE and not meta.get("journal"):
        out.append("journal")
    return out


def tidy_title(meta: dict) -> dict:
    """Repair titles that are really file names: 'X.pdf', Anna's Archive 'Title -- Author -- year -- ...'."""
    t = str(meta.get("title") or "")
    upd = {}
    if " -- " in t:
        parts = [p.strip() for p in t.split(" -- ")]
        upd["title"] = parts[0]
        if not meta.get("authors") and len(parts) > 1 and not re.search(r"\d{4}|archive|pdg2pic", parts[1], re.I):
            upd["authors"] = [a.strip() for a in re.split(r"[;,]", parts[1]) if a.strip()][:4]
    elif t.lower().endswith(".pdf"):
        upd["title"] = t[:-4].strip()
    return upd


def from_record(rec: dict) -> dict:
    b = bib_from_crossref(rec, "tmp").fields
    out = {"authors": [a.strip() for a in b.get("author", "").split(" and ") if a.strip()] or None,
           "year": b.get("year"), "journal": b.get("journal"), "booktitle": b.get("booktitle"),
           "volume": b.get("volume"), "number": b.get("number"),
           "pages": (b.get("pages") or "").replace("--", "–") or None,
           "publisher": b.get("publisher"), "doi": b.get("doi")}
    if not out["authors"] and rec.get("editor"):
        out["authors"] = [f"{e.get('family', '')}, {e.get('given', '')}".strip(", ") for e in rec["editor"]]
    return out


def lookup(meta: dict) -> tuple[dict | None, str | None]:
    if meta.get("doi"):
        doi = re.split(r"%3b|;|\s", str(meta["doi"]).lower())[0]
        rec = crossref(f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='/')}")
        return (rec, "crossref-doi") if rec else (None, None)
    title = str(meta.get("title") or "")
    if len(title) < 12:
        return None, None
    first = (meta.get("authors") or [""])[0].split(",")[0]
    q = urllib.parse.quote(f"{title} {first}".strip()[:250])
    items = ((fetch_json(f"https://api.crossref.org/works?query.bibliographic={q}&rows=4") or {})
             .get("message", {}).get("items", []))
    for source, cands in (("crossref-title", items), ("openalex-title", None)):
        if cands is None:
            cands = openalex_search(f"{title} {first}".strip())
        for rec in cands:
            t = (rec.get("title") or [""])[0]
            if fuzz.ratio(S.fold(t), S.fold(title)) < 93:
                continue
            y = str((from_record(rec).get("year")) or "")
            if meta.get("year") and y and abs(int(y) - int(str(meta["year"])[:4])) > 1 if str(meta["year"])[:4].isdigit() and y.isdigit() else False:
                continue
            fam = [S.fold(a.get("family") or "") for a in rec.get("author", [])]
            if first and fam and not any(S.fold(first)[:4] == f[:4] for f in fam):
                continue
            return rec, source
    return None, None


def fix_one(key: str) -> tuple[str, list[str], str | None]:
    card = library.PAPERS / key / "paper.md"
    meta, _ = index.read_md(card)
    upd = tidy_title(meta)
    meta = {**meta, **upd}
    gaps = missing(meta)
    src = None
    if gaps or not meta.get("doi"):
        try:
            rec, src = lookup(meta)
        except Exception:
            rec = None
        if rec:
            found = from_record(rec)
            for f in FIELDS:
                if found.get(f) and not meta.get(f):
                    upd[f] = found[f]
            if not meta.get("title") and rec.get("title"):
                upd["title"] = rec["title"][0]
    if not upd:
        return key, [], None
    if src:
        upd["metadata_filled_from"] = src
    library.set_front(card, upd, drop=("needs_metadata",) if upd.get("title") else ())
    if upd.get("title"):
        s = card.read_text(encoding="utf-8")
        s = re.sub(r"^# .*$", "# " + upd["title"].replace("\\", ""), s, count=1, flags=re.M)
        card.write_text(s, encoding="utf-8")
    index.upsert(key)
    return key, sorted(upd), src


def run(workers: int = 3) -> dict:
    keys = []
    for d in library.PAPERS.iterdir():
        meta, _ = index.read_md(d / "paper.md")
        if missing(meta) or tidy_title(meta):
            keys.append(d.name)
    stats = {"checked": len(keys), "updated": 0, "fields": {}}
    with ThreadPoolExecutor(workers) as pool:
        for key, fields, src in pool.map(fix_one, keys):
            if fields:
                stats["updated"] += 1
                for f in fields:
                    stats["fields"][f] = stats["fields"].get(f, 0) + 1
    return stats
