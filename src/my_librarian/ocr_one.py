"""OCR one paper's scanned pages in a fresh process (python -m my_librarian.ocr_one KEY PDF DIGEST PAGES_JSON).

Once a Vision request fails, the Vision engine stays broken for the rest of that process (macOS 27), so the
OCR runner gives every paper its own short-lived process."""
import json
import sys

from .ocr import _vision_one

if __name__ == "__main__":
    key, pdf, digest, pages = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
    k, n, err = _vision_one((key, pdf, digest, pages))
    print(json.dumps({"key": k, "pages": n, "error": err}), flush=True)
    sys.exit(1 if err else 0)
