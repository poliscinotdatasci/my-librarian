# My Librarian

<p align="center">
  <a href="https://github.com/poliscinotdatasci/my-librarian/releases/latest"><img src="https://img.shields.io/badge/%E2%AC%87%20%E4%B8%8B%E8%BD%BD%20DMG%20%C2%B7%20Download%20for%20Mac-2563EB?style=for-the-badge" alt="⬇ 下载 DMG · Download for Mac" height="48"></a>
  <br>
  <sub>Apple silicon (M1 or newer) · macOS 14 or later</sub>
</p>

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

**[⬇︎ Download the latest release](../../releases/latest)** (the `.dmg` file). You need a Mac with Apple silicon (M1 or newer) and macOS 14 or later.

1. Open the `.dmg` and drag **My Librarian** into Applications.
2. Open it from Applications. The first time, macOS blocks it, because the app is not signed with a paid Apple certificate:
   - Click **Done** on the warning (do *not* move it to the Trash), open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.
   - If it still does not open, or is called "damaged", run this in Terminal and open it again:
     ```bash
     xattr -cr "/Applications/My Librarian.app"
     ```
3. Click **Set Up**. The app creates your library in `~/My Librarian`, starts watching its `Inbox` folder, and connects to Claude Desktop, Claude Code and Codex, whichever you have. Existing settings are kept.

Restart Claude Desktop, drop a PDF into the inbox (or onto the app's window), and ask about it.

<details>
<summary>Install from Terminal instead</summary>

```bash
curl -LsSf https://raw.githubusercontent.com/poliscinotdatasci/my-librarian/main/install.sh | bash
```

This installs the program with [uv](https://docs.astral.sh/uv/) (and uv itself, if needed), puts the app into the Applications folder of your home folder, and runs the same setup. macOS does not block it. Options go at the end, e.g. `| bash -s -- --library-dir ~/Dropbox/Library --pdf-dir ~/Papers`. If Terminal does not find `lit`, open a new window.

</details>

### The command line

Importing and a few other jobs use the command `lit`. If you installed from the `.dmg`, make it available first, and then open a new Terminal window:

```bash
echo 'alias lit="/Applications/My\ Librarian.app/Contents/MacOS/lit"' >> ~/.zshrc
```

To use other folders, run e.g. `lit setup --library-dir ~/Dropbox/Library`.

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

`~/Library/Application Support/My Librarian/config.json`; all keys are optional.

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
- Intel Macs, Windows and Linux are not supported. Search and the MCP server may run on Linux; OCR, the app and the inbox watcher do not.

## Uninstall

```bash
lit setup --uninstall
```

Then move the app to the Trash or, if you installed from Terminal, run `uv tool uninstall my-librarian`.

Your library folder stays where it is.

## Development

```bash
uv run --extra app --group dev pytest
```

Tests use a temporary library and no network. `macos/build_dmg.sh` builds the `.dmg`.

## License

Copyright © 2026 Shengqiao Lin. Licensed under the [GNU Affero General Public License v3.0 or later](LICENSE), in line with [PyMuPDF](https://github.com/pymupdf/PyMuPDF), which does the PDF extraction. The bundled [PDF.js](https://mozilla.github.io/pdf.js/) is under the Apache License 2.0; its license files are in `src/my_librarian/ui/pdfjs`.
