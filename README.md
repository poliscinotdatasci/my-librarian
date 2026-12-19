# My Librarian

[中文说明](README.zh.md)

A personal literature library for your Mac that Claude (and Codex, or any other MCP client) can search, read and cite **by page**.

Drop a PDF into a folder. My Librarian identifies it, files it, extracts its text page by page and indexes it. Then ask your AI:

> What does my library say about informal institutions and firm investment? Cite pages.

The assistant searches the full text of your own papers, reads the relevant pages, cites them as `[Muller2020, p.12]`, and can check that a quotation is really in the PDF before showing it to you.

- **Evidence first.** Every page of text is tied to its PDF page, and to the printed page number when it can be worked out.
- **Plain files.** Each paper is a folder with two Markdown files. Your notes stay readable without this program.
- **Local.** PDFs, text, index and OCR stay on your Mac. See [Privacy](#privacy).
- **LaTeX-friendly.** A `library.bib` is kept up to date, and existing citekeys survive an import.
- **English and Chinese**, including search in Chinese and OCR of Chinese scans.

## Install

You need a Mac with macOS 13 or later. Open Terminal and paste:

```bash
curl -LsSf https://raw.githubusercontent.com/poliscinotdatasci/my-librarian/main/install.sh | bash
```

This installs the program (and [uv](https://docs.astral.sh/uv/), which manages its Python, if you do not have it) and then runs `lit setup`, which

1. creates your library in `~/My Librarian`,
2. watches `~/My Librarian/Inbox`, so PDFs dropped there are added by themselves,
3. puts a **My Librarian** app in the Applications folder of your home folder,
4. connects the library to Claude Desktop, Claude Code and Codex, whichever you have. Existing settings are kept.

Restart Claude Desktop, drop a PDF into the inbox, and ask about it.

To choose other folders, add options at the end: `| bash -s -- --library-dir ~/Dropbox/Library --pdf-dir ~/Papers`. You can also run `lit setup` again at any time. If Terminal does not find `lit`, open a new window.

## Bring in an existing collection

Do this first, while the library is still empty:

```bash
lit import --zotero --dry-run
```

```bash
lit import --zotero
```

- `--zotero` reads `~/Zotero` (or the folder you name): metadata, tags, notes, highlights and PDFs.
- `--bib library.bib` reads a BibTeX export, for example from Mendeley. Linked PDFs are copied in. Both options can be combined.
- A folder of PDFs: run `lit setup --pdf-dir /path/to/folder`, then `lit import`. The files are used where they are.

Your originals are only read. Large collections take a while; if the import is interrupted, `lit build` continues it. Afterwards:

```bash
lit enrich
```

looks up PDFs that came without metadata and shows a plan; `lit enrich --apply` carries it out. `lit ocr` reads scanned pages.

## What the AI can do

| MCP tool | Purpose |
|---|---|
| `search_library` | search metadata, notes and full text; returns matching pages |
| `get_paper` | metadata, abstract, your notes and annotations |
| `read_pages` | the text of given pages |
| `verify_quote` | check that a quotation is in the paper, and on which page |
| `open_pdf` | open the PDF for you (at the page, if you have [Skim](https://skim-app.sourceforge.io)) |

None of these tools changes your library. For another MCP client, `lit setup --print-mcp` prints the settings.

## How papers are stored

```
~/My Librarian/
  Inbox/                          drop PDFs here
  pdfs/                           the PDFs, named Author_Year.pdf
  library/papers/Muller2020/
    paper.md                      metadata, abstract, your notes
    fulltext.md                   the text, with page markers
  library.bib                     generated
```

- A PDF that is already in the library goes to `Inbox/_already in library`, and after 7 days to the Trash.
- A PDF that could not be identified is still added and searchable. Fill in its `paper.md`, then run `lit index` and `lit bib`. `lit rename OLD NEW` changes a citekey.
- The library folder may be synced (Dropbox, iCloud). The index is not synced; `lit index` rebuilds it.

## Settings

`~/.my-librarian/config.json`; all keys are optional.

| Key | Meaning |
|---|---|
| `library_dir`, `pdf_dir`, `inbox_dir` | folders (after changing them, run `lit setup`) |
| `language` | `en` or `zh`: new cards and the app |
| `ocr_languages` | languages for scans, e.g. `["fr-FR", "en-US"]`; by default detected for each page |
| `openalex_key_file` | a text file with your [OpenAlex](https://openalex.org) API key, for better lookups (or set `OPENALEX_API_KEY`) |
| `links` | where to look for a missing PDF, such as your university library's proxy |

```json
{
  "links": [
    {"label": "My library", "url": "https://proxy.example.edu/login?url=https://doi.org/{doi}"},
    {"label": "Google Scholar", "url": "https://scholar.google.com/scholar?q={title}"}
  ]
}
```

## Privacy

- To find metadata, the DOI or title of a new PDF is sent to [Crossref](https://www.crossref.org) and OpenAlex. The PDF itself never is.
- When you ask an AI about your library, the passages it reads go to that AI's provider, as with anything else in the chat.
- The app's server accepts connections only from your own computer and only from its own page.
- There is no telemetry.

## Limits

- Text from OCR and from complex tables can contain errors. The tools flag such pages; check numbers against the PDF.
- Metadata is matched automatically and is sometimes wrong, above all for books, chapters and works without a DOI.
- Windows and Linux are not supported. Search and the MCP server may run there; OCR, the app and the inbox watcher do not.

## Uninstall

```bash
lit setup --uninstall
```

```bash
uv tool uninstall my-librarian
```

Your library folder stays where it is.

## Development

```bash
uv run --extra app --group dev pytest
```

Tests use a temporary library and no network.

## License

Copyright © 2026 Shengqiao Lin. Licensed under the [GNU Affero General Public License v3.0 or later](LICENSE), in line with [PyMuPDF](https://github.com/pymupdf/PyMuPDF), which does the PDF extraction. The bundled [PDF.js](https://mozilla.github.io/pdf.js/) is under the Apache License 2.0; its license files are in `src/my_librarian/ui/pdfjs`.
