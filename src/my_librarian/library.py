"""Build paper folders: paper.md (metadata + notes, human-owned) and fulltext.md (generated, page-anchored)."""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

from . import config
from . import sources as S
from .config import OCR_RAW, PAPERS, PDF_DIR, TEXT_RAW, heading

PAGE_SEP = re.compile(r"^\{(\d+)\}-{20,}\s*$", re.M)
CJK = re.compile(r"[㐀-鿿豈-﫿]")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_copy(src: Path, dst: Path, expect_sha256: str | None = None) -> None:
    """Copy by reading the bytes. shutil.copy2 clones cloud placeholders ('online-only' files)
    into 0-byte files; reading forces the download. The copy is verified before it is kept."""
    tmp = dst.with_name(dst.name + ".part")
    with open(src, "rb") as fi, open(tmp, "wb") as fo:
        for chunk in iter(lambda: fi.read(1 << 20), b""):
            fo.write(chunk)
    if tmp.stat().st_size == 0 or (expect_sha256 and sha256(tmp) != expect_sha256):
        tmp.unlink()
        raise IOError(f"copy of {src} is empty or differs from the original")
    tmp.rename(dst)
    shutil.copystat(src, dst)


# ------------------------------------------------------------------ fulltext
#
# Two conversion passes, merged page by page:
#   text pass  PyMuPDF reads the PDF's own text layer, one page at a time. Page attribution is exact by
#              construction and characters come straight from the PDF. Pages with no text layer stay empty.
#   ocr pass   Apple Vision, for scanned pages (see ocr.py). On a page that does have a text layer, OCR output is
#              used only if it matches that page of the PDF.

def split_pages(raw_md: str, n: int | None = None) -> list[str]:
    """Paginated raw markdown ({i}------ separators, 0-based) -> list of page texts (index 0 = PDF page 1)."""
    parts = PAGE_SEP.split(raw_md)
    pages: dict[int, str] = {}
    for i in range(1, len(parts) - 1, 2):
        pages[int(parts[i])] = parts[i + 1].strip()
    if n is None:
        n = max(pages) + 1 if pages else 0
    return [pages.get(i, "") for i in range(n)]


def join_pages(pages: list[str]) -> str:
    return "\n\n".join(f"{{{i}}}" + "-" * 48 + f"\n\n{t}" for i, t in enumerate(pages))


def _markdown_pages(pdf: str, q) -> None:
    import pymupdf4llm
    chunks = pymupdf4llm.to_markdown(pdf, page_chunks=True, show_progress=False, use_ocr=False)
    q.put([c["text"].strip() for c in chunks])


def text_pass(pdf: Path, timeout: int = 180) -> list[str]:
    """Markdown per page via pymupdf4llm. Its table detection can stall for hours on some PDFs, so it runs
    under a time limit; on timeout or error fall back to the plain text layer (still page-exact)."""
    import multiprocessing as mp
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    proc = ctx.Process(target=_markdown_pages, args=(str(pdf), q), daemon=True)
    proc.start()
    try:
        return q.get(timeout=timeout)
    except Exception:
        import pymupdf
        with pymupdf.open(pdf) as doc:
            return [p.get_text("text", clip=p.rect, sort=True).strip() for p in doc]
    finally:
        if proc.is_alive():
            proc.kill()
        proc.join(5)


def pdf_page_texts(pdf: Path, n: int) -> list[str]:
    """Reference text per page: every glyph inside the visible page area, including invisible OCR layers
    (JSTOR scans) that the markdown extractor skips. pdftotext is not used: it leaks text from outside the
    crop box on 2-up spreads."""
    import pymupdf
    with pymupdf.open(pdf) as doc:
        pages = [p.get_text("text", clip=p.rect, sort=True) for p in doc]
    return (pages + [""] * n)[:n]


def tokens(s: str) -> set[str]:
    s = s.lower()
    words = set(re.findall(r"[a-z]{3,}", s))
    cjk = "".join(CJK.findall(s))
    words |= {cjk[i:i + 2] for i in range(len(cjk) - 1)}
    return words


