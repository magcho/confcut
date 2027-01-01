import json
import subprocess
from pathlib import Path

import pytest

from confcut import export

from .conftest import make_project

DENOISE = "anlmdn=s=0.0002"


@pytest.fixture
def ffmpeg_calls(project, monkeypatch):
    """ffmpeg を実行せずにコマンドを記録する。音量は -20 LUFS と測れたことにする（ノイズ除去の前に持ち上げなくてよい大きさ）"""
    project.segments_json.write_text(json.dumps([
        {"id": "s01", "title": "a", "start": 100, "end": 200},
        {"id": "s02", "title": "b", "start": 300, "end": 400},
    ]))
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[-1] != "-":
            Path(cmd[-1]).touch()
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="    I:         -20.0 LUFS\n")

    monkeypatch.setattr(export.subprocess, "run", fake_run)
    return calls


def audio_filters(calls):
    """(音量の計測, 書き出し) の -af"""
    af = [(c[-1] == "-", c[c.index("-af") + 1]) for c in calls]
    return [f for m, f in af if m], [f for m, f in af if not m]


def test_audio_filter_goes_before_measurement_and_gain(project, ffmpeg_calls):
    project.cfg["export"]["audio_filters"] = {"s01": DENOISE}
    export.main(project, only=["s01"], workers=["x264"])
    measure, output = audio_filters(ffmpeg_calls)
    assert measure == [f"highpass=f=80,{DENOISE},ebur128"]
    assert len(output) == 1
    assert output[0].startswith(f"highpass=f=80,{DENOISE},volume=4.00dB,alimiter=")


def test_audio_filter_applies_only_to_its_session(project, ffmpeg_calls):
    project.cfg["export"]["audio_filters"] = {"s01": DENOISE}
    export.main(project, only=["s02"], workers=["x264"])
    measure, output = audio_filters(ffmpeg_calls)
    assert len(measure) == len(output) == 1
    assert DENOISE not in measure[0] + output[0]


def test_audio_filter_without_highpass_and_normalize(project, ffmpeg_calls):
    project.cfg["export"] |= {"audio_filters": {"s01": DENOISE}, "highpass": 0, "normalize": False}
    export.main(project, only=["s01"], workers=["x264"])
    assert audio_filters(ffmpeg_calls) == ([], [f"anull,{DENOISE}"])


def test_audio_filter_applies_with_fix_audio(project, ffmpeg_calls):
    project.cfg["export"]["audio_filters"] = {"s01": DENOISE}
    project.out_dir.mkdir()
    seg = project.load_segments()[0][0]
    (project.out_dir / f"{project.out_name(seg)}.mp4").touch()
    export.main(project, only=["s01"], fix_audio=True)
    _, output = audio_filters(ffmpeg_calls)
    assert len(output) == 1 and DENOISE in output[0]
    assert ffmpeg_calls[-1][ffmpeg_calls[-1].index("-c:v") + 1] == "copy"


def cut_range(cmd):
    """書き出しコマンドの (-ss, -t)"""
    return cmd[cmd.index("-ss") + 1], cmd[cmd.index("-t") + 1]


def test_default_pad_cuts_exactly_at_segment(project, ffmpeg_calls):
    export.main(project, only=["s01"], workers=["x264"])
    assert cut_range(ffmpeg_calls[-1]) == ("100.000", "100.000")


def test_pad_extends_both_ends(project, ffmpeg_calls):
    project.cfg["export"]["pad"] = 2.0
    export.main(project, only=["s01"], workers=["x264"])
    assert cut_range(ffmpeg_calls[-1]) == ("98.000", "104.000")


# ---- DeepFilterNet3 によるノイズ除去（export.denoise） ----

DEEP_FILTER = "/opt/bin/deep-filter"


@pytest.fixture
def deep_filter(monkeypatch):
    """deep-filter が PATH にあることにする"""
    monkeypatch.setattr(export.shutil, "which", lambda cmd: DEEP_FILTER if cmd == "deep-filter" else None)


