# PaperWeave

[简体中文](README.md) · [Releases](https://github.com/panandicoding/PaperWeave/releases) · [Security](SECURITY.md) · [License](LICENSE)

A local bilingual workspace for researchers writing in English and Chinese. Edit paired paragraphs, review suggested rewrites sentence by sentence, save manuscript snapshots and export tracked changes to Word.

![Bilingual workspace with chapter navigation](docs/screenshots/workspace.png)

## Start

- **Windows x64** — Pick the MSI or unpack the entire portable ZIP and run `PaperWeave.exe`. Keep the launcher open. Data lives in `%LOCALAPPDATA%\PaperWeave\data`. No Python installation is needed.
- **Chrome / Edge** — Unzip the extension package and load the folder containing `manifest.json` in developer mode. Edit excerpts offline or send them to a running local workspace on its displayed port. The extension UI is in Chinese.
- **Source** — With Python 3.10+ installed, run these commands from a checkout.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

On Windows, use `py -3.12` to create the environment and `.venv\Scripts\python.exe` to run Python. The default address is [localhost](http://127.0.0.1:5180/). The source checkout stores data under `data/` by default. Set `PAPERWEAVE_DATA` to choose a separate directory.

## Review workflow

1. Open the sample or import a text-based PDF, DOCX, single-file LaTeX, Markdown or text document.
2. Save a named snapshot before editing. A rollback also saves the version you are leaving.
3. Optionally configure an OpenAI-compatible endpoint or local Ollama. With auto-sync enabled, editing either side retranslates the other side. Disable it to preserve two independent human drafts.
4. Review suggestions and check terminology, numbers and protected citations. Select an original or snapshot baseline for a DOCX with native insertions and deletions.

## Compare drafts and recover paragraphs

Open **修订 → 整篇快照 → 对比**. Compare a snapshot with the current manuscript or another saved version. Switch between inline and parallel views, filter numeric changes, or download a plain-text report of the filtered text changes. The report includes previous wording and excludes review notes, terminology and writing preferences.

When comparing with the current draft, select changed paragraphs to restore both languages together. PaperWeave saves a safety snapshot and retains current notes and terminology. Recovery runs locally without requesting a translation.

![Snapshot comparison with numeric changes in English and Chinese](docs/screenshots/comparison.png)

Local editing, checks and exports work without an API key. Model requests send relevant text to your chosen provider. Keys entered in settings are stored in plaintext on disk. This is a single-user loopback application. Do not expose the server to a public network. Tracked documents can contain deleted text.

The project and extension are distributed under [AGPL-3.0-only](LICENSE). [Contributions](CONTRIBUTING.md) are welcome.
