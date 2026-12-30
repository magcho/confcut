import json
import subprocess
from pathlib import Path

import pytest

from confcut import export

DENOISE = "anlmdn=s=0.0002"


@pytest.fixture
def ffmpeg_calls(project, monkeypatch):
    """ffmpeg を実行せずにコマンドを記録する。音量は -20 LUFS と測れたことにする"""
    project.audio_files = []  # サンプルの外部音声は使わず、録画の音声を使う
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
