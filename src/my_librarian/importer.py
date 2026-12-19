"""Bring an existing collection in: match a folder of PDFs, a .bib file and a Zotero library into one catalog.

The sources are only ever read. PDFs already in the library's PDF folder are used in place; PDFs that live elsewhere
(Zotero storage, paths in the .bib file) are copied into it.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from . import config
from . import sources as S
from .config import PDF_DIR
from .library import safe_copy, sha256


@dataclass
class Work:
    key: str                      # citekey; keys from the .bib file are kept so existing \\cite{} commands still work
    origin: str                   # "bib" | "zotero" | "orphan-pdf"
    title: str = ""
    year: str | None = None
    doi: str | None = None
    author_key: str = ""
    bib_key: str | None = None
    zotero_key: str | None = None
    aliases: list[str] = field(default_factory=list)       # duplicate bib keys merged in; still valid for \\cite{}
    pdfs: list[str] = field(default_factory=list)          # file names in the PDF folder
    to_copy: list[str] = field(default_factory=list)       # PDFs found elsewhere, copied in on import
    missing_links: list[str] = field(default_factory=list)  # links in the .bib file that lead nowhere
    topics: list[str] = field(default_factory=list)


def _safe_key(key: str | None) -> str | None:
    """Citekeys become folder names."""
    return key if key and "/" not in key and not key.startswith(".") else None


def match(bib: list[S.BibEntry], zot: list[S.ZoteroItem]) -> dict:
    pdfs = S.load_pdfs(PDF_DIR)
    by_name = {p.name: p for p in pdfs}
    by_fold, by_size = defaultdict(list), defaultdict(list)
    for p in pdfs:
        by_fold[S.fold(p.name)].append(p)
        by_size[p.size].append(p)
    claimed: dict[str, str] = {}   # PDF name -> citekey
    works: dict[str, Work] = {}
    used = set()                   # lower-case: keys are folder names, and macOS disks ignore case

    def claim(w: Work, name: str):
        if name not in w.pdfs:
            w.pdfs.append(name)
        claimed.setdefault(name, w.key)

    def new_key(wanted: str | None, author: str, year: str | None) -> str:
        base = wanted or (author.capitalize() or "Anon") + (year or "nd")
        key, i = base, 0
        while key.lower() in used:
            i += 1
            key = base + chr(96 + i) if i <= 26 else f"{base}_{i}"
        used.add(key.lower())
        return key

    # Some exports carry one DOI on many unrelated books, or truncated DOIs: never match on those.
    doi_n = Counter(b.doi for b in bib if b.doi)
    junk = {d for d, c in doi_n.items() if c >= 3} | {d for d in doi_n if not re.search(r"/.{6,}", d)}

    def same_title(a: str, b: str) -> bool:
        return fuzz.ratio(S.fold(a), S.fold(b)) >= 85

    # 1. Entries of the .bib file. An entry sharing a file or DOI and the title of an earlier one is a duplicate.
    for b in bib:
        dup = next((works[claimed[n]] for n in b.files if n in claimed and same_title(works[claimed[n]].title, b.title)), None)
        if dup is None and b.doi and b.doi not in junk:
            dup = next((w for w in works.values() if w.doi == b.doi and same_title(w.title, b.title)), None)
        if dup is not None:
            dup.aliases.append(b.key)
            used.add(b.key.lower())
            continue
        w = Work(new_key(_safe_key(b.key) or S.fold(b.key), b.author_key, b.year), "bib", b.title, b.year, b.doi,
                 b.author_key, bib_key=b.key)
        works[w.key] = w
        for name, path in zip(b.files, b.paths):
            if not name.lower().endswith(".pdf"):
                continue
            if name in by_name:
                claim(w, name)
            elif len(by_fold[S.fold(name)]) == 1:
                claim(w, by_fold[S.fold(name)][0].name)
            elif Path(path).is_file():
                w.to_copy.append(path)
            else:
                w.missing_links.append(name)

    # 2. Zotero items: merged by DOI, then title + year, then an identical PDF; otherwise new.
    by_doi = {w.doi: w for w in works.values() if w.doi and w.doi not in junk}
    by_title = defaultdict(list)
    for w in works.values():
        by_title[(S.fold(w.title)[:80], w.year)].append(w)
    for z in zot:
        same = {}                  # Zotero file -> the identical file in the PDF folder
        for att in z.pdfs:
            if att["exists"] and by_size.get(att["size"]):
                digest = sha256(Path(att["path"]))
                same[att["path"]] = next((p.name for p in by_size[att["size"]] if sha256(p.path) == digest), None)
        w = by_doi.get(z.doi) if z.doi else None
        if w is None and z.title:
            cands = by_title.get((S.fold(z.title)[:80], z.year), [])
            w = cands[0] if len(cands) == 1 else None
        if w is None:
            owners = {claimed[n] for n in same.values() if n in claimed}
            w = works[owners.pop()] if len(owners) == 1 else None
        if w is None or w.zotero_key:
            w = Work(new_key(_safe_key(z.citekey), z.author_key, z.year), "zotero", z.title, z.year, z.doi, z.author_key)
            works[w.key] = w
        w.zotero_key = z.key
        for att in z.pdfs:
            if same.get(att["path"]):
                claim(w, same[att["path"]])
            elif att["exists"] and not w.pdfs:
                w.to_copy.append(att["path"])

    # 3. Remaining PDFs named Author_Year.pdf: give them to the one entry by that author and year without a PDF.
    pdfless = defaultdict(list)
    for w in works.values():
        if not w.pdfs and not w.to_copy:
            pdfless[(w.author_key, w.year)].append(w)
    for p in pdfs:
        cands = pdfless.get((p.stem_author, p.stem_year), []) if p.name not in claimed else []
        if len(cands) == 1:
            claim(cands[0], p.name)
            pdfless[(p.stem_author, p.stem_year)] = []

    # 4. The rest become entries of their own; `lit enrich` looks up their metadata. Identical files share an entry.
    by_hash: dict[str, str] = {}
    for p in sorted(pdfs, key=lambda p: p.name not in claimed):
        digest = sha256(p.path) if len(by_size[p.size]) > 1 else None
        if p.name in claimed:
            if digest:
                by_hash[digest] = claimed[p.name]
            continue
        if digest in by_hash:
            claim(works[by_hash[digest]], p.name)
            continue
        w = Work(new_key(None, p.stem_author if p.stem_year else "", p.stem_year), "orphan-pdf", p.name[:-4], p.stem_year,
                 author_key=p.stem_author)
        works[w.key] = w
        claim(w, p.name)
        if digest:
            by_hash[digest] = w.key
    return {"works": works, "pdfs": len(pdfs), "bib": len(bib), "zotero": len(zot)}


def report(r: dict) -> str:
    W = list(r["works"].values())
    origin = Counter(w.origin for w in W)
    missing = [w for w in W if w.missing_links and not w.pdfs and not w.to_copy]
    L = ["# Import report", "",
         f"- Sources: {r['pdfs']} PDFs in the PDF folder, {r['bib']} BibTeX entries, {r['zotero']} Zotero items",
         f"- Entries after merging: **{len(W)}** ({origin['bib']} from BibTeX, {origin['zotero']} only in Zotero, "
         f"{origin['orphan-pdf']} PDFs without metadata)",
         f"- With a PDF: {sum(1 for w in W if w.pdfs or w.to_copy)}; PDFs to copy in: {sum(len(w.to_copy) for w in W)}",
         f"- Duplicate BibTeX entries merged (their keys still work in \\cite): {sum(len(w.aliases) for w in W)}",
         f"- Entries whose linked PDF was not found: {len(missing)}", ""]
    for title, ws, show in [
            ("Several PDFs on one entry (check these)", [w for w in W if len(w.pdfs) + len(w.to_copy) > 1],
             lambda w: "; ".join(w.pdfs + [Path(p).name for p in w.to_copy])),
            ("Linked PDF not found", missing, lambda w: "; ".join(w.missing_links)),
            ("PDFs without metadata (run `lit enrich`)", [w for w in W if w.origin == "orphan-pdf"], lambda w: w.pdfs[0])]:
        if ws:
            L += [f"## {title}", ""] + [f"- `{w.key}` {w.title[:70]}: {show(w)}" for w in ws] + [""]
    return "\n".join(L)


def _copy_in(w: Work) -> None:
    from .ingest import pdf_filename
    for path in w.to_copy:
        src = Path(path)
        name = pdf_filename([w.author_key.capitalize()] if w.author_key else [], w.year)
        safe_copy(src, PDF_DIR / name, sha256(src))
        w.pdfs.append(name)
    w.to_copy = []


def run(bib_path: Path | None, zotero_dir: Path | None, dry_run: bool = False) -> dict | None:
    """Match, report and (unless dry_run) register everything. Returns citekey -> work, with its source records."""
    if config.read_registry():
        raise SystemExit(f"The library at {config.ROOT} already has entries. `lit import` starts a library from an existing "
                         "collection; add further papers through the inbox folder.")
    bib = S.load_bib(bib_path) if bib_path else []
    zot = S.load_zotero(zotero_dir) if zotero_dir else []
    r = match(bib, zot)
    out = config.REPORTS / "import.md"
    out.write_text(report(r), encoding="utf-8")
    print("\n".join(report(r).split("\n## ")[0].splitlines()[2:]).strip())
    print(f"Full report: {out}")
    if dry_run:
        print("Dry run: nothing imported.")
        return None
    works = r["works"]
    for w in works.values():
        try:
            _copy_in(w)
        except OSError as e:
            print(f"could not copy the PDF of {w.key}: {e}")
    registry = {k: {f: v for f, v in asdict(w).items() if f != "to_copy"} for k, w in works.items()}
    config.write_registry(registry)
    bibs, zots = {b.key: b for b in bib}, {z.key: z for z in zot}
    return {k: (w, bibs.get(w["bib_key"]), zots.get(w["zotero_key"])) for k, w in registry.items()}
