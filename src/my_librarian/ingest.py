"""Inbox: PDFs dropped into the inbox folder are identified, filed and converted.

Metadata comes from Crossref and OpenAlex (no AI tokens): DOIs and titles are sent there, never the PDF. Nothing is deleted: duplicates and failures are moved to
sub-folders of the inbox with a note explaining why.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from rapidfuzz import fuzz

from . import bibtex, config, index, library
from . import sources as S
from .config import HOME, INBOX, LOG, openalex_key

DUPES = INBOX / "_already in library"
FAILED = INBOX / "_could not process"
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
CROSSREF_TYPES = {"journal-article": "article", "book": "book", "monograph": "book", "edited-book": "book",
                  "book-chapter": "incollection", "proceedings-article": "inproceedings", "report": "techreport",
                  "dissertation": "phdthesis", "posted-content": "unpublished"}


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    print(msg, flush=True)


def notify(title: str, msg: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["osascript", "-e", "on run argv", "-e",
                        "display notification (item 1 of argv) with title (item 2 of argv)", "-e", "end run", msg, title],
                       check=False, capture_output=True)


# ------------------------------------------------------------------ identification

def openalex_url(url: str) -> str:
    key = openalex_key()
    return f"{url}&api_key={key}" if key else url


class QuotaExhausted(RuntimeError):
    pass


def fetch_json(url: str, tries: int = 5) -> dict | None:
    """GET with retry/backoff: rate limits (429) and transient errors must not look like 'not found'."""
    import urllib.error
    req = urllib.request.Request(url, headers={"User-Agent": "my-librarian/0.1"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            wait = int(e.headers.get("Retry-After", 0) or 0) or 2 ** (i + 1)
            if wait > 300:   # a daily quota is exhausted (OpenAlex's free tier); don't sleep for hours
                raise QuotaExhausted(re.sub(r"api_key=[^&]+", "api_key=***", url)) from e
        except Exception:
            wait = 2 ** (i + 1)
        time.sleep(wait)
    raise RuntimeError(f"lookup failed after {tries} tries: {re.sub(r'api_key=[^&]+', 'api_key=***', url)}")


def crossref(url: str) -> dict | None:
    d = fetch_json(url)
    return d.get("message") if d else None


_openalex_off = False


def openalex_search(title: str) -> list[dict]:
    """OpenAlex fallback (better coverage of old articles and books), mapped to Crossref's record shape."""
    global _openalex_off
    if _openalex_off:
        return []
    try:
        rec = fetch_json(openalex_url("https://api.openalex.org/works?per-page=3&search=" + urllib.parse.quote(title[:200]))) or {}
    except QuotaExhausted:
        _openalex_off = True   # skip OpenAlex for the rest of this run
        log("OpenAlex daily quota exhausted; continuing with Crossref only")
        return []
    out = []
    types = {"article": "journal-article", "book-chapter": "book-chapter", "book": "book", "dissertation": "dissertation",
             "report": "report", "preprint": "posted-content"}
    for w in rec.get("results", []):
        b = w.get("biblio") or {}
        authors = []
        for a in w.get("authorships", []):
            name = (a.get("author") or {}).get("display_name") or ""
            parts = name.rsplit(" ", 1)
            authors.append({"family": parts[-1], "given": parts[0] if len(parts) > 1 else ""})
        out.append({
            "title": [w.get("title") or ""], "author": authors,
            "issued": {"date-parts": [[w.get("publication_year")]]},
            "container-title": [((w.get("primary_location") or {}).get("source") or {}).get("display_name")],
            "volume": b.get("volume") or "", "issue": b.get("issue") or "",
            "page": "-".join(x for x in (b.get("first_page"), b.get("last_page")) if x),
            "DOI": (w.get("doi") or "").replace("https://doi.org/", ""), "type": types.get(w.get("type"), "misc"),
        })
    return out


