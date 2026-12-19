# My Librarian

<p align="center">
  <a href="https://github.com/poliscinotdatasci/my-librarian/releases/latest"><img src="https://img.shields.io/badge/%E2%AC%87%20%E4%B8%8B%E8%BD%BD%20DMG-2563EB?style=for-the-badge" alt="⬇ 下载 DMG" height="48"></a>
  <br>
  <sub>Apple 芯片（M1 或更新） · macOS 14 或更高版本</sub>
</p>

[English](README.md)

Mac 上的个人文献库。Claude（以及 Codex 和其他支持 MCP 的 AI 应用）可以直接检索、阅读你的论文，并且**按页码引用**。

把 PDF 放进一个文件夹，My Librarian 会自动识别、归档、逐页提取全文并建立索引。然后直接问 AI：

> 我的文献库里，关于非正式制度和企业投资有哪些研究？请标注页码。

AI 会检索你自己的论文全文，读相关的页，用 `[Muller2020, p.12]` 的形式标注出处，还能在引用原话之前核对这句话是否真的在 PDF 里。

- **以原文为据**：每页文字都对应 PDF 的页码；能推断出印刷页码时也会标上。
- **普通文件**：每篇文献是一个文件夹，里面两个 Markdown 文件。不用这个软件，笔记也照样能读。
- **存在本地**：PDF、全文、索引和 OCR 都在你的 Mac 上，详见[隐私](#隐私)。
- **适合 LaTeX**：自动维护 `library.bib`，导入时保留原有的引用键。
- **支持中英文**：可以用中文检索，也能识别中文扫描件。

## 安装

**[⬇︎ 下载最新版](../../releases/latest)**（`.dmg` 文件）。需要 Apple 芯片的 Mac（M1 或更新），macOS 14 或更高版本。

1. 打开 `.dmg`，把 **My Librarian** 拖进“应用程序”。
2. 从“应用程序”里打开它。本软件没有 Apple 付费签名，第一次会被 macOS 拦下：
   - 在提示里点“完成”（**不要**移到废纸篓），打开“系统设置 → 隐私与安全性”，往下找到 My Librarian，点“仍要打开”。
   - 如果还是打不开，或提示“已损坏”，在终端运行下面这行，再重新打开：
     ```bash
     xattr -cr "/Applications/My Librarian.app"
     ```
3. 点“开始设置”。应用会在 `~/My Librarian` 建好文献库，开始监视其中的 `Inbox` 文件夹，并接上你已安装的 Claude 桌面版、Claude Code 和 Codex，原有设置不变。

重启 Claude 桌面版，往 Inbox 里（或应用窗口上）放一个 PDF，就可以提问了。

<details>
<summary>也可以用终端安装</summary>

```bash
curl -LsSf https://raw.githubusercontent.com/poliscinotdatasci/my-librarian/main/install.sh | bash
```

它用 [uv](https://docs.astral.sh/uv/) 安装程序（没有 uv 会一并装上），把应用放进个人文件夹的“应用程序”，并完成同样的设置，不会被 macOS 拦下。选项加在末尾，例如 `| bash -s -- --library-dir ~/Dropbox/Library --pdf-dir ~/Papers`。如果终端提示找不到 `lit`，新开一个窗口即可。

</details>

### 命令行

导入文献等少数操作要用到 `lit` 命令。如果是用 `.dmg` 安装的，先运行下面这行，然后新开一个终端窗口：

```bash
echo 'alias lit="/Applications/My\ Librarian.app/Contents/MacOS/lit"' >> ~/.zshrc
```

想换文件夹，运行例如 `lit setup --library-dir ~/Dropbox/Library`。

## 导入已有的文献

请在文献库还是空的时候先做这一步：

```bash
lit import --zotero --dry-run
```

```bash
lit import --zotero
```

- `--zotero` 读取 `~/Zotero`（也可以指定文件夹）：元数据、标签、笔记、高亮和 PDF。
- `--bib library.bib` 读取 BibTeX 文件，例如从 Mendeley 导出的，其中链接的 PDF 会复制进来。两个选项可以一起用。
- 只有一个装 PDF 的文件夹：先运行 `lit setup --pdf-dir /文件夹路径`，再运行 `lit import`，文件留在原处使用。

原始文件只读不改。文献多时需要一些时间，中断后运行 `lit build` 可以继续。导入之后，

```bash
lit enrich
```

会为没有元数据的 PDF 查找信息并列出计划，`lit enrich --apply` 才会执行。`lit ocr` 识别扫描页。

## AI 能做什么

| MCP 工具 | 用途 |
|---|---|
| `search_library` | 检索元数据、笔记和全文，返回命中的页 |
| `get_paper` | 元数据、摘要、你的笔记和批注 |
| `read_pages` | 读取指定页的文字 |
| `verify_quote` | 核对一句引文是否在原文里、在哪一页 |
| `open_pdf` | 打开 PDF（装有 [Skim](https://skim-app.sourceforge.io) 时可跳到指定页） |

这些工具都不会改动文献库。其他 MCP 应用的配置可以用 `lit setup --print-mcp` 查看。

## 文件怎么存放

```
~/My Librarian/
  Inbox/                          把 PDF 放这里
  pdfs/                           PDF，按 作者_年份.pdf 命名
  library/papers/Muller2020/
    paper.md                      元数据、摘要、你的笔记
    fulltext.md                   带页码标记的全文
  library.bib                     自动生成
```

- 库里已有的 PDF 会移到 `Inbox/_already in library`，7 天后移到废纸篓。
- 识别不出来的 PDF 也会入库、可以检索。补全它的 `paper.md` 后运行 `lit index` 和 `lit bib`。`lit rename 旧键 新键` 可以改引用键。
- 文献库可以放在同步盘里（Dropbox、iCloud）。索引不同步，用 `lit index` 重建。

## 设置

设置文件是 `~/Library/Application Support/My Librarian/config.json`，所有项都可以不填。

| 项 | 含义 |
|---|---|
| `library_dir`、`pdf_dir`、`inbox_dir` | 各个文件夹（改后运行 `lit setup`） |
| `language` | `en` 或 `zh`：新卡片和应用的语言 |
| `ocr_languages` | 扫描件的语言，例如 `["zh-Hans", "en-US"]`；默认逐页自动判断 |
| `openalex_key_file` | 存放 [OpenAlex](https://openalex.org) API key 的文本文件，可以提高识别率（也可设环境变量 `OPENALEX_API_KEY`） |
| `links` | 缺 PDF 时去哪里找，例如学校图书馆的代理，写法见[英文说明](README.md#settings) |

## 隐私

- 为了查找元数据，新 PDF 的 DOI 或标题会发送给 [Crossref](https://www.crossref.org) 和 OpenAlex，PDF 本身不会上传。
- 你向 AI 提问时，它读到的段落会发送给该 AI 的服务商，和聊天里的其他内容一样。
- 应用的本地服务只接受本机、且只接受它自己页面的访问。
- 没有任何使用统计。

## 局限

- OCR 和复杂表格的文字可能有错。工具会标出这类页面，数字请对照 PDF 核实。
- 元数据是自动匹配的，有时会错，尤其是书、书的章节和没有 DOI 的文献。
- 不支持 Intel 芯片的 Mac、Windows 和 Linux。检索和 MCP 在 Linux 上或许能运行，OCR、应用窗口和文件夹监视不能。

## 卸载

```bash
lit setup --uninstall
```

然后把应用移到废纸篓；用终端安装的则运行 `uv tool uninstall my-librarian`。

文献库文件夹会留在原处。

## 许可

版权所有 © 2026 Shengqiao Lin。采用 [GNU AGPL v3.0 或更新版本](LICENSE)，与负责提取 PDF 的 [PyMuPDF](https://github.com/pymupdf/PyMuPDF) 一致。内置的 [PDF.js](https://mozilla.github.io/pdf.js/) 采用 Apache 2.0 许可。
