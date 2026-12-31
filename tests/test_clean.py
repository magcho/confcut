import json
import os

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
    # audio.offset がなく、別の場所に "offset": "auto" がある。ほかの行は崩さずに足す
    f.write_text('{"x": {"offset": "auto"},\n "crop": [1, 2, 3, 4],\n "audio": {"files": ["a.wav"]}}')
    assert clean.set_audio_offset(f, 0.5) is False
    assert f.read_text() == '{"x": {"offset": "auto"},\n "crop": [1, 2, 3, 4],\n "audio": {"offset": 0.5, "files": ["a.wav"]}}'

    f.write_text('{"audio": {}}')
    assert clean.set_audio_offset(f, 0.5) is False
    assert json.loads(f.read_text()) == {"audio": {"offset": 0.5}}

    f.write_text('{"crop": [1, 2]}')  # audio がないときだけ整形し直す
    assert clean.set_audio_offset(f, 0.5) is True
    assert json.loads(f.read_text()) == {"crop": [1, 2], "audio": {"offset": 0.5}}

    f.write_text('{\n    "audio": {"files": ["a.wav"],   "offset":"auto"}\n}\n')
    assert clean.set_audio_offset(f, 0.25) is False
    assert f.read_text() == '{\n    "audio": {"files": ["a.wav"],   "offset":0.25}\n}\n'

    f.write_bytes(b'{\r\n  "audio": {"offset": "auto"}\r\n}\r\n')  # 改行が CRLF でもそのまま
    clean.set_audio_offset(f, 0.25)
    assert f.read_bytes() == b'{\r\n  "audio": {"offset": 0.25}\r\n}\r\n'


def test_set_audio_offset_writes_through_symlink(tmp_path):
    real = tmp_path / "real.json"
    real.write_text('{"audio": {"offset": "auto"}}')
    link = tmp_path / "event.json"
    link.symlink_to(real)
    clean.set_audio_offset(link, 1.0)
    assert link.is_symlink() and json.loads(real.read_text())["audio"]["offset"] == 1.0


def test_pinned_segments_look_like_a_review_save(full):
    cli.main(["-C", str(full), "clean", "--yes"])
    final = json.loads((full / "segments_final.json").read_text())
    assert [s["id"] for s in final] == ["s01", "s02"]
    # autoStart / autoEnd は入れない（入れると、segment をやり直したときに確認画面が新しい自動の値に差しかえる）
    assert final[0] == {"id": "s01", "title": "セッション1", "speaker": "A", "start": 600.0, "end": 2400.0,
                        "start_clock": "09:40:00", "end_clock": "10:10:00"}
    segs, src = Project(full).load_segments()
    assert src.name == "segments_final.json" and len(segs) == 2


def test_existing_final_and_fixed_offset_are_left_alone(full):
    (full / "segments_final.json").write_text(json.dumps([SEGS[0]]))
    ev = json.loads((full / "event.json").read_text())
    ev["audio"]["offset"] = 0.1
    (full / "event.json").write_text(json.dumps(ev))
    before = (full / "event.json").read_text(), (full / "segments_final.json").read_text()
    assert clean.pins(Project(full)) == ([], [])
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


def test_only_files_confcut_makes_are_cache(full):
    # .part や .mp4 でも、confcut が作らない場所にあるものは消さない
    for rel in ["raw/cam2.part.1.mov", "out/delivered/final_edit.mp4", "review/clips/sub/x.mp4", "notes.part.txt",
                "transcript/memo.json", "calibrate/memo.png"]:
        touch(full, rel)
    inv = clean.inventory(Project(full), include_out=True)
    other = {x[0] for x in inv["other"]}
    assert {"raw/cam2.part.1.mov", "out/delivered/final_edit.mp4", "notes.part.txt",
            "transcript/memo.json", "calibrate/memo.png"} <= other
    cli.main(["-C", str(full), "clean", "--yes", "--include-out"])
    assert (full / "raw" / "cam2.part.1.mov").exists() and (full / "out" / "delivered" / "final_edit.mp4").exists()
    assert (full / "transcript" / "memo.json").exists()


def test_finder_files_in_cache_folders_go_with_them(full):
    touch(full, "review/.DS_Store")
    touch(full, "calibrate/._0920.jpg")
    touch(full, ".DS_Store")  # プロジェクト直下は confcut のフォルダではないので触らない
    cli.main(["-C", str(full), "clean", "--yes"])
    assert not (full / "review").exists() and not (full / "calibrate").exists()
    assert (full / ".DS_Store").exists()


