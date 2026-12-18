"""Build from an unpacked, audited source release with 64-bit CPython 3.12."""
import argparse
from importlib import metadata
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile

from package_source import ROOT, MANIFEST, version


def freeze(folder):
    static = folder / "static"
    for directory, names in MANIFEST.items():
        if directory == "static" or directory.startswith("static/"):
            path = folder / directory
            path.mkdir(parents=True, exist_ok=True)
            for name in names.split():
                shutil.copy2(ROOT / directory / name, path / name)
    icon = ROOT / "extension" / "128.png"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--noupx", "--log-level", "WARN",
        "--onedir", "--windowed", "--name", "PaperWeave", "--icon", str(icon),
        "--add-data", f"{static}:static", "--add-data", f"{icon.parent / '48.png'}:extension",
        "--collect-data", "docx", "--collect-data", "reportlab",
        "--collect-binaries", "pymupdf", "--exclude-module", "pytest",
        str(ROOT / "desktop.py"),
    ], cwd=folder, check=True)
    bundle = folder / "dist" / "PaperWeave"
    for filename in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / filename, bundle / filename)
    licenses = bundle / "licenses"
    licenses.mkdir()
    shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    for name in ("Flask Werkzeug Jinja2 MarkupSafe blinker click colorama itsdangerous requests certifi "
                 "charset-normalizer idna urllib3 pymupdf python-docx lxml typing_extensions "
                 "reportlab pillow pyinstaller").split():
        dist = metadata.distribution(name)
        files = [f for f in dist.files if f.name.lower().startswith(("license", "copying", "notice"))]
        with (licenses / f"{name}.txt").open("w", encoding="utf8") as out:
            out.write(f"{name} {dist.version}\nhttps://pypi.org/project/{name}/{dist.version}/\n")
            for file in files:
                out.write("\n" + file.locate().read_text(encoding="utf8", errors="replace") + "\n")
    return bundle


def installer(bundle, target):
    # msilib is part of CPython 3.12. It is needed only by this build step.
    import msilib as m
    from msilib import schema, sequence

    upgrade = "{8DB5F631-77A4-48A6-9381-775D888BC188}"
    db = m.init_database(str(target), schema, "PaperWeave", m.gen_uuid(), version(), "PaperWeave contributors")
    m.add_tables(db, sequence)
    m.add_data(db, "Property", [
        ("UpgradeCode", upgrade), ("INSTALLLEVEL", "1"), ("SecureCustomProperties", "PREVIOUS;NEWER"),
        ("ARPNOMODIFY", "1"), ("ARPURLINFOABOUT", "https://github.com/panandicoding/PaperWeave"),
    ])
    m.add_data(db, "Upgrade", [
        (upgrade, None, version(), None, 512, None, "PREVIOUS"),
        (upgrade, version(), None, None, 2, None, "NEWER"),
    ])
    m.add_data(db, "LaunchCondition", [("NOT NEWER", "A newer PaperWeave version is already installed.")])
    feature = m.Feature(db, "Main", "PaperWeave", "Bilingual writing workspace", 1)
    feature.set_current()
    cab = m.CAB("PaperWeave.cab")
    root = m.Directory(db, cab, None, str(bundle), "TARGETDIR", "SourceDir")
    local = m.Directory(db, cab, root, "", "LocalAppDataFolder", ".")
    programs = m.Directory(db, cab, local, "", "Programs", "Programs")
    menu = m.Directory(db, cab, root, "", "ProgramMenuFolder", ".")
    base = m.Directory(db, cab, programs, "", "INSTALLDIR", "PAPERW~1|PaperWeave")
    dirs = {bundle: base}
    for i, path in enumerate(sorted(bundle.rglob("*"))):
        parent = dirs[path.parent]
        if path.is_dir():
            dirs[path] = m.Directory(db, cab, parent, path.name, f"dir{i}",
                                     parent.make_short(path.name) + "|" + path.name)
        else:
            relative = path.relative_to(bundle).as_posix()
            guid = "{" + str(uuid.uuid5(uuid.UUID(upgrade), relative)) + "}"
            parent.start_component(f"cmp{i}", feature, 0, keyfile=path.name, uuid=guid)
            file_id = parent.add_file(path.name)
            if relative == "PaperWeave.exe":
                m.add_data(db, "Shortcut", [(
                    "PaperWeaveMenu", menu.logical, "PAPERW~1|PaperWeave", parent.component,
                    f"[#{file_id}]", None, "PaperWeave", None, None, None, 1, base.logical,
                )])
    cab.commit(db)
    db.Commit()
    del db


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse", type=Path, help="Trusted staging directory for local packaging checks")
    args = parser.parse_args()
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise SystemExit("Build with 64-bit CPython 3.12 on Windows.")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    stem = "PaperWeave-" + version() + "-windows-x64"
    # Keep a build directory for inspection if Windows blocks a file or the build fails.
    folder = Path(tempfile.mkdtemp(prefix=".tmp_freeze_", dir=ROOT))
    print("Staging:", folder.name, flush=True)
    bundle = args.reuse.resolve() if args.reuse else freeze(folder)
    subprocess.run([str(bundle / "PaperWeave.exe"), "--smoke-test"], timeout=90, check=True)
    with zipfile.ZipFile(dist / (stem + "-portable.zip"), "w", compression=zipfile.ZIP_DEFLATED) as z:
        for file in sorted(bundle.rglob("*")):
            if file.is_file():
                z.write(file, "PaperWeave/" + file.relative_to(bundle).as_posix())
    # Windows Installer's cabinet API still requires ANSI-compatible paths.
    with tempfile.TemporaryDirectory(prefix="pw_msi_") as tmp:
        temp = Path(tmp)
        staging = temp / "payload"
        shutil.copytree(bundle, staging)
        installer(staging, temp / "setup.msi")
        shutil.copy2(temp / "setup.msi", dist / (stem + ".msi"))
    print("Verified portable executable and built Windows packages.")


if __name__ == "__main__":
    main()
