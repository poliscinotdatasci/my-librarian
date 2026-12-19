"""Full-text index (SQLite FTS5). Local and always rebuildable from the paper folders."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import yaml

from .config import INDEX, PAPERS, heading_pattern

PAGE_MARK = re.compile(r"^<!-- page (\d+)(?: \| p\.([^ ]+))? -->\s*$", re.M)   # printed label may be roman


def read_md(path: Path) -> tuple[dict, str]:
    s = path.read_text(encoding="utf-8")
    if s.startswith("---\n"):
        end = s.index("\n---\n", 4)
        return yaml.safe_load(s[4:end]) or {}, s[end + 5:]
    return {}, s


def section(body: str, name: str) -> str:
    """Text under a card heading, by section name (see config.HEADINGS)."""
    m = re.search(rf"^## {heading_pattern(name)}[^\n]*\n(.*?)(?=^## |\Z)", body, re.M | re.S)
    return m.group(1).strip() if m else ""


def fulltext_pages(body: str) -> list[tuple[int, str | None, str]]:
    parts = PAGE_MARK.split(body)
    return [(int(parts[i]), parts[i + 1], parts[i + 2].strip()) for i in range(1, len(parts) - 2, 3)]


def connect(path: Path = INDEX) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)   # several OCR workers may write at once
    con.row_factory = sqlite3.Row
    if not con.execute("select 1 from sqlite_master where name = 'papers'").fetchone():
        con.executescript(SCHEMA)
    return con


# Tokenisation: English words via unicode61 + Porter stemming; every CJK character becomes its own token, so a
# Chinese word is searched as a phrase of characters. Much smaller than a trigram index and handles 2-char words.
CJK_CHAR = re.compile(r"([\u3400-\u9fff\uf900-\ufaff])")
TOKENIZE = "porter unicode61 remove_diacritics 2"


def tok(s: str) -> str:
    return CJK_CHAR.sub(r" \1 ", s or "")


SCHEMA = f"""
    create table papers(key text primary key, title text, authors text, year text, journal text, doi text,
                        tags text, topics text, aliases text, pdf text, has_fulltext int, coverage real,
                        pdf_pages int, page_offset int, type text, booktitle text, needs_meta int);
    create virtual table papers_fts using fts5(key unindexed, title, authors, journal, tags, abstract, notes,
                                               tokenize='{TOKENIZE}');
    create table pages_raw(id integer primary key, key text, page int, label text, text text);
    create index pages_raw_key on pages_raw(key);
    create virtual table pages_fts using fts5(text, content='', contentless_delete=1, tokenize='{TOKENIZE}');