def test_broken_sync_json_stops_before_deleting(full, capsys):
    (full / "audio" / "sync.json").write_text("{")
    before = files(full)
    cli.main(["-C", str(full), "clean"])
    assert "ズレの値を読めません" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="何も消していません"):
        cli.main(["-C", str(full), "clean", "--yes"])
    assert files(full) == before


def test_recording_inside_out_survives_include_out(tmp_path):
    root = tmp_path / "proj"
    make_project(root)
    touch(root, "out/rec.mp4")
    touch(root, "out/s01_x.mp4")
    ev = json.loads((root / "event.json").read_text())
    ev["video"] = "out/rec.mp4"
    (root / "event.json").write_text(json.dumps(ev))
    cli.main(["-C", str(root), "clean", "--yes", "--include-out"])
    assert files(root) == ["event.json", "out/rec.mp4", "timetable.json"]


def test_material_symlinked_into_project_and_hardlinks_survive(tmp_path):
    root = tmp_path / "proj"
    make_project(root)
    raw = touch(tmp_path, "raw/rec.mp4")
    touch(root, "out/s01_x.mp4")
    (root / "out" / "link.mp4").symlink_to(raw)
    ev = json.loads((root / "event.json").read_text())
    ev["video"] = str(raw)
    ev["audio"] = {"files": ["audio/rec.wav"], "offset": 0.0}
    touch(root, "audio/rec.wav")
    os.link(root / "audio" / "rec.wav", root / "audio" / "full16k.wav")  # 素材と同じ中身（ハードリンク）
    (root / "event.json").write_text(json.dumps(ev))
    cli.main(["-C", str(root), "clean", "--yes", "--include-out"])
    assert raw.exists() and (root / "out" / "link.mp4").is_symlink()
    assert (root / "audio" / "full16k.wav").exists() and (root / "audio" / "rec.wav").exists()


def test_timetable_outside_project_is_listed_as_project(tmp_path, capsys):
    root = tmp_path / "proj"
    make_project(root)
    tt = tmp_path / "shared" / "timetable.json"
    tt.parent.mkdir()
    tt.write_text((root / "timetable.json").read_text())
    ev = json.loads((root / "event.json").read_text())
    ev["timetable"] = str(tt)
    (root / "event.json").write_text(json.dumps(ev))
    inv = clean.inventory(Project(root))
    assert str(tt) in [x[0] for x in inv["project"]]
    assert "timetable.json" in [x[0] for x in inv["other"]]  # 使っていない方は、その他として残す


def test_review_accepts_pinned_final(full):
    """固定した segments_final.json を、確認画面は保存済みとして読む（自動の値に差しかえられない）"""
    from confcut import review

    cli.main(["-C", str(full), "clean", "--yes"])
    final = json.loads((full / "segments_final.json").read_text())
    assert review.check_segments(final) == final
    assert all("autoStart" not in s for s in final)


def test_empty_segments_are_not_pinned(full):
    """1つも見つかっていないときに空の segments_final.json を残すと、全セッションが「書き出さない」扱いになる"""
    (full / "segments.json").write_text("[]")
    cli.main(["-C", str(full), "clean", "--yes"])
    assert not (full / "segments_final.json").exists() and not (full / "segments.json").exists()


def test_broken_segments_stop_before_deleting(full, capsys):
    (full / "segments.json").write_text("[{")
    before = files(full)
    cli.main(["-C", str(full), "clean"])
    assert "segments.json を読めない" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="何も消していません"):
        cli.main(["-C", str(full), "clean", "--yes"])
    assert files(full) == before


def test_clean_keeps_undecided_placements(full):
    final = [SEGS[0], {"id": "lt01", "title": "LT", "start": 9000.0, "end": 9300.0, "provisional": True}]
    (full / "segments_final.json").write_text(json.dumps(final))
    cli.main(["-C", str(full), "clean", "--yes"])
    assert json.loads((full / "segments_final.json").read_text()) == final


def test_status_counts_undecided_placements(full, capsys):
    (full / "segments_final.json").write_text(json.dumps([SEGS[0], {**SEGS[1], "provisional": True}]))
    cli.main(["-C", str(full), "status"])
    assert "切り位置を決めていない仮置き 1 セッション" in capsys.readouterr().out
    (full / "segments_final.json").write_text("[{broken")
    cli.main(["-C", str(full), "status"])  # 手で直して壊れていても止まらない
    assert "segments_final.json あり" in capsys.readouterr().out
