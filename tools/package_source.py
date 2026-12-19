"""Build a source archive without crawling local data or importing the server."""
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]

# Keep this explicit. Even an untracked file in tests or static may be private.
MANIFEST = {
    "": """.gitignore .gitattributes README.md README.en.md CHANGELOG.md SECURITY.md CONTRIBUTING.md requirements.txt start.bat 启动纸间.bat
           desktop.py LICENSE NOTICE app.py coordinator.py db.py engine.py exporters.py llm.py parsers.py
           snapshots.py sentence_review.py docx_revisions.py
           protected.py providers.py qa.py richtables.py seed.py settings.py writing.py""",
    ".github": "PULL_REQUEST_TEMPLATE.md dependabot.yml",
    ".github/ISSUE_TEMPLATE": "bug.yml feature.yml",
    ".github/workflows": "ci.yml release.yml installer.yml",
    "docs": "installation.md extension.md guide.md releasing.md",
    "tools": "package_source.py build_windows.py audit_release.py release_notes.py windows.lock test_installer.ps1",
    "extension": "manifest.json popup.html popup.css popup.js worker.js 16.png 32.png 48.png 128.png",
    "static": "index.html favicon.svg landscape.svg",
    "static/css": "app.css library.css editor.css",
    "static/js": "api.js app.js library.js review.js snapshots.js comparison.js ui.js workspace.js",
    "tests": """__init__.py browser_smoke.py browser_extension.py test_privacy.py conftest.py mock_llm.py test_api.py test_engine.py
                test_glossary_csv.py test_insert_segment.py test_parsers.py test_providers.py
                test_qa.py test_qa_xref.py test_review.py test_rich_blocks.py test_versions.py test_tracked.py test_release.py""",
    "docs/screenshots": "library.png workspace.png notes.png review.png qa.png style.png export.png snapshots.png comparison.png tracked.png extension.png",
}


def version():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    return re.search(r'^VERSION = "([0-9.]+)"$', source, re.MULTILINE).group(1)


def build():
    files = [ROOT / folder / name for folder, names in MANIFEST.items() for name in names.split()]
    for path in files:
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Missing or redirected file: {path.name}")
    name = f"PaperWeave-{version()}"
    target = ROOT / "dist" / f"{name}-source.zip"
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, name + "/" + path.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(temporary) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Archive verification failed")
    temporary.replace(target)
    print(f"{target.name} ({len(files)} files)")
    extension = target.with_name(name + "-chrome.zip")
    with zipfile.ZipFile(extension, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename in MANIFEST["extension"].split():
            archive.write(ROOT / "extension" / filename, filename)
        for filename in ("LICENSE", "NOTICE"):
            archive.write(ROOT / filename, filename)
    print(extension.name)


if __name__ == "__main__":
    build()
