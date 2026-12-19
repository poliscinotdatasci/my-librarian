import json
import sqlite3
import threading
import urllib.error
import urllib.request

import pytest
from conftest import make_pdf

from my_librarian import bibtex, config, index, ingest, library, mcp_server, server, setup

RECORD = {"title": ["Informal Institutions and Firm Investment"], "DOI": "10.1234/abcdefg", "type": "journal-article",
          "author": [{"family": "Müller", "given": "Ana"}, {"family": "Okafor", "given": "Ben"}],
          "issued": {"date-parts": [[2020]]}, "container-title": ["Journal of Examples"]}


@pytest.fixture
def paper(monkeypatch):
    monkeypatch.setattr(ingest, "identify", lambda pdf: RECORD)
    make_pdf(config.INBOX / "download.pdf", RECORD["title"][0])
    assert ingest.run() == 1
    return "Muller2020"


def test_inbox_to_search(paper):
    meta, _ = index.read_md(config.PAPERS / paper / "paper.md")
    assert meta["authors"] == ["Müller, Ana", "Okafor, Ben"] and meta["pdf"] == ["Müller, Okafor_2020.pdf"]
    assert (config.PDF_DIR / meta["pdf"][0]).exists() and not (config.INBOX / "download.pdf").exists()
    hit = mcp_server.search_library("relational governance")[0]
    assert hit["citekey"] == paper and [h["pdf_page"] for h in hit["hits"]] == [2]
    assert "courts are weak" in mcp_server.read_pages(paper, 1, 1)[0]["text"].replace("\n", " ")
    assert "@article{Muller2020," in config.BIB.read_text()


def test_duplicates_are_parked(paper, monkeypatch):
    make_pdf(config.INBOX / "again.pdf", RECORD["title"][0], ("Another file of the same work. ",))
    assert ingest.run() == 0
    assert (ingest.DUPES / "again.pdf").exists() and len(list(config.PAPERS.iterdir())) == 1


def test_unidentified_pdf_is_flagged():
    make_pdf(config.INBOX / "scan 1999.pdf", "Some Unknown Working Paper Title")
    assert ingest.run() == 1
    assert [r["key"] for r in index.search(view="needsmeta")] == ["Unknown1999"]
    library.rename_entry("Unknown1999", "Doe1999")
    assert index.search("governance")[0]["key"] == "Doe1999"


def test_verify_quote(paper):
    assert mcp_server.verify_quote(paper, "Informal institutions shape how firms invest")["pages"][0]["pdf_page"] == 1
    assert not mcp_server.verify_quote(paper, "courts are strong")["found"]
    assert not mcp_server.verify_quote(paper, " … ")["found"]
    with pytest.raises(ValueError):
        mcp_server.get_paper("../../secrets")


def test_chinese_search(paper):
    server.save_notes(paper, "产业政策与地方政府")
    index.upsert(paper)
    assert index.search("地方政府")[0]["key"] == paper
    assert "产业政策" in mcp_server.get_paper(paper)["card"]


def test_cards_in_either_language_are_read(paper):
    card = config.PAPERS / paper / "paper.md"
    card.write_text(card.read_text().replace("## My notes", "## 我的笔记"))
    server.save_notes(paper, "kept in place")
    assert server.paper(paper, "")["sections"]["notes"] == "kept in place" and "## My notes" not in card.read_text()


def test_remove_keeps_pdf(paper):
    r = library.remove_entry(paper)
    assert (config.PDF_DIR / r["pdf_kept"][0]).exists() and not index.search("governance")


