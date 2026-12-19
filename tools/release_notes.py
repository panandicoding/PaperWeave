"""Generate release notes and publish only new, explicitly versioned builds."""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from package_source import ROOT, version


def metadata():
    number = version()
    if not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", number):
        raise ValueError("Expected a stable major.minor.patch version")
    manifest = json.loads((ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != number:
        raise ValueError("The application and extension must use the same version")
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    headings = list(re.finditer(r"^## ([0-9]+\.[0-9]+\.[0-9]+) *$", log, re.M))
    if not headings or headings[0][1] != number:
        raise ValueError("Add the current version at the top of CHANGELOG.md")
    changes = log[headings[0].end():headings[1].start() if len(headings) > 1 else None].strip()
    if not changes:
        raise ValueError("Empty changelog section")
    return "v" + number, changes


def should_publish(tag, releases, ref):
    if ref not in ("refs/heads/main", "refs/tags/" + tag):
        raise ValueError("The tag and checked-out version do not match")
    stable = [r["tagName"] for r in releases if re.fullmatch(r"v\d+\.\d+\.\d+", r["tagName"])]
    if tag in stable:
        return False
    current = tuple(map(int, tag[1:].split(".")))
    if any(tuple(map(int, old[1:].split("."))) > current for old in stable):
        raise ValueError("A newer release exists. Do not downgrade the latest release.")
    return True


def notes(tag, changes):
    base = f"https://github.com/{os.environ.get('GITHUB_REPOSITORY', 'panandicoding/PaperWeave')}"
    links = f"{base}/blob/{tag}/docs"
    return f"""## 本次更新

{changes}

## 下载安装

| 文件 | 用途 |
| --- | --- |
| `PaperWeave-{tag[1:]}-windows-x64.msi` | Windows 10 / 11 x64，安装后从开始菜单打开 |
| `PaperWeave-{tag[1:]}-windows-x64-portable.zip` | 完整解压后运行 PaperWeave.exe，无需安装 Python |
| `PaperWeave-{tag[1:]}-chrome.zip` | 解压后在 Chrome 或 Edge 开发者模式下加载 |
| `PaperWeave-{tag[1:]}-source.zip` | Python 3.10+ 源码、文档及测试 |
| `SHA256SUMS.txt` | 以上四个文件的 SHA-256 校验值 |

升级前请退出旧版本并备份数据。Windows 包尚未签名。编辑和对比可离线使用，云端模型会接收相关文本。请检查修改清单及修订稿中的历史内容后再分享。

[安装与升级]({links}/installation.md) · [使用手册]({links}/guide.md) · [浏览器扩展]({links}/extension.md) · [源代码与许可]({base}/tree/{tag})
"""


def main():
    args = argparse.ArgumentParser()
    group = args.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", type=Path)
    group.add_argument("--write", type=Path)
    options = args.parse_args()
    tag, changes = metadata()
    if options.write:
        if os.environ.get("RELEASE_TAG", tag) != tag:
            raise ValueError("Version changed after release preparation")
        options.write.write_text(notes(tag, changes), encoding="utf-8")
        return
    published = json.loads(options.check.read_text(encoding="utf-8"))
    if not should_publish(tag, published, os.environ["GITHUB_REF"]):
        print(f"{tag} already exists. Leaving the existing release unchanged.")
        return
    refs = subprocess.check_output(["git", "tag", "--list", tag], text=True)
    if refs.strip():
        commit = subprocess.check_output(["git", "rev-list", "-1", "refs/tags/" + tag], text=True)
        if commit.strip() != os.environ["GITHUB_SHA"]:
            raise ValueError("Existing tag points to a different commit")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        print(f"tag={tag}", file=out)


if __name__ == "__main__":
    main()
