import json

import numpy as np
import pytest

from confcut import layout, segment


def test_norm_ignores_width_case_spaces_and_punctuation():
    assert segment.norm("Ｔｙｐｅ　で 設計・を「語る」！") == "typeで設計を語る"


@pytest.mark.parametrize(("text", "tid"), [
    ("型で設計を語る 山田 太郎/taro", "s01"),
    ("ビルドを速くする10の方法 鈴木 花子", "s02"),
    ("ビルドの話 鈴木花子", "s02"),  # タイトルが崩れても登壇者名で拾う
    ("休憩中・まもなく再開します", None),
    ("", None),
])
def test_match(project, text, tid):
    assert segment.match(project, text)[0] == tid


def test_match_respects_threshold(project):
    _, score = segment.match(project, "型で設計")
    project.cfg["caption"]["match_min"] = score + 0.01
    assert segment.match(project, "型で設計")[0] is None


def test_otsu_splits_two_groups():
    rng = np.random.default_rng(0)
    d = np.concatenate([rng.normal(2, 1, 500), rng.normal(30, 3, 500)])
    assert 6 < segment.otsu(d) < 24


def write_layout(p, spans, total=1200, step=2.0):
    """spans の区間だけ差が小さい（登壇中）layout.json を作る"""
    rng = np.random.default_rng(1)
    rows = []
    for t in np.arange(0, total, step):
        talking = any(a <= t < b for a, b in spans)
        rows.append([float(t), float(rng.normal(1, 0.5) if talking else rng.normal(25, 2))])
    p.layout_json.write_text(json.dumps(rows))


def test_talk_runs_finds_talks_and_drops_short_ones(project):
    write_layout(project, [(100, 400), (500, 530), (700, 1000)])
    runs = segment.talk_runs(project)
    assert len(runs) == 2  # 30秒の区間は min_run_sec(60) 未満なので捨てる
    for (a, b), (ea, eb) in zip(runs, [(100, 400), (700, 1000)]):
        assert abs(a - ea) <= 10 and abs(b - eb) <= 10


def test_talk_runs_ignores_short_noise(project):
    rows = [[float(t), 1.0] for t in range(0, 600, 2)]
    for r in rows:
        if 300 <= r[0] < 304:
            r[1] = 30.0  # 4秒だけ休憩画面に見える
    rows += [[float(t), 30.0] for t in range(600, 1200, 2)]
    project.layout_json.write_text(json.dumps(rows))
    runs = segment.talk_runs(project)
    assert len(runs) == 1 and runs[0][0] == 0 and abs(runs[0][1] - 600) <= 10


def test_talk_runs_whole_video_when_layout_disabled(project):
    project.cfg["layout"]["enabled"] = False
    project.__dict__["video_info"] = {"duration": 1234.0}
    assert segment.talk_runs(project) == [(0.0, 1234.0)]


def test_layout_ref_time(project):
    assert layout.ref_time(project) == 50 * 60  # event.json の "10:20"
    project.cfg["layout"]["ref_time"] = None
    assert layout.ref_time(project) == 40 * 60 + 600  # opening を飛ばして s01 の開始10分後


def test_crop_filter():
    assert layout.crop_filter([340, 620, 1550, 420]).startswith("crop=340:620:1550:420,scale=")


def test_caption_disabled_skips_detection(project, capsys):
    """テロップのない配信では、layout.crop も caption.crop もなしで analyze が最後まで進む"""
    project.cfg["caption"] |= {"enabled": False, "crop": None}
    project.cfg["layout"]["crop"] = None
    layout.main(project)
    segment.main(project)
    assert json.loads(project.segments_json.read_text()) == []
    assert not project.layout_json.exists()
    assert "全 8 セッション" in capsys.readouterr().out


def test_missing_sessions_are_announced(project, monkeypatch, capsys):
    """見つからなかったセッションは segments.json に書かず、確認画面に仮置きすると知らせる"""
    project.cfg["layout"]["enabled"] = False
    project.__dict__["video_info"] = {"duration": 4000.0}
    monkeypatch.setattr(segment.Labeler, "__call__", lambda self, t: "s01" if 2400 <= t < 3600 else None)
    segment.main(project)
    assert [s["id"] for s in json.loads(project.segments_json.read_text())] == ["s01"]
    out = capsys.readouterr().out
    assert "見つからなかったセッション: ['opening', 's02'," in out and "仮置き" in out
