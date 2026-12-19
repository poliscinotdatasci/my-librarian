"""OCR for scanned pages with Apple Vision, the text recogniser built into macOS (local, free, about half a second a page).

It returns plain lines of text: searchable and page-exact, without table structure. Results are kept in
library/.raw/<sha256>.ocr.vision.md, so a long run can stop and resume.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from . import config, index, library
from .config import OCR_LANGUAGES, OCR_RAW


def refresh(key: str) -> None:
    """Rebuild one paper's fulltext from the cached text and OCR output, then re-index it. The card is untouched."""
    library.write_paper(config.read_registry()[key])
    index.upsert(key)


def vision_ocr_page(page, dpi: int = 200) -> str:
    import Quartz
    import Vision
    from Foundation import NSData
    png = page.get_pixmap(dpi=dpi).tobytes("png")
    src = Quartz.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(png, len(png)), None)
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    if OCR_LANGUAGES:
        req.setRecognitionLanguages_(OCR_LANGUAGES)
    else:
        req.setAutomaticallyDetectsLanguage_(True)
    req.setUsesLanguageCorrection_(True)
    if img is None:
        raise RuntimeError("could not render page image")
    ok, err = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None).performRequests_error_([req], None)
    if not ok:   # a failed request must not be recorded as "no text on this page"
        raise RuntimeError(f"Vision request failed: {err}")
    lines = []
    for o in req.results() or []:
        b = o.boundingBox()
        lines.append((round(1 - b.origin.y - b.size.height, 3), b.origin.x, o.topCandidates_(1)[0].string()))
    return "\n".join(t for _, _, t in sorted(lines))


NO_TEXT = "<!-- OCR: no recognisable text on this page (blank page, image or figure) -->"


def _vision_one(args) -> tuple[str, int, str | None]:
    key, pdf, digest, pages = args
    import pymupdf
    OCR_RAW.mkdir(parents=True, exist_ok=True)
    out = OCR_RAW / f"{digest}.ocr.vision.md"
    try:
        done = {}
        if out.exists():   # resume a partly finished book
            done = {i: t for i, t in enumerate(library.split_pages(out.read_text(encoding="utf-8"))) if t}
        with pymupdf.open(pdf) as doc:
            n = len(doc)
            texts = [done.get(i, "") for i in range(n)]
            for k, p in enumerate(pages):
                if not texts[p - 1]:
                    t = ""
                    for attempt in range(5):          # the Neural Engine can fail or return nothing when busy
                        try:
                            t = vision_ocr_page(doc[p - 1]).strip()
                        except RuntimeError:
                            if attempt == 4:
                                raise
                            t = ""
                        if t:
                            break
                        time.sleep(1.0 * (attempt + 1))
                    texts[p - 1] = t or NO_TEXT
                if k % 50 == 49:
                    out.write_text(library.join_pages(texts), encoding="utf-8")
        out.write_text(library.join_pages(texts), encoding="utf-8")
        refresh(key)
        return key, len(pages), None
    except Exception as e:
        return key, 0, repr(e)


def queue() -> list[tuple]:
    """(pages, citekey, pdf, sha256, page numbers) for every paper with pages that have no text layer, shortest first."""
    jobs = []
    for d in library.PAPERS.iterdir():
        ft = d / "fulltext.md"
        if not ft.exists():
            continue
        meta, _ = index.read_md(ft)
        q = meta["quality"]
        pages = list(range(1, q["pages"] + 1)) if q["needs_ocr"] == "all" else list(q["needs_ocr"] or [])
        if pages:
            jobs.append((len(pages), d.name, str(library.PDF_DIR / Path(meta["pdf"]).name), meta["pdf_sha256"], pages))
    return sorted(jobs)


def run(only: set[str] | None = None) -> None:
    """OCR everything in the queue (or only the given citekeys), one paper at a time: concurrent Vision requests fail on recent macOS."""
    if sys.platform != "darwin":
        raise SystemExit("OCR uses Apple Vision and only works on macOS.")
    jobs = [j for j in queue() if only is None or j[1] in only]
    if not jobs:
        return
    total = sum(j[0] for j in jobs)
    print(f"OCR: {len(jobs)} papers, {total} pages", flush=True)
    t0, done = time.time(), 0
    for n, key, pdf, digest, pages in jobs:
        err = None
        for _ in range(3):   # a fresh process each try: a failed Vision request poisons its process
            r = subprocess.run([sys.executable, "-m", "my_librarian.ocr_one", key, pdf, digest, json.dumps(pages)],
                               capture_output=True, text=True)
            try:
                err = json.loads((r.stdout.strip().splitlines() or [""])[-1]).get("error")
            except ValueError:
                err = (r.stderr or "no output")[-200:]
            if not err:
                break
        done += 0 if err else n
        rate = done / max(1, time.time() - t0) * 60
        print(f"[{done}/{total} pages, {rate:.0f}/min] {key} {'FAILED ' + err[:160] if err else 'ok'}", flush=True)
