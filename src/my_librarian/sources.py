"""Read-only loaders for an existing collection: a folder of PDFs, a .bib file, the Zotero database."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import bibtexparser
from bibtexparser.bparser import BibTexParser
from bibtexparser.customization import convert_to_unicode


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def fold(s: str) -> str:
    """Aggressive key for fuzzy equality: strip accents, case, punctuation."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[\W_]", "", s.lower())  # keeps CJK characters


def norm_doi(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip().lower()
    s = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", s)
    return s or None


def first_surname(authors: str) -> str:
    """'Tu, Wenyan and Gong, Ting' -> 'tu';  'Wenyan Tu and ...' -> 'tu'."""
    first = re.split(r"\s+and\s+", authors.strip(), maxsplit=1)[0]
    first = first.strip("{} ")
    last = first.split(",")[0] if "," in first else (first.split()[-1] if first.split() else "")
    return fold(last)


# ---------------------------------------------------------------- PDF folder

@dataclass
class PdfFile:
    name: str            # NFC filename
    path: Path
    size: int
    stem_author: str     # folded first-author surname guessed from filename
    stem_year: str | None
    dup_suffix: int | None  # the N in "Name_2018(N).pdf"


_STEM = re.compile(r"^(?P<auth>.*?)_(?P<year>\d{4}|n\.d\.)?(?:\((?P<n>\d+)\))?$")


def load_pdfs(root: Path) -> list[PdfFile]:
    out = []
    for entry in os.scandir(root):
        if not entry.is_file() or not entry.name.lower().endswith(".pdf"):
            continue
        name = nfc(entry.name)
        m = _STEM.match(name[:-4])
        auth = year = n = None
        if m:
            auth = m["auth"].split(",")[0].replace(" et al.", "").strip()
            year = m["year"]
            n = int(m["n"]) if m["n"] else None
        out.append(PdfFile(name, Path(entry.path), entry.stat().st_size,
                           fold(auth or name), year, n))
    return out


# ---------------------------------------------------------------- BibTeX

@dataclass
class BibEntry:
    key: str
    type: str
    fields: dict
    files: list[str] = field(default_factory=list)  # NFC basenames of linked files
    paths: list[str] = field(default_factory=list)  # the same files as full paths

    @property
    def doi(self):
        return norm_doi(self.fields.get("doi"))

    @property
    def year(self):
        return (self.fields.get("year") or "").strip() or None

    @property
    def title(self):
        return re.sub(r"[{}]", "", self.fields.get("title", "")).strip()

    @property
    def author_key(self):
        return first_surname(self.fields.get("author", ""))


def _bib_unescape(s: str) -> str:
    # Mendeley escapes file paths: underscores and accents LaTeX-style.
    s = s.replace("{\\_}", "_").replace("\\_", "_").replace("{\\&}", "&").replace("\\&", "&")
    return convert_to_unicode({"x": s})["x"].replace("{", "").replace("}", "")


def load_bib(path: Path) -> list[BibEntry]:
    # Reference managers emit non-standard month macros (sept, june, ...); keep macros as-is rather than expanding.
    parser = BibTexParser(common_strings=True, interpolate_strings=False)
    parser.ignore_nonstandard_types = False
    parser.homogenize_fields = False
    with open(path, encoding="utf-8") as f:
        db = bibtexparser.load(f, parser=parser)
    out = []
    for e in db.entries:
        fields = {k: v if isinstance(v, str) else "".join(getattr(x, "name", str(x)) for x in v.expr)
                  for k, v in e.items() if k not in ("ID", "ENTRYTYPE")}
        b = BibEntry(e["ID"], e["ENTRYTYPE"], fields)
        for part in fields.get("file", "").split(";"):
            part = part.strip()
            if not part:
                continue
            # Mendeley ":Users/x/y.pdf:pdf", Zotero/JabRef "label:/Users/x/y.pdf:application/pdf"
            p = re.sub(r":[a-zA-Z/+.-]+$", "", part)
            p = p.split(":", 1)[-1]
            p = nfc(_bib_unescape(p))
            b.files.append(os.path.basename(p))
            b.paths.append("/" + p.lstrip("/"))
        out.append(b)
    return out


# ---------------------------------------------------------------- Zotero

@dataclass
class ZoteroItem:
    item_id: int
    key: str
    type: str
    title: str = ""
    date: str = ""
    doi: str | None = None
    authors: list[str] = field(default_factory=list)  # "Surname, Given"
    fields: dict = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    pdfs: list[dict] = field(default_factory=list)    # {att_id, path, size, exists}
    notes: list[str] = field(default_factory=list)    # HTML
    annotations: list[dict] = field(default_factory=list)

    @property
    def year(self):
        m = re.search(r"\d{4}", self.date)
        return m.group(0) if m else None

    @property
    def author_key(self):
        return fold(self.authors[0].split(",")[0]) if self.authors else ""

    @property
    def citekey(self):
        """Zotero's own citation key, or the one pinned by Better BibTeX in the Extra field."""
        m = re.search(r"^Citation Key:\s*(\S+)", self.fields.get("extra", ""), re.M | re.I)
        return self.fields.get("citationKey") or (m.group(1) if m else None)


def load_zotero(zdir: Path) -> list[ZoteroItem]:
    # Work on a copy: Zotero keeps the live DB locked while running.
    tmpdir = tempfile.mkdtemp()
    tmp = Path(tmpdir) / "zotero.sqlite"
    shutil.copy2(zdir / "zotero.sqlite", tmp)
    con = sqlite3.connect(tmp)
    q = lambda sql, *a: con.execute(sql, a).fetchall()

    deleted = {r[0] for r in q("select itemID from deletedItems")}
    skip_types = ("attachment", "note", "annotation")
    items: dict[int, ZoteroItem] = {}
    for iid, key, tname in q("select i.itemID, i.key, t.typeName from items i join itemTypes t using(itemTypeID)"):
        if iid in deleted or tname in skip_types:
            continue
        items[iid] = ZoteroItem(iid, key, tname)

    for iid, fname, val in q("""select d.itemID, f.fieldName, v.value from itemData d
                                join fields f using(fieldID) join itemDataValues v using(valueID)"""):
        it = items.get(iid)
        if not it:
            continue
        it.fields[fname] = val
        if fname == "title":
            it.title = val
        elif fname == "date":
            it.date = val
        elif fname == "DOI":
            it.doi = norm_doi(val)

    for iid, last, first, _ in q("""select ic.itemID, c.lastName, c.firstName, ic.orderIndex from itemCreators ic
                                    join creators c using(creatorID) order by ic.itemID, ic.orderIndex"""):
        if iid in items:
            items[iid].authors.append(", ".join(x for x in (last, first) if x))

    for iid, name in q("select it.itemID, t.name from itemTags it join tags t using(tagID)"):
        if iid in items:
            items[iid].tags.append(name)

    att_parent = {}
    for att_id, parent, mode, ctype, path, akey in q("""select a.itemID, a.parentItemID, a.linkMode, a.contentType, a.path, i.key
                                                       from itemAttachments a join items i on i.itemID=a.itemID"""):
        if att_id in deleted or parent not in items or ctype != "application/pdf" or not path:
            continue
        att_parent[att_id] = parent
        if path.startswith("storage:"):
            p = zdir / "storage" / akey / path[len("storage:"):]
        else:
            p = Path(path)
        exists = p.exists()
        items[parent].pdfs.append({"att_id": att_id, "path": str(p), "name": nfc(p.name),
                                   "size": p.stat().st_size if exists else None, "exists": exists})

    for nid, parent, note in q("select itemID, parentItemID, note from itemNotes"):
        if nid not in deleted and parent in items:
            items[parent].notes.append(note)

    for aid, att, atype, text, comment, color, page, pos in q(
            "select itemID, parentItemID, type, text, comment, color, pageLabel, position from itemAnnotations"):
        parent = att_parent.get(att)
        if aid in deleted or parent is None:
            continue
        items[parent].annotations.append({"type": {1: "highlight", 2: "note", 3: "image", 4: "ink", 5: "underline"}.get(atype, str(atype)),
                                          "text": text, "comment": comment, "color": color,
                                          "page": page, "position": pos, "att_id": att})
    con.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    return list(items.values())