def quiet_recording(monkeypatch, momentary):
    """ノイズ除去の前の計測（モーメンタリ値の並び）だけ、ffmpeg_calls と違う値にする"""
    run = export.subprocess.run

    def fake_run(cmd, **kw):
        r = run(cmd, **kw)
        if cmd[-1] == "-" and cmd[cmd.index("-af") + 1] == "aresample=first_pts=0,ebur128=framelog=info":
            r.stderr = "".join(f"[Parsed_ebur128_1 @ 0x1] t: {i / 10}  TARGET:-23 LUFS    M:{m:6.1f} S:-120.7     I: -70.0 LUFS\n"
                               for i, m in enumerate(momentary))
        return r

    monkeypatch.setattr(export.subprocess, "run", fake_run)


def denoise_calls(calls):
    """(持ち上げる量の計測, 切り出し, deep-filter, 音量の計測, 書き出し) を呼ばれた順に分ける"""
    kinds = []
    for c in calls:
        if c[0] == DEEP_FILTER:
            kinds.append("deep-filter")
        elif c[-1] == "-":
            kinds.append("level" if c[c.index("-af") + 1].startswith("aresample=first_pts=0,ebur128=framelog=info") else "measure")
        elif c[-1].endswith(".wav"):
            kinds.append("extract")
        else:
            kinds.append("output")
    return kinds


