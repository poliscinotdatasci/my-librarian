"""Where everything lives. Settings come from <home>/config.json; every key is optional.

<home> is ~/Library/Application Support/My Librarian (~/.my-librarian on other systems), or $MY_LIBRARIAN_HOME. It holds the config, the search index, logs and caches (all local,
all rebuildable). The library itself lives in `library_dir`, which may be a synced folder (Dropbox, iCloud, ...).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HOME = Path(os.environ.get("MY_LIBRARIAN_HOME") or
            ("~/Library/Application Support/My Librarian" if sys.platform == "darwin" else "~/.my-librarian")).expanduser()
CONFIG = HOME / "config.json"


def load() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}


_c = load()


def _path(key: str, default: Path) -> Path:
    return Path(_c[key]).expanduser() if _c.get(key) else default


ROOT = _path("library_dir", Path.home() / "My Librarian")
PDF_DIR = _path("pdf_dir", ROOT / "pdfs")
INBOX = _path("inbox_dir", ROOT / "Inbox")
PAPERS = ROOT / "library" / "papers"        # one folder per paper: paper.md + fulltext.md
OCR_RAW = ROOT / "library" / ".raw"         # OCR output: slow to make, so kept with the library
REPORTS = ROOT / "reports"
REGISTRY = REPORTS / "inventory.json"       # citekey -> PDF files, aliases, origin
BIB = ROOT / "library.bib"

INDEX = HOME / "index.sqlite"
TEXT_RAW = HOME / "raw"                     # text-layer cache: takes seconds to regenerate
LOG = HOME / "ingest.log"

LANGUAGE = _c.get("language", "en")         # "en" or "zh": headings of new cards, and the browse window
OCR_LANGUAGES = _c.get("ocr_languages")     # None: detected for each page
# Links shown for papers without a PDF. {doi} and {title} are filled in; a link with {doi} is skipped if there is none.
LINKS = _c.get("links") or [{"label": "DOI", "url": "https://doi.org/{doi}"},
                            {"label": "Google Scholar", "url": "https://scholar.google.com/scholar?q={title}"}]


def require_library() -> None:
    if not PAPERS.is_dir():
        raise SystemExit(f"No library at {ROOT}. Run `lit setup` first (config: {CONFIG}).")


def read_registry() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8")) if REGISTRY.exists() else {}


def write_registry(works: dict) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(works, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(REGISTRY)


def openalex_key() -> str | None:
    """Optional OpenAlex API key: $OPENALEX_API_KEY, or the file named by `openalex_key_file`."""
    if os.environ.get("OPENALEX_API_KEY"):
        return os.environ["OPENALEX_API_KEY"].strip()
    try:
        m = re.search(r"[A-Za-z0-9_-]{16,}", Path(_c["openalex_key_file"]).expanduser().read_text())
        return m.group(0) if m else None
    except (KeyError, OSError):
        return None


# ------------------------------------------------------------------ card headings
#
# Cards are written in the configured language; reading accepts either, so the language can be changed later.

HEADINGS = {
    "abstract": {"en": "Abstract (publisher)", "zh": "摘要（出版方）"},
    "notes": {"en": "My notes", "zh": "我的笔记"},
    "annotations": {"en": "Annotations (from Zotero)", "zh": "批注（来自 Zotero）"},
    "ai": {"en": "AI summary", "zh": "AI 摘要"},
}


def heading(section: str) -> str:
    return HEADINGS[section]["zh" if LANGUAGE == "zh" else "en"]


def heading_pattern(section: str) -> str:
    return "(?:" + "|".join(map(re.escape, HEADINGS[section].values())) + ")"
