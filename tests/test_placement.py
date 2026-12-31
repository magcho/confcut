"""見つからなかったセッションの仮置き。サンプルの録画は 09:30 開始"""
import pytest

from confcut import placement
from tests.conftest import make_project


def rec(hhmm):
    """時刻 → 録画（09:30 開始）の何秒目か"""
    h, m = hhmm.split(":")
    return (int(h) * 60 + int(m) - 570) * 60.0


def seg(tid, start, end):
    return {"id": tid, "title": tid, "speaker": "", "start": start, "end": end}


@pytest.fixture
def p(project):
    project.__dict__["video_info"] = {"duration": 8 * 3600.0}
    return project


def placed(p, segs):
    out = {s["id"]: s for s in placement.place_missing(p, segs)}
    assert set(out) == {t["id"] for t in p.talks} - {s["id"] for s in segs}  # 見つからなかったものは必ず全部置く
    assert all(0 <= s["start"] < s["end"] <= p.video_info["duration"] and s["provisional"] for s in out.values())
    return out


def test_talks_in_one_block_are_placed_one_after_another(p):
    out = placed(p, [])
    # 10:10〜10:55 に 2 本 → 22.5 分ずつ
    assert (out["s01"]["start"], out["s01"]["end"]) == (rec("10:10"), rec("10:10") + 1350)
    assert (out["s02"]["start"], out["s02"]["end"]) == (rec("10:10") + 1350, rec("10:55"))
    # lt03 は minutes: 5
    assert (out["lt03"]["start"], out["lt03"]["end"]) == (rec("13:20"), rec("13:25"))
    assert out["s02"]["planned_clock"] == "10:32:30" and out["s02"]["shift"] == 0


def test_found_sessions_are_not_placed(p):
    segs = [seg(t["id"], 100.0 * i, 100.0 * i + 50) for i, t in enumerate(p.talks)]
    assert placement.place_missing(p, segs) == []


def test_placed_with_the_delay_of_nearby_sessions(p):
    """その日の進行が押している（または録画の開始時刻がずれている）とき、近くのセッションのずれに合わせる"""
    late = 420
    segs = [seg("s01", rec("10:10") + late, rec("10:30") + late), seg("sp01", rec("11:10") + late, rec("11:20") + late)]
    out = placed(p, segs)
    assert out["s02"]["start"] == rec("10:10") + 1350 + late
    assert out["s02"]["shift"] == late


def test_one_wrong_match_does_not_move_the_others_away(p):
    segs = [seg("opening", rec("10:00"), rec("10:10")), seg("s01", rec("10:10"), rec("10:30")),
            seg("sp01", rec("16:00"), rec("16:05"))]  # sp01 だけ、予定から 5 時間近く離れた所で見つかった
    out = placed(p, segs)
    assert out["s02"]["start"] == rec("10:10") + 1350
    assert out["lt01"]["start"] == rec("13:00")  # sp01 の後ろのセッションも、sp01 に引きずられない


def test_does_not_overlap_neighbours(p):
    """前のセッションが延びたら、その終わりから。次のセッションの開始は越えない"""
    segs = [seg("s01", rec("10:10"), rec("10:40")), seg("sp01", rec("10:52"), rec("11:00"))]
    s02 = placed(p, segs)["s02"]
    assert (s02["start"], s02["end"]) == (rec("10:40"), rec("10:52"))
    assert s02["shift"] == 450  # 実際に置いた位置と予定の差（画面の説明に使う）


def test_no_room_between_neighbours_falls_back_to_plan(p):
    segs = [seg("s01", rec("10:10"), rec("10:55")), seg("sp01", rec("10:55"), rec("11:20"))]  # s02 ぶんまで s01 とみなされた
    s02 = placed(p, segs)["s02"]
    assert s02["end"] - s02["start"] == 1350 and not s02["outside"]


def test_planned_outside_the_recording_is_put_at_the_edge(p):
    p.cfg["recording_start"] = "10:30:00"  # 遅れて録画を始めた
    p.__dict__["video_info"] = {"duration": 3600.0}  # 11:30 まで
    out = placed(p, [])
    assert out["opening"]["outside"] and out["opening"]["start"] == 0
    assert out["closing"]["outside"] and out["closing"]["end"] == 3600
    assert not out["s02"]["outside"]


@pytest.mark.parametrize(("blocks", "expected"), [
    # 終わりが書かれていない枠は、次の枠の開始まで
    ([{"start": "10:00", "talks": ["a", "b"]}, {"start": "10:40", "end": "11:00", "talks": ["c"]}],
     {"a": ("10:00", "10:20"), "b": ("10:20", "10:40"), "c": ("10:40", "11:00")}),
    # 次の枠もなければ 20 分とみなす
    ([{"start": "10:00", "talks": ["a", "b"]}], {"a": ("10:00", "10:20"), "b": ("10:20", "10:40")}),
])
def test_block_without_end(tmp_path, blocks, expected):
    tt = {"blocks": [{**b, "talks": [{"id": i, "title": i} for i in b["talks"]]} for b in blocks]}
    p = make_project(tmp_path / "x", timetable=tt)
    assert placement.plan(p) == {k: (rec(a), rec(b)) for k, (a, b) in expected.items()}


def test_talk_with_its_own_start(tmp_path):
    tt = {"blocks": [{"start": "10:00", "end": "11:00", "talks": [
        {"id": "a", "title": "a"}, {"id": "b", "title": "b", "start": "10:35", "minutes": 10}, {"id": "c", "title": "c"}]}]}
    p = make_project(tmp_path / "x", timetable=tt)
    plan = placement.plan(p)
    assert plan["b"] == (rec("10:35"), rec("10:45")) and plan["c"][0] == rec("10:45")