def pdf_page_refs(pdf: Path, n: int) -> list[set[str]]:
    """Reference token set per page for the agreement check, built from glyph-box words (no column merging),
    with end-of-line hyphenation re-joined and running heads / watermarks (tokens on most pages) removed."""
    import pymupdf
    from collections import Counter
    sets = []
    with pymupdf.open(pdf) as doc:
        for p in doc:
            words = [w[4] for w in p.get_text("words", clip=p.rect)]
            joined, i = [], 0
            while i < len(words):
                w = words[i]
                if w.endswith("-") and i + 1 < len(words) and w[:-1].isalpha():
                    w = w[:-1] + words[i + 1]
                    i += 1
                joined.append(w)
                i += 1
            sets.append(tokens(" ".join(joined)))
    sets = (sets + [set()] * n)[:n]
    if n >= 6:
        df = Counter(t for st in sets for t in st)
        common = {t for t, c in df.items() if c > 0.6 * n}
        sets = [st - common for st in sets]
    return sets


def coverage(ref, got: str) -> float:
    rt = ref if isinstance(ref, set) else tokens(ref)
    return len(rt & tokens(got)) / len(rt) if rt else 1.0


def printed_page_offset(pages: list[str]) -> int | None:
    """Find k such that PDF page i (1-based) carries printed page number i+k in its first/last lines."""
    votes = Counter()
    for i, t in enumerate(pages, start=1):
        lines = [l for l in t.splitlines() if l.strip()]
        edge = " ".join(lines[:2] + lines[-2:])
        for m in re.findall(r"(?<![\d.,])(\d{1,4})(?![\d.,])", edge):
            v = int(m)
            if 1900 <= v <= 2099:      # years in running heads would masquerade as page numbers
                continue
            k = v - i
            if -50 <= k <= 3000:
                votes[k] += 1
    text_pages = sum(1 for t in pages if t.strip())
    if not votes or not text_pages:
        return None
    k, c = votes.most_common(1)[0]
    return k if c >= max(3, 0.5 * text_pages) else None


def garbled(text: str) -> bool:
    """A text layer that is mostly replacement/private-use glyphs (broken font encoding) is not usable."""
    t = [c for c in text if not c.isspace()]
    if not t:
        return False
    bad = sum(1 for c in t if c == "\ufffd" or 0xE000 <= ord(c) <= 0xF8FF or ord(c) < 32)
    return bad / len(t) > 0.3


