"""リリースまわりの決まり: 版は pyproject.toml だけに書き、CHANGELOG と README のタグをそれに合わせる。"""
import importlib.util
import re
import tomllib
from pathlib import Path

import pytest

import confcut

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
CHANGELOG = ROOT / "CHANGELOG.md"

_spec = importlib.util.spec_from_file_location("release_notes", ROOT / ".github" / "scripts" / "release_notes.py")
release_notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_notes)


def pyproject_version():
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]


def test_package_version_comes_from_pyproject():
    assert confcut.__version__ == pyproject_version()


def test_changelog_has_notes_for_current_version():
    notes = release_notes.release_notes(f"v{pyproject_version()}", PYPROJECT, CHANGELOG)
    assert notes.strip()
    assert not re.search(r"^## ", notes, re.M)  # 次の版の節まで取り込んでいない


def test_readme_installs_current_version():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    tags = re.findall(r"uv tool install git\+https://github\.com/magcho/confcut@v(\d+\.\d+\.\d+)\s*$", readme, re.M)
    assert tags and tags[0] == pyproject_version()


CHANGELOG_TEXT = """# 変更履歴

## [0.3.0]

- 新しいほう

## [0.2.0]

### 修正

- 古いほう
## [0.1.0]
"""


def test_section_stops_at_next_version():
    assert release_notes.changelog_section(CHANGELOG_TEXT, "0.2.0") == "### 修正\n\n- 古いほう\n"
    assert release_notes.changelog_section(CHANGELOG_TEXT, "0.3.0") == "- 新しいほう\n"


def test_section_does_not_match_prefix_of_another_version():
    with pytest.raises(release_notes.ReleaseError, match="ありません"):
        release_notes.changelog_section("## [0.2.10]\n\n- x\n", "0.2.1")


def test_section_missing_or_empty():
    with pytest.raises(release_notes.ReleaseError, match="ありません"):
        release_notes.changelog_section(CHANGELOG_TEXT, "9.9.9")
    with pytest.raises(release_notes.ReleaseError, match="空"):
        release_notes.changelog_section("## [0.4.0]\n\n## [0.3.0]\n- x\n", "0.4.0")


def test_tag_must_match_pyproject(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nversion = "0.2.0"\n', encoding="utf-8")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG_TEXT, encoding="utf-8")
    assert release_notes.release_notes("v0.2.0", pyproject, changelog).startswith("### 修正")
    with pytest.raises(release_notes.ReleaseError, match="合いません"):
        release_notes.release_notes("v0.3.0", pyproject, changelog)
    for bad in ["0.2.0", "v0.2", "v0.2.0-rc1", "release-0.2.0"]:
        with pytest.raises(release_notes.ReleaseError, match="vX.Y.Z"):
            release_notes.release_notes(bad, pyproject, changelog)


def test_main_exit_codes(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(ROOT)
    assert release_notes.main([f"v{pyproject_version()}"]) == 0
    assert capsys.readouterr().out.strip()
    assert release_notes.main(["v0.0.0"]) == 1
    assert "合いません" in capsys.readouterr().err
