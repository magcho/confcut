import json

import pytest

from confcut import cli


def test_init_creates_project_and_reads_start_from_filename(tmp_path, capsys):
    raw = tmp_path / "raw"
    raw.mkdir()
    video = raw / "20260415093000.mp4"
    video.touch()
    cli.main(["init", str(tmp_path / "proj"), "--video", str(video), "--name", "Test Conf"])
    ev = json.loads((tmp_path / "proj" / "event.json").read_text())
    assert ev["video"] == "../raw/20260415093000.mp4"
    assert ev["recording_start"] == "09:30:00"
    assert ev["name"] == "Test Conf"
    tt = json.loads((tmp_path / "proj" / "timetable.json").read_text())
    assert tt["event"] == "Test Conf" and tt["blocks"]


def test_init_start_option_wins_and_refuses_overwrite(tmp_path):
    video = tmp_path / "rec.mp4"
    video.touch()
    cli.main(["init", str(tmp_path / "p"), "--video", str(video), "--start", "10:00:00"])
    assert json.loads((tmp_path / "p" / "event.json").read_text())["recording_start"] == "10:00:00"
    with pytest.raises(SystemExit, match="--force"):
        cli.main(["init", str(tmp_path / "p"), "--video", str(video)])


def test_init_missing_video(tmp_path):
    with pytest.raises(SystemExit, match="見つかりません"):
        cli.main(["init", str(tmp_path / "p"), "--video", str(tmp_path / "nope.mp4")])


def test_relpath_near_is_relative_far_is_absolute(tmp_path):
    root = tmp_path / "a" / "proj"
    root.mkdir(parents=True)
    assert cli._relpath(tmp_path / "a" / "raw" / "v.mp4", root) == "../raw/v.mp4"
    far = tmp_path / "x" / "y" / "v.mp4"
    assert cli._relpath(far, root) == str(far.resolve())


def test_status_runs_on_fresh_project(sample_dir, capsys):
    cli.main(["-C", str(sample_dir), "status"])
    out = capsys.readouterr().out
    assert "Example Conf 2026 Track A" in out and "segment" in out


def test_version_option_prints_installed_version(capsys):
    from confcut import __version__

    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0
    assert capsys.readouterr().out.strip() == f"confcut {__version__}"
