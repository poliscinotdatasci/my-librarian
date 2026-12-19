"""`lit` command line. Read commands take --json, so any AI agent can parse the output."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import bibtex, config, index, library


def _out(obj, as_json, fmt):
    print(json.dumps(obj, ensure_ascii=False, indent=1)) if as_json else fmt(obj)


def _read(key: str, name: str) -> tuple[dict, str]:
    path = library.PAPERS / key / name
    if "/" in key or not path.exists():
        raise ValueError(f"no {'full text' if name == 'fulltext.md' else 'entry'} for {key!r}")
    return index.read_md(path)


def _build_one(work: dict) -> tuple[str, str | None]:
    try:
        library.write_paper(work)
        return work["key"], None
    except Exception as e:  # one bad PDF must not stop a library-wide run
        return work["key"], repr(e)


def build(workers: int) -> None:
    """Full text for every entry that has a PDF but no fulltext yet, then the index and the .bib file."""
    from concurrent.futures import ProcessPoolExecutor
    todo = [w for k, w in config.read_registry().items()
            if w["pdfs"] and not (library.PAPERS / k / "fulltext.md").exists()]
    errors = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, (key, err) in enumerate(pool.map(_build_one, todo), start=1):
            if err:
                errors.append(key)
            print(f"[{i}/{len(todo)}] {key} {err or 'ok'}", flush=True)
    print(f"indexed {index.rebuild()} entries, wrote {bibtex.export()} to {config.BIB}")
    if errors:
        print(f"{len(errors)} PDFs could not be read: {', '.join(errors)}")


def cmd_setup(a):
    from . import setup
    if a.uninstall:
        return setup.uninstall()
    if a.print_mcp:
        return print(setup.mcp_json())
    full = lambda p: str(Path(p).expanduser().resolve()) if p else None
    given = {"library_dir": full(a.library_dir), "pdf_dir": full(a.pdf_dir), "inbox_dir": full(a.inbox_dir),
             "language": a.language}
    setup.write_config(**given)
    # folders are fixed when the program starts, so the rest runs in a fresh process that reads the new settings
    import subprocess
    flags = f"connect={not a.no_connect}, watch={not a.no_watch}, app={not a.no_app}"
    sys.exit(subprocess.run([sys.executable, "-c", f"from my_librarian import setup; setup.run({flags})"]).returncode)


def cmd_import(a):
    from . import importer
    if a.zotero and not (a.zotero / "zotero.sqlite").exists():
        raise ValueError(f"no zotero.sqlite in {a.zotero}; give the Zotero data folder: --zotero FOLDER")
    records = importer.run(a.bib, a.zotero, a.dry_run)
    if records is None:
        return
    for key, (work, bib, zot) in records.items():   # cards first: if the long part is interrupted, `lit build` resumes
        d = library.PAPERS / key
        d.mkdir(parents=True, exist_ok=True)
        (d / "paper.md").write_text(library.build_card(work | ({"needs_metadata": True} if work["origin"] == "orphan-pdf" else {}), bib, zot), encoding="utf-8")
    build(a.workers)
    print("Next: `lit enrich` (metadata for PDFs that have none) and `lit ocr` (scanned pages).")


def cmd_search(a):
    q = " ".join(a.query)
    rows = index.search(q, limit=a.limit)
    if a.pages:
        for r in rows:
            r["page_hits"] = index.page_hits(r["key"], q, limit=5)

    def fmt(rows):
        for r in rows:
            print(f"[{r['key']}] {r['title']} ({r['year']})  {r['hits']} matching pages")
            for h in r.get("page_hits", []):
                print(f"    p.{h['page']}{' (printed p.' + h['label'] + ')' if h['label'] else ''}: "
                      + re.sub(r"</?mark>", "**", h["snippet"]))
    _out(rows, a.json, fmt)


def cmd_show(a):
    meta, body = _read(a.key, "paper.md")
    _out({"meta": meta, "body": body}, a.json, lambda o: print(body))


def cmd_page(a):
    pages = {p: (label, t) for p, label, t in index.fulltext_pages(_read(a.key, "fulltext.md")[1])}
    out = [{"page": p, "label": pages[p][0], "text": pages[p][1]} for p in range(a.page, a.page + a.n) if p in pages]
    _out(out, a.json, lambda o: [print(f"<!-- page {x['page']} -->\n{x['text']}\n") for x in o])


def cmd_verify(a):
    """Is this quote really in the paper, and on which page? Exit code 1 if not."""
    found = index.find_quote(_read(a.key, "fulltext.md")[1], a.quote)

    def fmt(r):
        print("found: " + ", ".join(f"PDF p.{x['pdf_page']}" + (f" (printed p.{x['printed_page']})" if x["printed_page"] else "")
                                    for x in found) if found else "not found in the paper")
    _out({"key": a.key, "quote": a.quote, "found": bool(found), "pages": found}, a.json, fmt)
    sys.exit(0 if found else 1)


def cmd_rebuild(a):
    """Extract the full text again (saved OCR output is reused)."""
    works = config.read_registry()
    for key in a.keys:
        if key not in works or not works[key]["pdfs"]:
            raise ValueError(f"no entry with a PDF: {key!r}")
        digest = library.sha256(library.PDF_DIR / works[key]["pdfs"][0])
        (library.TEXT_RAW / f"{digest}.text.md").unlink(missing_ok=True)
        q = library.write_paper(works[key]).get("fulltext") or {}
        index.upsert(key)
        print(f"{key}: {q.get('pages')} pages, agreement with the PDF {q.get('coverage')}")


def cmd_ocr(a):
    from . import ocr
    if a.queue:
        jobs = ocr.queue()
        print(f"{len(jobs)} papers, {sum(j[0] for j in jobs)} pages without text")
    else:
        ocr.run()


def cmd_enrich(a):
    from . import enrich
    if not a.apply:
        for r in enrich.plan():
            print(f"{r['key']}: {r['action']} {r.get('title', '')[:80]}")
        print(f"Plan saved to {enrich.PLAN}. Apply it with `lit enrich --apply`.")
        return
    if not enrich.PLAN.exists():
        raise ValueError("run `lit enrich` first and look at its plan")
    print(enrich.apply(json.loads(enrich.PLAN.read_text(encoding="utf-8"))))
    print(f"indexed {index.rebuild()} entries, wrote {bibtex.export()} to {config.BIB}")


def cmd_metafix(a):
    from . import metafix
    print(metafix.run())
    bibtex.export()


def cmd_ingest(a):
    from . import ingest
    print("added", ingest.run())


def cmd_open(a):
    from . import server
    print(server.open_pdf(a.key, a.page))


def cmd_remove(a):
    print(library.remove_entry(a.key, a.trash_pdf))
    bibtex.export()


def cmd_rename(a):
    library.rename_entry(a.old, a.new)
    bibtex.export()
    print(f"{a.old} -> {a.new}")


def cmd_serve(a):
    from . import server
    server.serve(a.port)


def cmd_app(a):
    from . import app
    app.main()


def main():
    ap = argparse.ArgumentParser(prog="lit", description="My Librarian: a personal literature library for you and your AI")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def command(name, fn, help, *args):
        p = sub.add_parser(name, help=help, description=help)
        for flags, kw in args:
            p.add_argument(*flags, **kw)
        p.set_defaults(fn=fn)

    def arg(*flags, **kw):
        return flags, kw
    flag = dict(action="store_true")
    as_json, key = arg("--json", **flag), arg("key", metavar="citekey")

    command("setup", cmd_setup, "create the library and connect it to this computer (safe to run again)",
            arg("--library-dir", help="where the library lives (default: ~/My Librarian)"),
            arg("--pdf-dir", help="folder with your PDFs, if you already have one (default: <library>/pdfs)"),
            arg("--inbox-dir", help="folder to watch for new PDFs (default: <library>/Inbox)"),
            arg("--language", choices=["en", "zh"], help="language of cards and window (default: the system's)"),
            arg("--no-connect", help="do not register with Claude / Codex", **flag),
            arg("--no-watch", help="do not watch the inbox", **flag), arg("--no-app", help="do not create the app", **flag),
            arg("--print-mcp", help="only print the MCP settings, for other clients", **flag),
            arg("--uninstall", help="disconnect everything; the library stays", **flag))
    command("import", cmd_import, "start the library from an existing collection",
            arg("--bib", type=Path, help="a BibTeX file (e.g. a Mendeley or Zotero export)"),
            arg("--zotero", type=Path, nargs="?", const=Path.home() / "Zotero", help="the Zotero data folder (default: ~/Zotero)"),
            arg("--dry-run", help="only match and report", **flag), arg("--workers", type=int, default=4))
    command("build", lambda a: build(a.workers), "make missing full texts (resumes an interrupted import), index, .bib",
            arg("--workers", type=int, default=4))
    command("ingest", cmd_ingest, "process the PDFs in the inbox now")
    command("enrich", cmd_enrich, "look up metadata for imported PDFs that have none", arg("--apply", **flag))
    command("metafix", cmd_metafix, "fill empty metadata fields from Crossref/OpenAlex")
    command("ocr", cmd_ocr, "read scanned pages with Apple Vision (macOS)",
            arg("--queue", help="only show how much there is to do", **flag))
    command("search", cmd_search, "search metadata, notes and full text", arg("query", nargs="+"),
            arg("--limit", type=int, default=20), arg("--pages", help="also show matching pages", **flag), as_json)
    command("show", cmd_show, "print a paper's card", key, as_json)
    command("page", cmd_page, "print pages of the full text", key, arg("page", type=int), arg("-n", type=int, default=1), as_json)
    command("verify", cmd_verify, "check that a quotation is in the paper", key, arg("quote"), as_json)
    command("open", cmd_open, "open the PDF", key, arg("-p", "--page", type=int))
    command("rename", cmd_rename, "change a citekey", arg("old"), arg("new"))
    command("remove", cmd_remove, "take an entry out of the library", key,
            arg("--trash-pdf", help="also move its PDF to the Trash", **flag))
    command("rebuild", cmd_rebuild, "extract the full text of these papers again", arg("keys", nargs="+", metavar="citekey"))
    command("index", lambda a: print("indexed", index.rebuild()), "rebuild the search index")
    command("bib", lambda a: print("exported", bibtex.export(), "entries to", config.BIB), "write library.bib")
    command("serve", cmd_serve, "browse the library in a web browser", arg("--port", type=int, default=8765))
    command("app", cmd_app, "browse the library in its own window")
    a = ap.parse_args()
    try:
        if a.cmd != "setup":
            config.require_library()
        a.fn(a)
    except (ValueError, OSError) as e:
        sys.exit(f"lit: {e}")


if __name__ == "__main__":
    main()