def build_fulltext(key: str, pdf: Path, text_pages: list[str], digest: str,
                   ocr_raw: str | None = None, force_ocr: bool = False) -> tuple[str, dict]:
    n = len(text_pages)
    ref = pdf_page_texts(pdf, n)          # raw text: used to detect scans and as plain-text fallback
    refset = pdf_page_refs(pdf, n)        # token sets: used to score agreement
    ocr = split_pages(ocr_raw, n) if ocr_raw else [""] * n
    pages, covs, low, needs_ocr, ocr_used, plain = [], [], [], [], [], []
    for i in range(n):
        t, o, r = text_pages[i], ocr[i], ref[i]
        # force_ocr: the card says the text layer is wrong (e.g. Chinese scanned with an English OCR layer)
        has_layer = len(r.strip()) >= 40 and not garbled(r) and not force_ocr
        if not has_layer:
            # Scanned page: only OCR can supply text. Accept it unless it plainly belongs to another page.
            if o.strip():
                pages.append(o); ocr_used.append(i + 1)
            else:
                pages.append(t); needs_ocr.append(i + 1)
            continue
        ct, co = coverage(refset[i], t), (coverage(refset[i], o) if o.strip() else -1)
        if co >= max(0.85, ct - 0.02):   # OCR page matches this very page and is no worse: prefer it (tables)
            pages.append(o); ocr_used.append(i + 1); c = co
        elif ct < 0.6:                   # markdown extractor dropped text (e.g. invisible OCR layer): use raw layer
            pages.append(r.strip()); plain.append(i + 1); c = 1.0
        else:
            pages.append(t); c = ct
        covs.append(c)
        if c < 0.8:
            low.append(i + 1)
    offset = printed_page_offset(pages)
    import pymupdf
    with pymupdf.open(pdf) as doc:       # page labels stored in the PDF (e.g. i–xvi, then 1–214) beat inference
        pdf_labels = [doc[i].get_label() for i in range(min(n, len(doc)))]
    if not any(pdf_labels):
        pdf_labels = None
    quality = {
        "pages": n,
        "coverage": round(sum(covs) / len(covs), 3) if covs else None,
        "low_coverage_pages": low,
        "ocr_pages": ocr_used,
        "plain_text_pages": plain,   # raw text layer without markdown structure
        "needs_ocr": needs_ocr if len(needs_ocr) < n else "all",
    }
    meta = {
        "citekey": key,
        "pdf": pdf.name,
        "pdf_sha256": digest,
        "pdf_pages": n,
        "printed_page_offset": None if pdf_labels else offset,
        "printed_page_labels": "from PDF" if pdf_labels else None,
        "converter": "PyMuPDF text layer" + (" + OCR" if ocr_used else ""),
        "converted_at": dt.date.today().isoformat(),
        "quality": quality,
    }
    body = []
    for i, t in enumerate(pages, start=1):
        if pdf_labels:
            label = f" | p.{pdf_labels[i - 1]}" if i - 1 < len(pdf_labels) and pdf_labels[i - 1] else ""
        else:
            label = f" | p.{i + offset}" if offset is not None else ""
        body.append(f"<!-- page {i}{label} -->\n\n{t}\n")
    text = "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n\n" + "\n".join(body)
    return text, quality


# ------------------------------------------------------------------ paper card

def _clean(s: str | None) -> str:
    if not s:
        return ""
    s = S._bib_unescape(s) if "\\" in s or "{" in s else s
    return re.sub(r"\s+", " ", s).strip()


def _authors(bib_author: str | None, zot_authors: list[str] | None) -> list[str]:
    if bib_author:
        return [_clean(a) for a in re.split(r"\s+and\s+", bib_author) if a.strip()]
    return list(zot_authors or [])


def _html_to_md(h: str) -> str:
    h = re.sub(r"<br\s*/?>|</p>|</h\d>|</li>", "\n", h)
    h = re.sub(r"<li>", "- ", h)
    h = re.sub(r"<[^>]+>", "", h)
    return html.unescape(h).strip()


TAG_ALIASES = {}  # filled lazily: casefolded tag -> preferred spelling


def clean_tags(tags: list[str]) -> list[str]:
    out = []
    for t in tags:
        t = t.strip()
        if not t:
            continue
        k = t.casefold()
        pref = TAG_ALIASES.setdefault(k, t)
        if pref not in out:
            out.append(pref)
    return out


