"""Check an explicit release set, never scan local manuscript storage."""
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import json
import re
import zipfile

from package_source import MANIFEST, ROOT, version


PATTERNS = {
    "private key": rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
    "service token": rb"\b(?:sk-[a-zA-Z0-9_-]{22,}|gh[pousr]_[a-zA-Z0-9_]{30,}|github_pat_[A-Za-z0-9_]{40,}|AKIA[A-Z0-9]{16})\b",
    "URL credentials": rb"https?://[^ \t/\n:@]{1,60}:[^ \t/\n@]{1,120}@",
    "embedded secret": rb"""(?i)(?:api[_-]?key|password|client_secret)['"]?\s*[:=]\s*['"][a-z0-9/+_=.-]{24,}['"]""",
    "home directory": rb"""(?i)(?:[A-Z]:[/\\]+Users[/\\]+[^\/\\\s]+[/\\]|/(?:home|Users)/[a-z0-9_.-]+/)""",
}


def check(value, label):
    if not value:
        raise ValueError(label)
    return value


def inspect_archive(path, expected=None):
    with zipfile.ZipFile(path) as z:
        check(z.testzip() is None, "Corrupt release archive")
        names = z.namelist()
        check(len(names) == len(set(names)), "Duplicate archive entries")
        if expected is not None:
            check(set(names) == set(expected), "Unexpected or missing files in " + path.name)
        for name in names:
            pure = PurePosixPath(name)
            check(not pure.is_absolute() and ".." not in pure.parts and "\\" not in name, "Unsafe archive path")
            public_ca = expected is None and name == "PaperWeave/_internal/certifi/cacert.pem"
            check(public_ca or not any(p.lower() in {".git", "uploads", "settings.json", ".env", ".tmp_preview"}
                          or p.lower().endswith((".sqlite", ".db", ".db-wal", ".pem", ".key", ".har", ".pfx"))
                          for p in pure.parts), "Private path in archive")
            data = z.read(name)
            if public_ca:
                check(b"BEGIN CERTIFICATE" in data and b"PRIVATE KEY" not in data, "Invalid public CA store")
            if expected is not None:
                check(data == expected[name].read_bytes(), "Archive differs from " + str(pure))
                for label, regex in PATTERNS.items():
                    if re.search(regex, data):
                        raise ValueError(f"{label} in {name}. Inspect locally; do not post the match.")
            else:
                home = str(Path.home()).lower()
                for encoding in ("utf8", "utf-16le"):
                    check(home.encode(encoding) not in data.lower(), "Local build path in " + name)
        return len(names)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--windows", action="store_true")
    args = parser.parse_args()
    dist = ROOT / "dist"
    prefix = "PaperWeave-" + version()
    files = {f"{prefix}/{(Path(folder) / name).as_posix()}": ROOT / folder / name
             for folder, names in MANIFEST.items() for name in names.split()}
    chrome = {name: ROOT / "extension" / name for name in MANIFEST["extension"].split()}
    chrome.update({f: ROOT / f for f in ("NOTICE", "LICENSE")})
    manifest = json.loads(chrome["manifest.json"].read_text(encoding="utf-8-sig"))
    check(manifest["version"] == version() and manifest["manifest_version"] == 3, "Version mismatch")
    check(set(manifest["permissions"]) == {"activeTab", "scripting", "storage", "alarms"}
          and not manifest.get("host_permissions") and not manifest.get("content_scripts")
          and manifest.get("externally_connectable") == {"matches": ["http://127.0.0.1/*"]},
          "Examine new permissions before release")
    assets = []
    for suffix, contents in (("-source.zip", files), ("-chrome.zip", chrome)):
        path = dist / (prefix + suffix)
        print(path.name, inspect_archive(path, contents), "verified files")
        assets.append(path)
    if args.windows:
        portable = dist / (prefix + "-windows-x64-portable.zip")
        setup = dist / (prefix + "-windows-x64.msi")
        print(portable.name, inspect_archive(portable), "checked files")
        with setup.open("rb") as stream:
            check(stream.read(8) == bytes.fromhex("D0CF11E0A1B11AE1"), "Invalid MSI header")
        assets.extend((portable, setup))
    checksums = "".join(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n" for file in assets)
    (dist / "SHA256SUMS.txt").write_text(checksums, encoding="ascii")
    print("Generated SHA256SUMS.txt for", len(assets), "assets")


if __name__ == "__main__":
    main()