def first_pages_text(pdf: Path, n: int = 2) -> tuple[str, str]:
    """Text of the first pages, plus a title guess (largest-font line on page 1)."""
    import pymupdf
    with pymupdf.open(pdf) as doc:
        text = "\n".join(doc[i].get_text() for i in range(min(n, len(doc))))
        best, size = "", 0.0
        if len(doc):
            for b in doc[0].get_text("dict")["blocks"]:
                for l in b.get("lines", []):
                    t = "".join(s["text"] for s in l["spans"]).strip()
                    sz = max((s["size"] for s in l["spans"]), default=0)
                    if len(t) > 8 and sz > size:
                        best, size = t, sz
        meta_title = (doc.metadata or {}).get("title") or ""
    return text, (meta_title if len(meta_title) > 15 else best)


def identify(pdf: Path) -> dict | None:
    """Return a Crossref record whose title actually appears in the PDF's first pages, or None."""
    text, title_guess = first_pages_text(pdf)
    folded = S.fold(text)
    candidates = []
    for m in DOI_RE.finditer(text):
        doi = m.group(1).rstrip(".,;)]}").lower()
        if doi not in candidates:
            candidates.append(doi)
    for doi in candidates[:5]:   # the paper's own DOI is usually first; later ones may be citations
        rec = crossref(f"https://api.crossref.org/works/{urllib.parse.quote(doi)}")
        if rec and rec.get("title") and fuzz.partial_ratio(S.fold(rec["title"][0]), folded) >= 85:
            return rec
    if title_guess:
        q = urllib.parse.quote(title_guess[:200])
        res = crossref(f"https://api.crossref.org/works?query.bibliographic={q}&rows=3")
        for rec in (res or {}).get("items", []) + openalex_search(title_guess):
            t = (rec.get("title") or [""])[0]
            if len(t) > 15 and fuzz.partial_ratio(S.fold(t), folded) >= 90:
                return rec
    return None


def bib_from_crossref(rec: dict, key: str) -> S.BibEntry:
    authors = [f"{a.get('family', '')}, {a.get('given', '')}".strip(", ") for a in rec.get("author", [])
               if a.get("family") or a.get("given")]
    year = None
    for k in ("published-print", "published-online", "issued", "created"):
        parts = (rec.get(k) or {}).get("date-parts") or [[None]]
        if parts[0] and parts[0][0]:
            year = str(parts[0][0])
            break
    container = (rec.get("container-title") or [None])[0]
    t = CROSSREF_TYPES.get(rec.get("type"), "misc")
    fields = {
        "title": (rec.get("title") or [""])[0],
        "author": " and ".join(authors),
        "year": year or "",
        "journal" if t == "article" else "booktitle": container or "",
        "volume": rec.get("volume", ""), "number": rec.get("issue", ""), "pages": (rec.get("page") or "").replace("-", "--"),
        "doi": rec.get("DOI", "").lower(), "publisher": rec.get("publisher", ""),
        "isbn": ", ".join(rec.get("ISBN", [])), "url": rec.get("URL", ""),
        "abstract": re.sub(r"<[^>]+>", " ", rec.get("abstract", "")).strip(),
    }
    return S.BibEntry(key, t, {k: v for k, v in fields.items() if v})


# ------------------------------------------------------------------ library state

def library_state() -> tuple[dict, dict, dict]:
    """sha256 -> citekey, doi -> citekey, and citekey -> folded title for entries that have no PDF yet."""
    hashes, dois, pdfless = {}, {}, {}
    for d in library.PAPERS.iterdir():
        card = d / "paper.md"
        if card.exists():
            meta, _ = index.read_md(card)
            if meta.get("doi"):
                dois[str(meta["doi"]).lower()] = d.name
            if not meta.get("pdf"):
                pdfless[d.name] = S.fold(meta.get("title") or "")
        ft = d / "fulltext.md"
        if ft.exists():
            with open(ft, encoding="utf-8") as f:
                head = f.read(1500)
            m = re.search(r"^pdf_sha256: (\w+)", head, re.M)
            if m:
                hashes[m.group(1)] = d.name
    return hashes, dois, pdfless