"""


def _insert(con: sqlite3.Connection, d: Path) -> bool:
    card = d / "paper.md"
    if not card.exists():
        return False
    meta, body = read_md(card)
    ft = d / "fulltext.md"
    fmeta, fbody = read_md(ft) if ft.exists() else ({}, "")
    key = meta.get("citekey", d.name)
    authors = "; ".join(meta.get("authors") or [])
    q = fmeta.get("quality") or {}
    con.execute("insert into papers values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        key, meta.get("title"), authors, str(meta.get("year") or ""), meta.get("journal") or meta.get("booktitle"),
        meta.get("doi"), "; ".join(meta.get("tags") or []), "; ".join(meta.get("topics") or []),
        " ".join(meta.get("aliases") or []), "; ".join(meta.get("pdf") or []), int(ft.exists()),
        q.get("coverage"), fmeta.get("pdf_pages"), fmeta.get("printed_page_offset"), meta.get("type"),
        meta.get("booktitle"), int(bool(meta.get("needs_metadata") or not meta.get("title")))))
    notes = "\n".join(section(body, h) for h in ("notes", "annotations", "ai"))
    con.execute("insert into papers_fts values (?,?,?,?,?,?,?)", (
        key, tok(meta.get("title") or ""), authors, tok(meta.get("journal") or ""),
        tok(" ".join((meta.get("tags") or []) + (meta.get("topics") or []))), tok(section(body, "abstract")),
        tok(notes)))
    for page, label, text in fulltext_pages(fbody):
        cur = con.execute("insert into pages_raw(key, page, label, text) values (?,?,?,?)", (key, page, label, text))
        con.execute("insert into pages_fts(rowid, text) values (?,?)", (cur.lastrowid, tok(text)))
    return True


def rebuild() -> int:
    """Build into a temp file and swap it in, so searches keep working during a rebuild."""
    tmp = INDEX.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = connect(tmp)
    n = sum(_insert(con, d) for d in sorted(PAPERS.iterdir()))
    con.commit()
    con.close()
    tmp.replace(INDEX)
    return n


def upsert(key: str) -> None:
    """Re-index one paper (after an inbox import or a notes edit) without rebuilding everything."""
    remove(key)
    con = connect()
    _insert(con, PAPERS / key)
    con.commit()


def remove(key: str) -> None:
    con = connect()
    for i in [r[0] for r in con.execute("select id from pages_raw where key = ?", (key,))]:
        con.execute("delete from pages_fts where rowid = ?", (i,))
    for t in ("pages_raw", "papers", "papers_fts"):
        con.execute(f"delete from {t} where key = ?", (key,))
    con.commit()


def _fts_query(q: str) -> str:
    return " AND ".join('"' + " ".join(tok(t).split()).replace('"', '""') + '"' for t in q.split())


VIEWS = {"nopdf": "coalesce(pdf, '') = ''", "needsmeta": "needs_meta"}


def search(q: str = "", limit: int | None = None, view: str = "") -> list[dict]:
    """Papers matching every term of q in metadata/notes or full text (ranked: metadata hits first).
    view: '' (all), 'nopdf' (entries still missing a PDF) or 'needsmeta' (PDFs with no metadata yet)."""
    con = connect()
    where = VIEWS.get(view)
    if not q.strip():
        sql = f"select * from papers {'where ' + where if where else ''} order by year desc, key limit ?"
        rows = con.execute(sql, (limit or -1,)).fetchall()   # -1 = no limit
        return [dict(r, hits=0) for r in rows]
    fq = _fts_query(q)
    meta_keys = [r[0] for r in con.execute("select key from papers_fts where papers_fts match ? order by rank", (fq,))]
    page_hits = con.execute("""select r.key, count(*) c from pages_fts f join pages_raw r on r.id = f.rowid
                               where pages_fts match ? group by r.key order by c desc""", (fq,)).fetchall()
    hits = {r["key"]: r["c"] for r in page_hits}
    order = meta_keys + [k for k in hits if k not in meta_keys]
    rows = {r["key"]: dict(r) for r in con.execute(
        f"select * from papers where key in ({','.join('?' * len(order))})", order)} if order else {}
    out = [dict(rows[k], hits=hits.get(k, 0), meta_hit=k in meta_keys) for k in order if k in rows]
    if view == "nopdf":
        out = [r for r in out if not r["pdf"]]
    elif view == "needsmeta":
        out = [r for r in out if r["needs_meta"]]
    return out[:limit] if limit else out


def _snippet(text: str, terms: list[str], width: int = 80) -> str:
    """Window around the first match; English terms also match inflected forms by stem-like prefix."""
    # CJK: allow stray whitespace between characters (common in PDF text layers), as the index does
    pats = [r"\s*".join(map(re.escape, t)) if CJK_CHAR.search(t) else r"\b" + re.escape(t[:max(4, len(t) - 2)]) + r"\w*" for t in terms]
    rx = re.compile("|".join(pats), re.I)
    m = rx.search(text)
    if not m:
        return text[:2 * width] + " …"
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    win = text[a:b].replace("\n", " ")
    win = rx.sub(lambda x: f"\x00{x.group(0)}\x01", win)
    win = win.replace("<", "&lt;").replace("\x00", "<mark>").replace("\x01", "</mark>")
    return ("… " if a else "") + win + (" …" if b < len(text) else "")


def page_hits(key: str, q: str, limit: int = 30) -> list[dict]:
    terms = q.split()
    if not terms:
        return []
    con = connect()
    rows = con.execute("""select r.page, r.label, r.text from pages_fts f join pages_raw r on r.id = f.rowid
                          where pages_fts match ? and r.key = ? order by r.page limit ?""",
                       (_fts_query(q), key, limit)).fetchall()
    return [dict(page=r["page"], label=r["label"], snippet=_snippet(r["text"], terms)) for r in rows]


def facets() -> dict:
    con = connect()
    counts = {v: con.execute(f"select count(*) from papers where {w}").fetchone()[0] for v, w in VIEWS.items()}
    years = [r[0] for r in con.execute("select distinct year from papers where year != '' order by year desc")]
    topics = {}
    for (t,) in con.execute("select topics from papers"):
        for x in (t or "").split("; "):
            if x:
                topics[x] = topics.get(x, 0) + 1
    return {"years": years, "topics": sorted(topics.items(), key=lambda kv: -kv[1]), "views": counts}


def find_quote(body: str, quote: str) -> list[dict]:
    """Pages of a fulltext on which a quotation occurs, ignoring whitespace, punctuation, case and hyphenation."""
    def norm(s: str) -> str:
        return re.sub(r"[\W_]+", "", s.lower())
    needle, pages = norm(quote), fulltext_pages(body)
    if not needle:
        return []
    found = [{"pdf_page": p, "printed_page": label} for p, label, t in pages if needle in norm(t)]
    if not found:   # the quote may straddle a page break
        for (p1, l1, t1), (_, _, t2) in zip(pages, pages[1:]):
            if needle in norm(t1[-3000:] + t2[:3000]):
                found.append({"pdf_page": p1, "printed_page": l1, "spans_next_page": True})
    return found