def build_card(work: dict, bib: S.BibEntry | None, zot: S.ZoteroItem | None) -> str:
    f = bib.fields if bib else {}
    zf = zot.fields if zot else {}
    title = _clean(f.get("title")) or (zot.title if zot else "") or work.get("title", "")
    tags = []
    if f.get("keywords"):
        tags += [_clean(k) for k in f["keywords"].split(",")]
    if zot:
        tags += zot.tags
    tags = clean_tags(tags)
    meta = {
        "citekey": work["key"],
        "aliases": work.get("aliases") or None,
        "type": (bib.type if bib else (zot.type if zot else None)),
        "title": title,
        "authors": _authors(f.get("author"), zot.authors if zot else None),
        "year": work.get("year"),
        "journal": _clean(f.get("journal")) or zf.get("publicationTitle") or None,
        "booktitle": _clean(f.get("booktitle")) or None,
        "volume": f.get("volume") or zf.get("volume"),
        "number": f.get("number") or zf.get("issue"),
        "pages": (f.get("pages") or zf.get("pages") or "").replace("--", "–") or None,
        "publisher": _clean(f.get("publisher")) or zf.get("publisher"),
        "doi": work.get("doi"),
        "isbn": f.get("isbn") or zf.get("ISBN"),
        "url": f.get("url") or zf.get("url"),
        "topics": work.get("topics") or None,
        "tags": tags or None,
        "pdf": list(work["pdfs"]) or None,
        "sources": work.get("sources") or {k: v for k, v in {"bibtex": bib.key if bib else None,
                                                             "zotero": zot.key if zot else None}.items() if v},
        "needs_metadata": work.get("needs_metadata"),
        "added": dt.date.today().isoformat(),
    }
    meta = {k: v for k, v in meta.items() if v not in (None, "", [], {})}

    L = ["---", yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).rstrip(), "---", "", f"# {title}", ""]
    abstract = _clean(f.get("abstract")) or (zf.get("abstractNote") or "").strip()
    if abstract:
        L += [f"## {heading('abstract')}", "", abstract, ""]
    L += [f"## {heading('notes')}", ""]
    seen = set()  # the same note often exists in both sources: keep one copy

    def add_note(src, text):
        text = re.sub(r"^From Duplicate \d+ \(.*?\)\s*$", "", text, flags=re.M)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        k = re.sub(r"\W+", "", text)
        if text and k not in seen:
            seen.add(k)
            L.extend([f"> From {src}", "", text, ""])
    add_note("BibTeX annote", f.get("annote", ""))
    for n in (zot.notes if zot else []):
        add_note("Zotero", _html_to_md(n))
    if zot and zot.annotations:
        L += [f"## {heading('annotations')}", ""]

        def page_no(a):
            try:
                return json.loads(a["position"]).get("pageIndex", 0) + 1
            except Exception:
                return 0
        for a in sorted(zot.annotations, key=page_no):
            p = page_no(a)
            label = f"PDF p.{p}" + (f" (printed p.{a['page']})" if a.get("page") and str(a["page"]) != str(p) else "")
            if a["type"] in ("highlight", "underline") and a.get("text"):
                L.append(f"- **{label}** highlight: “{a['text'].strip()}”")
            elif a["type"] == "note":
                L.append(f"- **{label}** note")
            elif a["type"] == "image":
                L.append(f"- **{label}** image area (image not imported)")
            else:
                L.append(f"- **{label}** {a['type']}")
            if a.get("comment"):
                L.append(f"  - Comment: {a['comment'].strip()}")
        L.append("")
    L += [f"## {heading('ai')}", "", "_None yet. Every sentence of a summary must cite [citekey, p.N]._", ""]
    return "\n".join(L)