def fill_entry(pdf: Path, key: str, rec: dict | None, hashes: dict, digest: str) -> str:
    """The PDF belongs to an existing entry that had none: file it there and build the fulltext."""
    meta, _ = index.read_md(library.PAPERS / key / "paper.md")
    surnames = [a.split(",")[0].strip() for a in meta.get("authors") or []] or \
               [a.get("family") or "" for a in (rec or {}).get("author", [])]
    name = pdf_filename(surnames, str(meta.get("year") or "") or None)
    library.safe_copy(pdf, library.PDF_DIR / name, digest)
    library.set_front(library.PAPERS / key / "paper.md", {"pdf": [name]})
    works = config.read_registry()
    w = works.get(key) or {"key": key, "title": meta.get("title"), "year": meta.get("year"), "doi": meta.get("doi"),
                           "aliases": meta.get("aliases") or [], "topics": meta.get("topics") or [],
                           "origin": "inbox", "bib_key": None, "zotero_key": None}
    w["pdfs"] = [name]
    works[key] = w
    config.write_registry(works)
    st = library.write_paper(w)
    pdf.unlink()
    index.upsert(key)
    hashes[digest] = key
    return f"added the PDF of {key}: {str(meta.get('title'))[:60]} ({(st.get('fulltext') or {}).get('pages', '?')} pages)"


def new_citekey(surname: str, year: str | None) -> str:
    base = re.sub(r"[\W_]", "", S.fold(surname).capitalize()) or "Anon"
    base = base[:1].upper() + base[1:]
    base += year or "nd"
    taken = library.taken_keys()   # includes aliases: keys of merged duplicates still resolve
    k, i = base, 0
    while k.lower() in taken:
        i += 1
        k = base + chr(96 + i) if i <= 26 else f"{base}_{i}"
    return k


def pdf_filename(surnames: list[str], year: str | None) -> str:
    """'A, B, C_2020.pdf' or 'A et al._2020.pdf', numbered if taken."""
    who = ", ".join(surnames) if len(surnames) <= 3 else f"{surnames[0]} et al."
    stem = re.sub(r'[/:\\"]', "-", f"{who or 'Unknown'}_{year or 'Unknown'}")
    name, i = f"{stem}.pdf", 1
    while (library.PDF_DIR / name).exists():
        i += 1
        name = f"{stem}({i}).pdf"
    return name


# ------------------------------------------------------------------ main

def wait_stable(p: Path, secs: float = 2.0) -> bool:
    """Skip files still being written (browser downloads, Finder copies)."""
    try:
        s1 = p.stat().st_size
        time.sleep(secs)
        return s1 == p.stat().st_size and s1 > 0
    except FileNotFoundError:
        return False


def ingest_one(pdf: Path, hashes: dict, dois: dict, pdfless: dict) -> tuple[bool, str]:
    digest = library.sha256(pdf)
    if digest in hashes:
        park_duplicate(pdf)
        return False, f"already in the library as {hashes[digest]}"

    rec = identify(pdf)
    if rec:
        target = dois.get((rec.get("DOI") or "").lower())
        if not target:   # entries without a PDF often lack a DOI (books, chapters): match on title
            ft = S.fold((rec.get("title") or [""])[0])
            best = max(pdfless.items(), key=lambda kv: fuzz.ratio(ft, kv[1]), default=None)
            if best and len(ft) > 15 and fuzz.ratio(ft, best[1]) >= 92:
                target = best[0]
        if target and target in pdfless:
            pdfless.pop(target)
            return True, fill_entry(pdf, target, rec, hashes, digest)
        if target:
            park_duplicate(pdf)
            return False, f"the same work is already in the library as {target} (a different file)"

    if rec:
        surnames = [a.get("family") or a.get("given", "") for a in rec.get("author", [])] or ["Unknown"]
        bib = bib_from_crossref(rec, "tmp")
        year = bib.fields.get("year")
    else:
        surnames, bib, year = [], None, None
        m = re.search(r"(19|20)\d{2}", pdf.stem)
        year = m.group(0) if m else None

    key = new_citekey(surnames[0] if surnames else "Unknown", year)
    if bib:
        bib.key = key
    name = pdf_filename(surnames, year)
    dest = library.PDF_DIR / name
    library.safe_copy(pdf, dest, digest)       # copy first; the inbox file is removed only after success
    work = {"key": key, "title": bib.fields["title"] if bib else pdf.stem, "year": year,
            "doi": bib.fields.get("doi") if bib else None, "pdfs": [name], "aliases": [], "topics": [],
            "sources": {"inbox": pdf.name} | ({"crossref": bib.fields.get("doi") or "search"} if bib else {}),
            "needs_metadata": None if bib else True}
    st = library.write_paper(work, bib, force_card=True)
    pdf.unlink()
    index.upsert(key)
    works = config.read_registry()
    works[key] = dict(work, origin="inbox", bib_key=None, zotero_key=None)
    config.write_registry(works)
    hashes[digest] = key
    if work["doi"]:
        dois[work["doi"]] = key
    q = st.get("fulltext") or {}
    extra = "" if bib else " [no metadata found: fill in the card]"
    scan = " [scanned: OCR follows]" if q.get("needs_ocr") else ""
    return True, f"added {key}: {work['title'][:60]}{extra}{scan} ({q.get('pages', '?')} pages)"


