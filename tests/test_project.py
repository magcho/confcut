
import pytest

from confcut.project import DEFAULTS, Project, deep_merge, parse_hms

from .conftest import make_project


@pytest.mark.parametrize(("s", "sec"), [
    ("10:05", 36300),
    ("10:05:30", 36330),
    ("10:05:30.5", 36330.5),
    (" 09:30:00 ", 34200),
])
def test_parse_hms(s, sec):
    assert parse_hms(s) == sec


@pytest.mark.parametrize("s", ["10", "1:2:3:4", ""])
def test_parse_hms_rejects_bad_format(s):
    with pytest.raises(ValueError):
        parse_hms(s)


def test_deep_merge_keeps_nested_defaults_and_does_not_mutate():
    out = deep_merge(DEFAULTS, {"export": {"lufs": -14}, "name": "x"})
    assert out["export"]["lufs"] == -14
    assert out["export"]["pad"] == DEFAULTS["export"]["pad"]
    assert out["name"] == "x"
    assert DEFAULTS["export"]["lufs"] == -16.0


def test_export_pad_defaults_to_zero():
    # 確認画面で決めた切り位置どおりに書き出すため、既定では余白を足さない
    assert DEFAULTS["export"]["pad"] == 0


def test_sample_project_loads(sample_dir):
    p = Project(sample_dir)
    assert [t["id"] for t in p.talks] == ["opening", "s01", "s02", "sp01", "lt01", "lt02", "lt03", "closing"]
    assert p.rec0 == parse_hms("09:30:00")
    assert p.video == (sample_dir / "../raw/20260415093000.mp4").resolve()


def test_missing_event_json(tmp_path):
    with pytest.raises(SystemExit):
        Project(tmp_path)


def test_talks_inherit_block_info(project):
    s01 = project.talk("s01")
    assert s01["block_start"] == "10:10"
    assert s01["block_size"] == 2
    assert project.talk("lt01")["kind"] == "lt"
    assert project.talk("s01")["kind"] == ""


def test_duplicate_ids_are_rejected(tmp_path):
    tt = {"blocks": [{"start": "10:00", "talks": [{"id": "a", "title": "x"}, {"id": "a", "title": "y"}]}]}
    p = make_project(tmp_path, timetable=tt)
    with pytest.raises(SystemExit, match="重複"):
        _ = p.talks


def test_schedule_and_clock(project):
    assert project.sched_offset(project.talk("s01")) == 40 * 60
    assert project.to_rec("10:30") == 3600
    assert project.to_rec(12) == 12.0
    assert project.clock(3600) == "10:30:00"
    assert project.clock(3600.25, ms=True) == "10:30:00.250"


def test_expected_minutes(project):
    assert project.expected_minutes(project.talk("s01")) == pytest.approx(22.5)  # 45分の枠を2つで割る
    assert project.expected_minutes(project.talk("lt03")) == 5.0  # minutes が優先


def test_out_name_sanitizes_and_fills_missing_fields(tmp_path):
    p = make_project(tmp_path)
    p.cfg["export"]["filename"] = "{id}_{title}_{nothing}"
    assert p.out_name({"id": "x1", "title": 'a/b:c*d?"e"<f>|g'}) == "x1_a_b_c_d__e__f__g_"
    assert p.out_name({"id": "s01", "title": "古い題"}) == "s01_型で設計を語る_"  # timetable の表記が優先
    p.cfg["export"]["filename"] = "{id}_{speaker}"
    assert p.out_name({"id": "s02"}) == "s02_鈴木 花子"  # timetable の値で補う
    p.cfg["export"]["filename"] = "{id}_{title}"
    assert len(p.out_name({"id": "x1", "title": "あ" * 200})) == 80


def test_default_test_project_has_no_external_audio(project):
    assert project.audio_files == []


class TestExternalInput:
    @pytest.fixture
    def p(self, tmp_path):
        project = make_project(tmp_path / "proj", audio_files=["../raw/a.wav", "../raw/b.wav", "../raw/c.wav"])
        project.cfg["audio"]["offset"] = 1.5
        project.__dict__["audio_lengths"] = [100.0, 100.0, 100.0]
        return project

    def test_within_first_file_seeks_directly(self, p):
        args = p.external_input(10, 20)
        assert args[:4] == ["-ss", "11.500", "-t", "20.000"]
        assert args[-1] == str(p.audio_files[0])

    def test_within_second_file_seeks_directly(self, p):
        args = p.external_input(150, 20)
        assert args[:2] == ["-ss", "51.500"]
        assert args[-1] == str(p.audio_files[1])

    def test_across_files_uses_concat(self, p):
        args = p.external_input(90, 20)
        assert args[:2] == ["-f", "concat"]
        assert "-ss" in args and args[args.index("-ss") + 1] == "91.500"
        assert (p.root / "audio" / "concat.txt").read_text().count("file ") == 3

    def test_before_start_is_clamped(self, p):
        p.__dict__["audio_offset"] = -20.0
        args = p.external_input(5, 10)
        assert args[args.index("-ss") + 1] == "0.000"


def test_audio_offset_requires_sync_when_auto(project):
    project.cfg["audio"]["offset"] = "auto"
    with pytest.raises(SystemExit, match="sync"):
        _ = project.audio_offset
    project.sync_json.parent.mkdir()
    project.sync_json.write_text('{"offset": 0.25}')
    assert project.audio_offset == 0.25


def test_load_segments_prefers_final(project):
    with pytest.raises(SystemExit):
        project.load_segments()
    project.segments_json.write_text('[{"id": "auto"}]')
    assert project.load_segments()[0] == [{"id": "auto"}]
    project.final_json.write_text('[{"id": "final"}]')
    assert project.load_segments()[0] == [{"id": "final"}]
    assert project.load_segments(prefer_final=False)[0] == [{"id": "auto"}]