def set_front(path: Path, updates: dict, drop: tuple = ()) -> None:
    """Update the YAML header of a card or fulltext, leaving the body untouched."""
    s = path.read_text(encoding="utf-8")
    end = s.index("\n---\n", 4)
    meta = yaml.safe_load(s[4:end]) or {}
    for k in drop:
        meta.pop(k, None)
    meta.update(updates)
    path.write_text("---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + s[end + 1:], encoding="utf-8")


def write_paper(work: dict, bib=None, zot=None, force_card=False) -> dict:
    d = PAPERS / work["key"]
    d.mkdir(parents=True, exist_ok=True)
    status = {"key": work["key"]}
    quality = None
    if work["pdfs"]:
        pdf = PDF_DIR / work["pdfs"][0]
        digest = sha256(pdf)
        TEXT_RAW.mkdir(parents=True, exist_ok=True)
        text_raw = TEXT_RAW / f"{digest}.text.md"
        if not text_raw.exists():          # the text pass takes seconds, so it is done on demand
            text_raw.write_text(join_pages(text_pass(pdf)), encoding="utf-8")
        # OCR output may come in page chunks (<digest>.ocr.<first>.md) or whole (<digest>.ocr.md)
        ocr_parts = sorted(OCR_RAW.glob(f"{digest}.ocr*.md"))
        ocr_raw = "\n\n".join(p.read_text(encoding="utf-8") for p in ocr_parts) or None
        text_pages = split_pages(text_raw.read_text(encoding="utf-8"))
        if text_pages:
            card_meta = yaml.safe_load(open(d / "paper.md", encoding="utf-8").read().split("\n---\n", 1)[0][4:]) \
                if (d / "paper.md").exists() else {}
            text, quality = build_fulltext(work["key"], pdf, text_pages, digest, ocr_raw,
                                           force_ocr=bool((card_meta or {}).get("force_ocr")))
            (d / "fulltext.md").write_text(text, encoding="utf-8")
            status["fulltext"] = quality
    card = d / "paper.md"
    if force_card or not card.exists():   # never clobber a card the user may have edited
        card.write_text(build_card(work, bib, zot), encoding="utf-8")
    return status


def move_to_trash(p: Path) -> None:
    """Move a file to the Trash (recoverable). On macOS the process may lack write access to a synced folder; Finder
    then does it on our behalf, exactly like a manual "Move to Trash"."""
    if sys.platform != "darwin":
        raise OSError("moving files to the Trash is only supported on macOS; delete the PDF yourself")
    from Foundation import NSURL, NSFileManager
    ok, _, _ = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
        NSURL.fileURLWithPath_(str(p)), None, None)
    if ok:
        return
    r = subprocess.run(["osascript", "-e", "on run argv", "-e",
                        'tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)', "-e", "end run", str(p)],
                       capture_output=True, text=True)
    if r.returncode != 0 or p.exists():
        raise OSError(f"could not move {p.name} to the Trash; if macOS asks to control Finder, allow it and retry "
                      f"({r.stderr.strip()})")


def remove_entry(key: str, trash_pdf: bool = False) -> dict:
    """Take an entry out of the library at the owner's request: its card, fulltext and index entry are deleted. The PDF
    stays where it is, or with trash_pdf goes to the Trash (recoverable)."""
    from . import index
    if "/" in key or key.startswith(".") or not (PAPERS / key / "paper.md").exists():
        raise ValueError(f"no entry {key!r}")
    meta, _ = index.read_md(PAPERS / key / "paper.md")
    pdfs = [Path(p).name for p in (meta.get("pdf") or [])]
    trashed = []
    if trash_pdf:
        for n in pdfs:
            if (PDF_DIR / n).exists():
                move_to_trash(PDF_DIR / n)
                trashed.append(n)
    shutil.rmtree(PAPERS / key)
    works = config.read_registry()
    works.pop(key, None)
    config.write_registry(works)
    index.remove(key)
    return {"ok": True, "key": key, "title": meta.get("title"), "pdf_trashed": trashed,
            "pdf_kept": [n for n in pdfs if n not in trashed]}


def taken_keys() -> set[str]:
    """Every citekey in use, lower-cased: folder names, registry keys AND aliases (keys of merged duplicates that still
    resolve in library.bib). New keys must avoid all of them, ignoring case."""
    works = config.read_registry()
    taken = {d.name.lower() for d in PAPERS.iterdir()} | {k.lower() for k in works}
    taken |= {a.lower() for w in works.values() for a in (w.get("aliases") or [])}
    return taken


def rename_entry(old: str, new: str) -> None:
    """Change a citekey: folder, card and fulltext frontmatter, registry, index, and links from other cards."""
    from . import index
    if "/" in new or new.startswith(".") or not new.strip():
        raise ValueError(f"invalid citekey {new!r}")
    if not (PAPERS / old / "paper.md").exists():
        raise ValueError(f"no entry {old!r}")
    if new.lower() in taken_keys() - {old.lower()}:
        raise ValueError(f"citekey {new!r} is already in use")
    (PAPERS / old).rename(PAPERS / new)
    set_front(PAPERS / new / "paper.md", {"citekey": new})
    if (PAPERS / new / "fulltext.md").exists():
        set_front(PAPERS / new / "fulltext.md", {"citekey": new})
    works = config.read_registry()
    if old in works:
        works[new] = dict(works.pop(old), key=new)
    config.write_registry(works)
    index.remove(old)
    index.upsert(new)
