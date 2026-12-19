"""Every test run uses its own throw-away settings folder and library; the user's own are never touched."""
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

BASE = Path(tempfile.mkdtemp(prefix="my-librarian-test-"))
os.environ["MY_LIBRARIAN_HOME"] = str(BASE / "home")
(BASE / "home").mkdir()
(BASE / "home/config.json").write_text(json.dumps({"library_dir": str(BASE / "lib"), "language": "en"}))

from my_librarian import config, ingest, setup  # noqa: E402  (settings are read on import)

TEXT = "Contract enforcement and informal institutions shape how firms invest when courts are weak. "


def make_pdf(path: Path, title: str, pages=(TEXT, "Second page about relational governance in supply chains. ")) -> Path:
    import pymupdf
    doc = pymupdf.open()
    for i, body in enumerate(pages):
        p = doc.new_page()
        if i == 0:
            p.insert_text((72, 80), title, fontsize=18)
        p.insert_textbox((72, 110, 520, 700), body * 6, fontsize=11)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


@pytest.fixture(autouse=True)
def library(monkeypatch):
    assert str(config.ROOT).startswith(str(BASE))
    for p in (config.ROOT, config.INDEX, config.TEXT_RAW):
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    setup.create_folders()
    monkeypatch.setattr(ingest, "notify", lambda *a: None)
    monkeypatch.setattr(ingest, "fetch_json", lambda url, tries=5: None)   # no network
    monkeypatch.setattr(ingest.time, "sleep", lambda s: None)
    return config.ROOT


def pytest_unconfigure():
    shutil.rmtree(BASE, ignore_errors=True)
