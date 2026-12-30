"""リリースのタグを確かめて、CHANGELOG.md からその版のノートを取り出す。

    python3 .github/scripts/release_notes.py v0.2.0 > notes.md

- タグが vX.Y.Z の形でないとき、pyproject.toml の version と合わないとき、
  CHANGELOG.md にその版の節（`## [X.Y.Z]` で始まる見出し）がないか中身が空のときは、理由を出して 1 で終わる
- 合っていれば、その節の見出しの次の行から、次の `## ` の見出しの手前までを標準出力に書く
"""
import argparse
import re
import sys
import tomllib
from pathlib import Path


class ReleaseError(Exception):
    pass


def tag_version(tag: str) -> str:
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    if not m:
        raise ReleaseError(f"タグ {tag!r} は vX.Y.Z の形ではありません")
    return m.group(1)


def project_version(pyproject: Path) -> str:
    return tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]


def changelog_section(text: str, version: str) -> str:
    lines = text.splitlines()
    head = re.compile(rf"## \[{re.escape(version)}\](\s|$)")
    for i, line in enumerate(lines):
        if head.match(line):
            body = []
            for rest in lines[i + 1:]:
                if rest.startswith("## "):
                    break
                body.append(rest)
            notes = "\n".join(body).strip()
            if not notes:
                raise ReleaseError(f"CHANGELOG.md の [{version}] の節が空です")
            return notes + "\n"
    raise ReleaseError(f"CHANGELOG.md に [{version}] の節がありません")


def release_notes(tag: str, pyproject: Path, changelog: Path) -> str:
    version = tag_version(tag)
    pv = project_version(pyproject)
    if pv != version:
        raise ReleaseError(f"タグ {tag} と pyproject.toml の version {pv} が合いません")
    return changelog_section(changelog.read_text(encoding="utf-8"), version)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tag", help="リリースのタグ（例: v0.2.0）")
    ap.add_argument("--pyproject", default="pyproject.toml", type=Path)
    ap.add_argument("--changelog", default="CHANGELOG.md", type=Path)
    a = ap.parse_args(argv)
    try:
        sys.stdout.write(release_notes(a.tag, a.pyproject, a.changelog))
    except ReleaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