def test_denoise_runs_before_highpass_and_gain(project, ffmpeg_calls, deep_filter):
    project.cfg["export"]["denoise"] = {"s01": True}
    export.main(project, only=["s01"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["level", "extract", "deep-filter", "measure", "output"]
    _, extract, df, measure, output = ffmpeg_calls

    # 区間を 48kHz の WAV に切り出す（先頭を区間の開始にそろえるだけで、ほかのフィルタはかけない）
    assert extract[extract.index("-ss") + 1] == "100.000" and extract[extract.index("-t") + 1] == "100.000"
    assert extract[extract.index("-af") + 1] == "aresample=first_pts=0"
    assert extract[extract.index("-ar") + 1] == "48000"
    assert extract[extract.index("-map") + 1] == "0:a:0"

    # 既定は -a 100（減衰の上限なし）、-D で遅れを詰める
    assert df[1:5] == ["-D", "-a", "100", "-o"]
    assert df[-1] == extract[-1]
    denoised = str(Path(df[5]) / Path(extract[-1]).name)

    # 計測と書き出しはノイズ除去した WAV を読み、その後ろに highpass → ゲイン → リミッター
    for cmd in (measure, output):
        assert cmd[cmd.index(denoised) - 1] == "-i"
    assert measure[measure.index("-af") + 1] == "apad=whole_dur=100.000,highpass=f=80,ebur128"
    af = output[output.index("-af") + 1]
    assert af.startswith("apad=whole_dur=100.000,highpass=f=80,volume=4.00dB,alimiter=")

    # 録画の音声を使うプロジェクトでも、音声はノイズ除去した WAV（2つ目の入力）から取る
    assert output[output.index("-map", output.index("-map") + 1) + 1] == "1:a:0"
    # 中間ファイルの一時フォルダは消える
    assert not Path(df[5]).parent.exists()


def af_of(cmd):
    return cmd[cmd.index("-af") + 1]


def test_denoise_raises_quiet_recording_and_undoes_it(project, ffmpeg_calls, deep_filter, monkeypatch):
    # deep-filter は約 -70 dBFS より静かな 10ms を無音にし、声が小さいと声まで消すので、持ち上げてからかけて同じだけ戻す
    quiet_recording(monkeypatch, [-44.0] * 10)
    project.cfg["export"]["denoise"] = {"s01": True}
    export.main(project, only=["s01"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["level", "extract", "deep-filter", "measure", "output"]
    level, extract, _, measure, output = ffmpeg_calls
    # 測るのは、切り出すのと同じ区間・同じ音声
    assert cut_range(level) == cut_range(extract) == ("100.000", "100.000")
    assert level[level.index("-map") + 1] == extract[extract.index("-map") + 1] == "0:a:0"
    assert af_of(extract) == ("aresample=first_pts=0,volume=17.00dB,"
                              "alimiter=limit=0.8913:attack=2:release=50:level=false:latency=true")
    # 元の大きさに戻してから、ハイパスと音量の計測に回す
    assert af_of(measure) == "apad=whole_dur=100.000,volume=-17.00dB,highpass=f=80,ebur128"
    assert af_of(output).startswith("apad=whole_dur=100.000,volume=-17.00dB,highpass=f=80,volume=4.00dB,alimiter=")


def test_denoise_restores_level_without_normalize(project, ffmpeg_calls, deep_filter, monkeypatch):
    quiet_recording(monkeypatch, [-44.0] * 10)
    project.cfg["export"] |= {"denoise": {"s01": True}, "normalize": False, "audio_filters": {"s01": DENOISE}}
    export.main(project, only=["s01"], workers=["x264"])
    assert af_of(ffmpeg_calls[-1]) == f"apad=whole_dur=100.000,volume=-17.00dB,highpass=f=80,{DENOISE}"


@pytest.mark.parametrize("momentary, gain", [
    ([-44.0] * 100, 17.0),
    ([-20.0] * 100, 0.0),  # 十分に大きい録音は今までどおり（下げもしない）
    ([-44.0] * 85 + [-10.0] * 15, 17.0),  # 拍手や動画で一部だけ大きくても、小さい声に合わせる
    ([-44.0] * 50 + [-75.0] * 50, 17.0),  # 間が多くても、間ではなく声に合わせる
    ([-44.0] * 40 + [-120.7] * 60, 17.0),  # 完全な無音は数えない
    ([-80.0] * 100, 30.0),  # 持ち上げるのは 30dB まで
    ([-120.7] * 100, 0.0),
    ([], 0.0),
])
def test_denoise_gain(momentary, gain):
    log = "".join(f"t: 1  TARGET:-23 LUFS    M:{m:6.1f} S:-120.7     I: -70.0 LUFS\n" for m in momentary)
    assert export.denoise_gain(log + "  Integrated loudness:\n    I:         -20.0 LUFS\n") == pytest.approx(gain)


def test_denoise_atten_lim_per_session_and_default(project, ffmpeg_calls, deep_filter):
    project.cfg["export"] |= {"denoise": {"s01": {"atten_lim_db": 18}, "s02": True}, "denoise_atten_lim_db": 12}
    export.main(project, workers=["x264"])
    lims = {Path(c[-1]).stem: c[3] for c in ffmpeg_calls if c[0] == DEEP_FILTER}
    assert lims == {"s01": "18", "s02": "12"}


def test_denoise_applies_only_to_its_session(project, ffmpeg_calls, deep_filter):
    project.cfg["export"]["denoise"] = {"s01": True}
    export.main(project, only=["s02"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["measure", "output"]
    assert "apad" not in ffmpeg_calls[-1][ffmpeg_calls[-1].index("-af") + 1]


def test_denoise_goes_before_audio_filters(project, ffmpeg_calls, deep_filter):
    project.cfg["export"] |= {"denoise": {"s01": True}, "audio_filters": {"s01": DENOISE}}
    export.main(project, only=["s01"], workers=["x264"])
    measure = ffmpeg_calls[3]
    assert measure[measure.index("-af") + 1] == f"apad=whole_dur=100.000,highpass=f=80,{DENOISE},ebur128"


def test_denoise_applies_with_fix_audio(project, ffmpeg_calls, deep_filter):
    project.cfg["export"]["denoise"] = {"s01": True}
    project.out_dir.mkdir()
    seg = project.load_segments()[0][0]
    (project.out_dir / f"{project.out_name(seg)}.mp4").touch()
    export.main(project, only=["s01"], fix_audio=True)
    assert denoise_calls(ffmpeg_calls) == ["level", "extract", "deep-filter", "measure", "output"]
    output = ffmpeg_calls[-1]
    assert output[output.index("-c:v") + 1] == "copy"
    assert output[output.index("-map", output.index("-map") + 1) + 1] == "1:a:0"
    assert output[output.index("-i", output.index("-i") + 1) + 1].endswith("/denoised/s01.wav")


def test_denoise_with_external_audio(tmp_path, ffmpeg_calls, deep_filter):
    ext = tmp_path / "rec.wav"
    ext.touch()
    p = make_project(tmp_path / "ext", audio_files=[str(ext)])
    p.segments_json.write_text(json.dumps([{"id": "s01", "title": "a", "start": 100, "end": 200}]))
    p.__dict__["audio_lengths"] = [10000.0]
    p.__dict__["audio_offset"] = 1.5
    p.cfg["export"]["denoise"] = {"s01": True}
    export.main(p, only=["s01"], workers=["x264"])
    # 外部音声（差し替える素材）のほうを測り、切り出してノイズ除去する
    for cmd in ffmpeg_calls[:2]:
        assert cmd[cmd.index("-i") + 1] == str(ext)
        assert cmd[cmd.index("-ss") + 1] == "101.500"
    # 計測と書き出しは外部音声ではなく、ノイズ除去した WAV を読む
    for cmd in ffmpeg_calls[3:]:
        assert str(ext) not in cmd
    output = ffmpeg_calls[-1]
    assert output[output.index("-map", output.index("-map") + 1) + 1] == "1:a:0"
    assert output[output.index("-i", output.index("-i") + 1) + 1].endswith("/denoised/s01.wav")


@pytest.mark.parametrize("lim", [0, 0.005])
def test_denoise_atten_lim_zero_is_off(project, ffmpeg_calls, monkeypatch, lim):
    # deep-filter は 0.01 dB 未満を素通しにするので、-D で音が早まらないよう deep-filter を呼ばない
    monkeypatch.setattr(export.shutil, "which", lambda cmd: None)
    project.cfg["export"] |= {"denoise": {"s01": {"atten_lim_db": lim}, "s02": True}, "denoise_atten_lim_db": 0}
    export.main(project, workers=["x264"])
    assert "deep-filter" not in denoise_calls(ffmpeg_calls)


def test_deep_filter_must_be_a_string(project, ffmpeg_calls):
    project.cfg["export"] |= {"denoise": {"s01": True}, "deep_filter": None}
    with pytest.raises(SystemExit, match="文字列で"):
        export.main(project, workers=["x264"])


def test_unexpected_error_in_worker_fails_the_run(project, ffmpeg_calls, monkeypatch):
    def broken(cmd, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(export.subprocess, "run", broken)
    with pytest.raises(SystemExit, match="失敗"):
        export.main(project, only=["s01"], workers=["x264"])


def test_denoise_without_deep_filter_stops_before_export(project, ffmpeg_calls, monkeypatch):
    monkeypatch.setattr(export.shutil, "which", lambda cmd: None)
    project.cfg["export"]["denoise"] = {"s01": True}
    with pytest.raises(SystemExit, match="deep-filter が見つかりません"):
        export.main(project, workers=["x264"])
    assert ffmpeg_calls == []


def test_denoise_not_needed_does_not_look_for_deep_filter(project, ffmpeg_calls, monkeypatch):
    monkeypatch.setattr(export.shutil, "which", lambda cmd: None)
    project.cfg["export"]["denoise"] = {"s01": True}
    export.main(project, only=["s02"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["measure", "output"]


def test_deep_filter_path_relative_to_project(project, ffmpeg_calls, monkeypatch):
    found = str(project.root / "bin" / "deep-filter")
    # 今いるフォルダに同じ相対パスがあっても、プロジェクトフォルダのほうを使う（実行はプロジェクトフォルダで行う）
    monkeypatch.setattr(export.shutil, "which", lambda cmd: cmd if cmd in (found, "bin/deep-filter") else None)
    project.cfg["export"] |= {"denoise": {"s01": True}, "deep_filter": "bin/deep-filter"}
    export.main(project, only=["s01"], workers=["x264"])
    assert ffmpeg_calls[2][0] == found


def test_denoise_cleans_up_when_deep_filter_fails(project, ffmpeg_calls, deep_filter, monkeypatch):
    project.cfg["export"]["denoise"] = {"s01": True}
    run = export.subprocess.run
    dirs = []

    def failing_run(cmd, **kw):
        if cmd[0] == DEEP_FILTER:
            dirs.append(Path(cmd[-1]).parent)
            raise subprocess.CalledProcessError(1, cmd)
        return run(cmd, **kw)

    monkeypatch.setattr(export.subprocess, "run", failing_run)
    with pytest.raises(SystemExit, match="s01"):
        export.main(project, only=["s01"], workers=["x264"])
    assert dirs and not dirs[0].exists()
    assert not list(project.out_dir.glob("*.mp4"))


def test_denoise_must_be_a_dict(project, ffmpeg_calls):
    project.cfg["export"]["denoise"] = ["s01"]
    with pytest.raises(SystemExit, match="セッション id ごと"):
        export.main(project, workers=["x264"])


@pytest.mark.parametrize("value, message", [
    ("strong", "true か"),
    ({"atten": 10}, "知らない項目"),
    ({"atten_lim_db": -1}, "0 以上の数値"),
    ({"atten_lim_db": "100"}, "0 以上の数値"),
    ({"atten_lim_db": float("nan")}, "0 以上の数値"),
    ({"atten_lim_db": float("inf")}, "0 以上の数値"),
])
def test_denoise_rejects_bad_settings(project, ffmpeg_calls, deep_filter, value, message):
    project.cfg["export"]["denoise"] = {"s01": value}
    with pytest.raises(SystemExit, match=message):
        export.main(project, workers=["x264"])
    assert ffmpeg_calls == []


def test_denoise_false_is_off(project, ffmpeg_calls, monkeypatch):
    monkeypatch.setattr(export.shutil, "which", lambda cmd: None)
    project.cfg["export"]["denoise"] = {"s01": False}
    export.main(project, only=["s01"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["measure", "output"]


def test_denoise_without_normalize(project, ffmpeg_calls, deep_filter):
    project.cfg["export"] |= {"denoise": {"s01": True}, "normalize": False}
    export.main(project, only=["s01"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["level", "extract", "deep-filter", "output"]
    output = ffmpeg_calls[-1]
    assert output[output.index("-af") + 1] == "apad=whole_dur=100.000,highpass=f=80"


def test_denoise_with_split_external_audio(tmp_path, ffmpeg_calls, deep_filter):
    files = [tmp_path / "rec.wav", tmp_path / "rec-1.wav"]
    for f in files:
        f.touch()
    p = make_project(tmp_path / "ext", audio_files=[str(f) for f in files])
    p.segments_json.write_text(json.dumps([{"id": "s01", "title": "a", "start": 100, "end": 200}]))
    p.__dict__["audio_lengths"] = [150.0, 10000.0]  # 区間が2つのファイルにまたがる
    p.__dict__["audio_offset"] = 0.0
    p.cfg["export"]["denoise"] = {"s01": True}
    export.main(p, only=["s01"], workers=["x264"])
    assert denoise_calls(ffmpeg_calls) == ["level", "extract", "deep-filter", "measure", "output"]
    extract = ffmpeg_calls[1]
    # concat で切り出してからノイズ除去し、計測と書き出しはノイズ除去した WAV を読む
    assert extract[extract.index("-f") + 1] == "concat"
    assert extract[extract.index("-ss") + 1] == "100.000"
    for cmd in ffmpeg_calls[3:]:
        assert not any(a.endswith("concat.txt") for a in cmd)


def test_denoise_warns_unknown_id(project, ffmpeg_calls, monkeypatch, capsys):
    monkeypatch.setattr(export.shutil, "which", lambda cmd: None)
    project.cfg["export"]["denoise"] = {"s99": True}
    export.main(project, only=["s01"], workers=["x264"])
    assert "s99" in capsys.readouterr().out
    assert denoise_calls(ffmpeg_calls) == ["measure", "output"]


def test_denoise_runs_at_most_two_sessions_at_once(project, ffmpeg_calls, deep_filter, monkeypatch):
    # 中間の WAV は書き出しが終わるまで残るので、一時フォルダが同時にあるのは2セッションまでにする（--fix-audio はワーカーが4つ）
    import threading
    import time

    project.segments_json.write_text(json.dumps([
        {"id": f"s{i}", "title": "a", "start": 100 * i, "end": 100 * i + 50} for i in range(1, 5)
    ]))
    project.cfg["export"]["denoise"] = {f"s{i}": True for i in range(1, 5)}
    project.out_dir.mkdir(exist_ok=True)
    for s in json.loads(project.segments_json.read_text()):
        (project.out_dir / f"{project.out_name(s)}.mp4").touch()
    real_tmp = export.tempfile.TemporaryDirectory
    lock = threading.Lock()
    live, peak = [0], [0]

    class TrackedTmp(real_tmp):
        def __enter__(self):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.05)
            return super().__enter__()

        def __exit__(self, *exc):
            with lock:
                live[0] -= 1
            return super().__exit__(*exc)

    monkeypatch.setattr(export.tempfile, "TemporaryDirectory", TrackedTmp)
    export.main(project, fix_audio=True)
    assert len([c for c in ffmpeg_calls if c[0] == DEEP_FILTER]) == 4
    assert peak[0] == 2


# --- 自動で見つからなかったセッション ---


def exported(calls):
    return sorted(Path(c[-1]).name.split("_")[0] for c in calls if c[-1] != "-")


def test_undecided_placement_is_not_exported(project, ffmpeg_calls, capsys):
    """仮置きのまま保存されている区間は書き出さず、書き出さないことを知らせる"""
    project.final_json.write_text(json.dumps([
        {"id": "s01", "start": 100, "end": 200},
        {"id": "s02", "start": 300, "end": 400, "provisional": True},
    ]))
    export.main(project, workers=["x264"])
    assert exported(ffmpeg_calls) == ["s01"]
    out = capsys.readouterr().out
    assert "書き出さないセッション: ['opening', 's02', 'sp01'," in out and "confcut review" in out


def test_missing_sessions_are_reported_when_exporting_detected_segments(project, ffmpeg_calls, capsys):
    """確認画面を一度も開かずに書き出したときも、見つからなかったセッションが抜けていることを知らせる"""
    export.main(project, workers=["x264"])
    assert exported(ffmpeg_calls) == ["s01", "s02"]
    assert "書き出さないセッション: ['opening', 'sp01', 'lt01', 'lt02', 'lt03', 'closing']" in capsys.readouterr().out


def test_only_with_undecided_session_says_what_to_do(project, ffmpeg_calls):
    project.final_json.write_text(json.dumps([{"id": "s02", "start": 300, "end": 400, "provisional": True}]))
    with pytest.raises(SystemExit, match="切り位置をまだ決めていない"):
        export.main(project, only=["s02"], workers=["x264"])
    assert ffmpeg_calls == []


def test_decided_placement_is_exported_like_any_other(project, ffmpeg_calls, capsys):
    project.final_json.write_text(json.dumps([{"id": "s02", "title": "b", "start": 300, "end": 400}]))
    export.main(project, workers=["x264"])
    assert exported(ffmpeg_calls) == ["s02"]
    notice = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("注意"))
    assert "'opening'" in notice and "'s02'" not in notice
    assert "'s01'" not in notice  # 自動で見つかっていてここにないのは、人が印を外したもの


def test_missing_sessions_are_reported_with_final_from_before(project, ffmpeg_calls, capsys):
    """仮置きを出さなかった版で保存した segments_final.json には、見つからなかったセッションの跡がない。それも知らせる"""
    project.final_json.write_text(json.dumps([{"id": "s01", "start": 100, "end": 200}]))
    export.main(project, workers=["x264"])
    assert "切り位置をまだ決めていないので書き出さないセッション: ['opening', 'sp01'," in capsys.readouterr().out
    with pytest.raises(SystemExit, match="切り位置をまだ決めていない"):
        export.main(project, only=["sp01"], workers=["x264"])
    project.segments_json.unlink()  # clean のあとは、見つからなかったのか印を外したのか分からないので、ないことだけを知らせる
    export.main(project, force=True, workers=["x264"])
    out = capsys.readouterr().out
    assert "segments_final.json にないので書き出さないセッション: ['opening', 's02'," in out and "まだ決めていない" not in out


def test_nothing_to_export_does_not_say_done(project, ffmpeg_calls, capsys):
    project.segments_json.write_text("[]")
    export.main(project, workers=["x264"])
    out = capsys.readouterr().out
    assert "書き出すセッションがありません" in out and "書き出し完了" not in out
