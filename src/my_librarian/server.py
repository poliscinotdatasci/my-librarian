"""Local browse UI: a tiny JSON API plus one static page. Binds to 127.0.0.1 only."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import bibtex, config, index
from .config import INBOX, PAPERS, PDF_DIR, heading, heading_pattern

UI = Path(__file__).parent / "ui" / "index.html"
PDFJS = Path(__file__).parent / "ui" / "pdfjs"
MIME = {".html": "text/html; charset=utf-8", ".mjs": "text/javascript", ".js": "text/javascript", ".css": "text/css",
        ".wasm": "application/wasm", ".svg": "image/svg+xml", ".png": "image/png", ".gif": "image/gif",
        ".ftl": "text/plain; charset=utf-8", ".json": "application/json", ".bcmap": "application/octet-stream",
        ".pfb": "application/octet-stream", ".ttf": "font/ttf", ".icc": "application/octet-stream"}
SKIM = Path("/Applications/Skim.app")


def check_key(key: str) -> None:
    """Citekeys are folder names: refuse anything that could point outside the library."""
    if "/" in key or key.startswith(".") or not (PAPERS / key / "paper.md").is_file():
        raise ValueError(f"no entry {key!r}")


def pdf_path(key: str) -> Path | None:
    check_key(key)
    meta, _ = index.read_md(PAPERS / key / "paper.md")
    pdfs = meta.get("pdf") or []
    return PDF_DIR / Path(pdfs[0]).name if pdfs else None


def open_pdf(key: str, page: int | None) -> dict:
    path = pdf_path(key)
    if path is None:
        return {"ok": False, "error": "this entry has no PDF"}
    if page and SKIM.exists():
        script = """on run argv
            tell application "Skim"
                activate
                open POSIX file (item 1 of argv)
                go document 1 to page ((item 2 of argv) as integer) of document 1
            end tell
        end run"""
        subprocess.Popen(["osascript", "-e", script, str(path), str(int(page))])
        return {"ok": True, "jumped": True}
    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    return {"ok": True, "jumped": False}


def save_notes(key: str, text: str) -> None:
    check_key(key)
    card = PAPERS / key / "paper.md"
    s = card.read_text(encoding="utf-8")
    pat = re.compile(rf"(^## {heading_pattern('notes')}[^\n]*\n)(.*?)(?=^## |\Z)", re.M | re.S)
    if pat.search(s):
        s = pat.sub(lambda m: m.group(1) + "\n" + text.strip() + "\n\n", s, count=1)
    else:
        s = s.rstrip() + f"\n\n## {heading('notes')}\n\n" + text.strip() + "\n"
    card.write_text(s, encoding="utf-8")


def paper(key: str, q: str) -> dict:
    check_key(key)
    meta, body = index.read_md(PAPERS / key / "paper.md")
    ft = PAPERS / key / "fulltext.md"
    fmeta = index.read_md(ft)[0] if ft.exists() else {}
    sections, other = {}, []   # known sections by name; any further headings the owner added, in order
    for m in re.finditer(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", body, re.M | re.S):
        title, text = m.group(1).strip(), m.group(2).strip()
        name = next((s for s, names in config.HEADINGS.items() if title in names.values()), None)
        if name:
            sections[name] = text
        else:
            other.append([title, text])
    return {"meta": meta, "sections": sections, "other": other, "fulltext": fmeta, "hits": index.page_hits(key, q) if q else [],
            "bibtex": bibtex.entry(meta)}


class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass

    def _trusted(self) -> bool:
        """Only this app's own page may talk to the server. A matching Host header defeats DNS rebinding; a matching
        Origin stops other websites open in the browser from posting to it."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin.removeprefix("http://") in hosts)

    def do_GET(self):
        self._guard(self._get)

    def do_POST(self):
        self._guard(self._post)

    def _guard(self, handler) -> None:
        if not self._trusted():
            return self._json({"ok": False, "error": "forbidden"}, 403)
        try:
            handler()
        except (BrokenPipeError, ConnectionResetError):   # the viewer cancels range requests all the time
            pass
        except (KeyError, ValueError) as e:
            self._json({"ok": False, "error": str(e)}, 400)

    def _file(self, path: Path, ctype: str):
        """Serve a file with HTTP Range support (PDF.js fetches large PDFs in chunks)."""
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else size - int(b)
            end = int(b) if a and b else size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(1 << 20, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _get(self):
        u = urlparse(self.path)
        if u.path.startswith("/pdf/"):
            p = pdf_path(unquote(u.path[5:]))
            return self._file(p, "application/pdf") if p and p.exists() else self._json({"error": "no pdf"}, 404)
        if u.path.startswith("/pdfjs/"):
            p = (PDFJS / unquote(u.path[7:])).resolve()
            if PDFJS.resolve() in p.parents and p.is_file():
                return self._file(p, MIME.get(p.suffix, "application/octet-stream"))
            return self._json({"error": "not found"}, 404)
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/":
            data = UI.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/api/papers":
            self._json(index.search(qs.get("q", ""), view=qs.get("view", "")))
        elif u.path == "/api/paper":
            self._json(paper(qs["key"], qs.get("q", "")))
        elif u.path == "/api/facets":
            self._json(index.facets())
        elif u.path == "/api/config":
            self._json({"language": config.LANGUAGE, "links": config.LINKS, "inbox": str(INBOX),
                        "skim": SKIM.exists()})
        else:
            self._json({"error": "not found"}, 404)

    def _post(self):
        if self.path == "/api/upload":            # a PDF dropped onto the window goes to the inbox
            name = Path(unquote(self.headers.get("X-Filename", "dropped.pdf"))).name
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if not name.lower().endswith(".pdf") or not data.startswith(b"%PDF"):
                return self._json({"ok": False, "error": "not a PDF"}, 400)
            INBOX.mkdir(parents=True, exist_ok=True)
            dest, i = INBOX / name, 1
            while dest.exists():
                i += 1
                dest = INBOX / f"{Path(name).stem} ({i}).pdf"
            dest.write_bytes(data)
            return self._json({"ok": True, "name": dest.name})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/api/open":
            self._json(open_pdf(body["key"], body.get("page")))
        elif self.path == "/api/copy":            # system clipboard: reliable in both a browser and the app window
            subprocess.run(["pbcopy"], input=body.get("text", "").encode("utf-8"), check=False)
            self._json({"ok": True})
        elif self.path == "/api/delete":
            from .library import remove_entry
            try:
                r = remove_entry(body["key"], bool(body.get("trash_pdf")))
                bibtex.export()
                self._json(r)
            except Exception as e:
                self._json({"ok": False, "error": str(e)}, 400)
        elif self.path == "/api/notes":
            save_notes(body["key"], body["text"])
            index.upsert(body["key"])
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)


def make_server(port: int = 8765) -> ThreadingHTTPServer:
    """Bind the requested port, or any free one if it is taken."""
    config.require_library()
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def serve(port: int = 8765):
    httpd = make_server(port)
    print(f"My Librarian: http://127.0.0.1:{httpd.server_address[1]}")
    httpd.serve_forever()
