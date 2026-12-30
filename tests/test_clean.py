import json

import pytest

from confcut import clean, cli
from confcut.project import Project
from tests.conftest import make_project

SEGS = [
    {"id": "s01", "title": "セッション1", "speaker": "A", "start": 600.0, "end": 2400.0,
     "start_clock": "09:40:00", "end_clock": "10:10:00", "duration_min": 30.0},
    {"id": "s02", "title": "セッション2", "speaker": "B", "start": 2500.0, "end": 4300.0,
     "start_clock": "10:11:40", "end_clock": "10:41:40", "duration_min": 30.0},
]

CACHE = [
    "audio/full16k.wav", "audio/rms_1s.json", "audio/concat.txt", "audio/full16k.part.wav",
    "layout.json", "ocr_cache.json", "transcript/chunk_000.json", "review/index.html",
    "review/clips/s01_start_f100.mp4", "review/clips/s01_start_f100_strip.jpg", "calibrate/0920.jpg",
    "out/s02_セッション2.part.mp4", "segments_final.abc123.part.json",
]


def touch(root, rel, data=b"x" * 100):
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    return f


@pytest.fixture
def full(tmp_path):
    """解析から書き出しまで一通り終わったプロジェクト。素材の一部（外部音声）はプロジェクトの中にある"""
    root = tmp_path / "proj"
    raw = tmp_path / "raw"
    video = touch(raw, "rec.mp4", b"v" * 5000)
    ev = json.loads((make_project(root).root / "event.json").read_text())
    ev["video"] = str(video)
    ev["audio"] = {"files": ["audio/recorder.wav"], "offset": "auto"}
    (root / "event.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2) + "\n")
    touch(root, "audio/recorder.wav", b"a" * 3000)  # 素材。audio/ の中にあっても消さない
    touch(root, "colorfix.cube")  # confcut が作っていないファイル
    for rel in CACHE:
        touch(root, rel)
    (root / "audio" / "sync.json").write_text(json.dumps({"offset": -0.1234, "measurements": []}))
    (root / "segments.json").write_text(json.dumps(SEGS, ensure_ascii=False))
    touch(root, "out/s01_セッション1.mp4", b"o" * 2000)
    return root


def files(root):
    return sorted(f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file())


def test_inventory_splits_by_whether_it_can_be_rebuilt(full):
    inv = clean.inventory(Project(full))
    names = {k: sorted(x[0] for x in v) for k, v in inv.items()}
    assert names["project"] == ["event.json", "timetable.json"]
    assert [x[3] for x in inv["material"]] == ["録画", "外部音声"]
    assert names["output"] == ["out/s01_セッション1.mp4"]  # 書きかけの .part.mp4 はキャッシュの側
    assert names["cache"] == sorted(CACHE + ["audio/sync.json", "segments.json"])
    assert names["other"] == ["colorfix.cube"]


def test_without_yes_lists_and_deletes_nothing(full, capsys):
    before = files(full)
    text = (full / "event.json").read_text()
    cli.main(["-C", str(full), "clean"])
    out = capsys.readouterr().out
    assert files(full) == before
    assert (full / "event.json").read_text() == text
    assert "--yes を付けると" in out and "audio.offset" in out and "segments_final.json として残す" in out
    assert "colorfix.cube" in out


def test_yes_deletes_cache_only(full, capsys):
    cli.main(["-C", str(full), "clean", "--yes"])
    assert files(full) == ["audio/recorder.wav", "colorfix.cube", "event.json", "out/s01_セッション1.mp4",
                           "segments_final.json", "timetable.json"]
    assert not (full / "review").exists() and not (full / "transcript").exists() and not (full / "calibrate").exists()
    assert (full / "audio").is_dir()  # 素材があるので残る
    assert (full.parent / "raw" / "rec.mp4").exists()
    assert "消しました" in capsys.readouterr().out


def test_include_out_also_deletes_exports(full):
    cli.main(["-C", str(full), "clean", "--yes", "--include-out"])
    assert not (full / "out").exists()
    assert (full / "segments_final.json").exists() and (full / "audio" / "recorder.wav").exists()


def test_pins_audio_offset_without_touching_the_rest(full):
    before = (full / "event.json").read_text()
    cli.main(["-C", str(full), "clean", "--yes"])
    after = (full / "event.json").read_text()
    assert after == before.replace('"offset": "auto"', '"offset": -0.1234')
    assert Project(full).audio_offset == -0.1234  # sync.json がなくても書き出せる


def test_set_audio_offset_reformats_only_when_it_cannot_edit_in_place(tmp_path):
    f = tmp_path / "event.json"
    f.write_text('{"audio": {"files": ["a.wav"]},\n "x": {"offset": "auto"}}')  # audio.offset がなく、別の offset はある
    assert clean.set_audio_offset(f, 0.5) is True
    data = json.loads(f.read_text())
    assert data["audio"] == {"files": ["a.wav"], "offset": 0.5} and data["x"] == {"offset": "auto"}

    f.write_text('{\n    "audio": {"files": ["a.wav"],   "offset":"auto"}\n}\n')
    assert clean.set_audio_offset(f, 0.25) is False
    assert f.read_text() == '{\n    "audio": {"files": ["a.wav"],   "offset":0.25}\n}\n'


def test_pinned_segments_look_like_a_review_save(full):
    cli.main(["-C", str(full), "clean", "--yes"])
    final = json.loads((full / "segments_final.json").read_text())
    assert [s["id"] for s in final] == ["s01", "s02"]
    assert final[0] == {"id": "s01", "title": "セッション1", "speaker": "A", "start": 600.0, "end": 2400.0,
                        "start_clock": "09:40:00", "end_clock": "10:10:00", "autoStart": 600.0, "autoEnd": 2400.0}
    segs, src = Project(full).load_segments()
    assert src.name == "segments_final.json" and len(segs) == 2


def test_existing_final_and_fixed_offset_are_left_alone(full):
    (full / "segments_final.json").write_text(json.dumps([SEGS[0]]))
    ev = json.loads((full / "event.json").read_text())
    ev["audio"]["offset"] = 0.1
    (full / "event.json").write_text(json.dumps(ev))
    before = (full / "event.json").read_text(), (full / "segments_final.json").read_text()
    assert clean.pins(Project(full)) == []
    cli.main(["-C", str(full), "clean", "--yes"])
    assert ((full / "event.json").read_text(), (full / "segments_final.json").read_text()) == before


def test_material_matching_a_cache_name_is_never_deleted(tmp_path):
    # 素材のファイル名が、たまたまキャッシュのパターンに当たっても消さない
    root = tmp_path / "proj"
    make_project(root)
    touch(root, "audio/full16k.wav")
    touch(root, "rec.mp4")
    ev = json.loads((root / "event.json").read_text())
    ev["video"] = "rec.mp4"
    ev["audio"] = {"files": ["audio/full16k.wav"], "offset": 0.0}
    (root / "event.json").write_text(json.dumps(ev))
    cli.main(["-C", str(root), "clean", "--yes"])
    assert (root / "audio" / "full16k.wav").exists() and (root / "rec.mp4").exists()


def test_nothing_to_clean(project, capsys):
    cli.main(["-C", str(project.root), "clean", "--yes"])
    assert "消せるものはありません" in capsys.readouterr().out


def test_status_shows_sizes_and_does_not_count_partial_exports(full, capsys):
    cli.main(["-C", str(full), "status"])
    out = capsys.readouterr().out
    assert "✓ export     1 ファイル" in out  # 書きかけの .part.mp4 は数えない
    assert "容量" in out and "キャッシュ" in out and "書きかけのファイルが 3 個" in out
    assert "見つからない素材" not in out


def test_status_reports_missing_material(sample_dir, capsys):
    cli.main(["-C", str(sample_dir), "status"])
    out = capsys.readouterr().out
    assert "見つからない素材" in out and "20260415093000.mp4" in out


def test_human():
    assert clean.human(999) == "999 B"
    assert clean.human(115_000_000) == "115.0 MB"
    assert clean.human(3_600_000_000) == "3.6 GB"