def zotero(folder):
    """A minimal Zotero data folder with one item, one stored PDF, one note and one highlight."""
    make_pdf(folder / "storage/ATT1/paper.pdf", "Zotero Paper on Courts")
    con = sqlite3.connect(folder / "zotero.sqlite")
    con.executescript("""
        create table itemTypes(itemTypeID integer, typeName text); insert into itemTypes values (1,'journalArticle'),(2,'attachment'),(3,'note'),(4,'annotation');
        create table items(itemID integer, key text, itemTypeID integer); insert into items values (1,'ITEM1',1),(2,'ATT1',2),(3,'NOTE1',3),(4,'ANN1',4);
        create table deletedItems(itemID integer);
        create table fields(fieldID integer, fieldName text); insert into fields values (1,'title'),(2,'date'),(3,'DOI'),(4,'extra');
        create table itemDataValues(valueID integer, value text); insert into itemDataValues values (1,'Zotero Paper on Courts'),(2,'2015-03-00 2015'),(3,'10.5555/zotero.1'),(4,'Citation Key: roe_courts');
        create table itemData(itemID integer, fieldID integer, valueID integer); insert into itemData values (1,1,1),(1,2,2),(1,3,3),(1,4,4);
        create table creators(creatorID integer, firstName text, lastName text); insert into creators values (1,'Jane','Roe');
        create table itemCreators(itemID integer, creatorID integer, orderIndex integer); insert into itemCreators values (1,1,0);
        create table tags(tagID integer, name text); insert into tags values (1,'courts');
        create table itemTags(itemID integer, tagID integer); insert into itemTags values (1,1);
        create table itemAttachments(itemID integer, parentItemID integer, linkMode integer, contentType text, path text);
        insert into itemAttachments values (2,1,0,'application/pdf','storage:paper.pdf');
        create table itemNotes(itemID integer, parentItemID integer, note text); insert into itemNotes values (3,1,'<p>My Zotero note</p>');
        create table itemAnnotations(itemID integer, parentItemID integer, type integer, text text, comment text, color text, pageLabel text, position text);
        insert into itemAnnotations values (4,2,1,'courts are weak','important','#ff0','1','{"pageIndex":0}');
    """)
    con.commit()
    con.close()


def test_import(tmp_path, monkeypatch):
    from my_librarian import cli
    linked = make_pdf(tmp_path / "Mendeley Files/Smith.pdf", "Linked Paper")
    make_pdf(config.PDF_DIR / "Lee_2011.pdf", "Named Paper")
    make_pdf(config.PDF_DIR / "Nobody_1990.pdf", "Orphan Paper")
    bib = tmp_path / "lib.bib"
    bib.write_text(f"""@article{{Smith2010, title={{Linked Paper}}, author={{Smith, Al}}, year={{2010}}, doi={{10.5555/smith.10}}, annote={{my note}}, file={{:{str(linked).lstrip('/')}:pdf}}}}
@article{{Smith2010b, title={{Linked paper}}, author={{Smith, Al}}, year={{2010}}, doi={{10.5555/smith.10}}}}
@book{{Lee2011, title={{Named Paper}}, author={{Lee, Bo}}, year={{2011}}}}""")
    zotero(tmp_path / "Zotero")
    monkeypatch.setattr("sys.argv", ["lit", "import", "--bib", str(bib), "--zotero", str(tmp_path / "Zotero"), "--workers", "1"])
    cli.main()
    works = config.read_registry()
    assert set(works) == {"Smith2010", "Lee2011", "roe_courts", "Nobody1990"}
    assert works["Smith2010"]["aliases"] == ["Smith2010b"] and all(w["pdfs"] for w in works.values())
    assert linked.exists()                                   # sources are only read
    card = (config.PAPERS / "roe_courts/paper.md").read_text()
    assert "My Zotero note" in card and "courts are weak" in card and "Roe, Jane" in card
    assert "my note" in (config.PAPERS / "Smith2010/paper.md").read_text()
    assert "@article{Smith2010b," in config.BIB.read_text()
    assert len(index.search("relational governance")) == 4
    with pytest.raises(SystemExit):                          # never overwrites a library
        cli.main()


def test_server_refuses_other_sites(paper):
    httpd = server.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(path, data=None, **headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data, headers)) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
    try:
        assert json.loads(call("/api/papers?q=governance")[1])[0]["key"] == paper
        assert call(f"/pdf/{paper}")[1].startswith(b"%PDF")
        delete = json.dumps({"key": paper}).encode()
        assert call("/api/delete", delete, Origin="https://evil.example")[0] == 403
        assert call("/api/papers", Host="evil.example")[0] == 403
        assert call("/api/paper?key=../../x")[0] == 400
        assert call("/api/delete", delete, Origin=base)[0] == 200
    finally:
        httpd.shutdown()


def test_claude_desktop_config_is_merged(tmp_path, monkeypatch):
    f = tmp_path / "Claude/claude_desktop_config.json"
    monkeypatch.setattr(setup, "DESKTOP_CONFIG", f)
    assert setup._edit_desktop_config(setup.mcp_entry()) == "not installed"
    f.parent.mkdir()
    f.write_text('{"theme": "dark", "mcpServers": {"other": {"command": "x"}}}')
    setup._edit_desktop_config(setup.mcp_entry())
    c = json.loads(f.read_text())
    assert c["theme"] == "dark" and set(c["mcpServers"]) == {"other", "my-librarian"}
    setup._edit_desktop_config(None)
    assert set(json.loads(f.read_text())["mcpServers"]) == {"other"}
    f.write_text('{"mcpServers": {"my-librarian": {"command": "someone-elses"}}}')
    assert "left alone" in setup._edit_desktop_config(setup.mcp_entry())