DUPES_KEEP_DAYS = 7


def park_duplicate(pdf: Path) -> None:
    """Move an already-imported PDF to '_already in library', stamping the time so cleanup can expire it later."""
    DUPES.mkdir(exist_ok=True)
    dest, i = DUPES / pdf.name, 1
    while dest.exists():
        i += 1
        dest = DUPES / f"{pdf.stem} ({i}){pdf.suffix}"
    shutil.move(pdf, dest)
    os.utime(dest, None)   # mtime = when it was parked (a move keeps the original download time)


def cleanup_duplicates(days: int = DUPES_KEEP_DAYS) -> int:
    """Files parked in '_already in library' for more than `days` go to the macOS Trash (recoverable); empty folders are removed."""
    if not DUPES.is_dir():
        return 0
    cutoff, n = time.time() - days * 86400, 0
    for f in DUPES.iterdir():
        if f.is_file() and not f.name.startswith(".") and f.stat().st_mtime < cutoff:
            try:
                library.move_to_trash(f)
                n += 1
            except Exception as e:
                log(f"cleanup: could not trash {f.name}: {e!r}")
    leftovers = [f for f in DUPES.iterdir() if f.name != ".DS_Store"]
    if not leftovers:
        shutil.rmtree(DUPES, ignore_errors=True)
    if n:
        log(f"cleanup: moved {n} file(s) older than {days} days from '_already in library' to the Trash")
    return n


@contextmanager
def _lock():
    """One import at a time: the folder watcher and a manual `lit ingest` may overlap."""
    import fcntl
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "ingest.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def run() -> int:
    with _lock():
        return _run()


def _run() -> int:
    config.require_library()
    INBOX.mkdir(parents=True, exist_ok=True)
    cleanup_duplicates()
    pdfs = sorted(p for p in INBOX.iterdir() if p.is_file() and p.suffix.lower() == ".pdf" and not p.name.startswith("."))
    if not pdfs:
        return 0
    hashes, dois, pdfless = library_state()
    before, added = set(hashes.values()), 0
    for pdf in pdfs:
        if not wait_stable(pdf):
            continue
        try:
            new, msg = ingest_one(pdf, hashes, dois, pdfless)
            added += new
        except Exception as e:
            FAILED.mkdir(exist_ok=True)
            if pdf.exists():
                shutil.move(pdf, FAILED / pdf.name)
            (FAILED / (pdf.name + ".reason.txt")).write_text(repr(e), encoding="utf-8")
            msg = f"failed, moved to '{FAILED.name}': {e!r}"
        log(f"{pdf.name}: {msg}")
        notify("My Librarian", f"{pdf.name}: {msg}")
    if added:
        bibtex.export()
    if added and sys.platform == "darwin":   # scans among the new papers are read right away
        from . import ocr
        ocr.run(only=set(hashes.values()) - before)
    return added
