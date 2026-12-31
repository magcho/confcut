"""確認画面の JavaScript のうち、保存した内容の引き継ぎ（initState）と保存する中身（payload）を node で動かして確かめる。
node がなければ飛ばす（CI の ubuntu-latest と macos-latest には入っている）"""
import json
import re
import shutil
import subprocess
from importlib.resources import files

import pytest

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node がない")

AUTO = {"id": "s01", "title": "t", "speaker": "", "start": 100, "end": 200}
PLACED = {**AUTO, "provisional": True}


def reopen(session, saved, final_exists=True, edit=""):
    """保存した内容（saved）がある状態で画面を開いたときの (状態, そのまま保存した場合の中身)"""
    html = files("confcut").joinpath("review_template.html").read_text()
    code = re.search(r"^const nowFound = .*?(?=^const status = )", html, re.M | re.S)[0]
    data = [{**session, "saved": saved, "skipped": final_exists and saved is None}]
    js = f"""const FPS = 30, DATA = {json.dumps(data)}, clock = String;
{code}
state = initState(); {edit}
console.log(JSON.stringify([state[0], payload()[0] ?? null]));"""
    return json.loads(subprocess.run(["node", "-e", js], check=True, capture_output=True, text=True).stdout)


def test_placed_session_starts_undecided_and_is_saved_as_provisional():
    for final_exists in (False, True):  # 前の版で保存した segments_final.json には跡がない
        st, out = reopen(PLACED, None, final_exists)
        assert st["enabled"] is False
        assert (out["start"], out["end"], out["provisional"]) == (100, 200, True)


def test_ticking_a_placed_session_saves_it_as_decided():
    _, out = reopen(PLACED, None, edit="state[0].enabled = true;")
    assert "provisional" not in out and "autoStart" not in out


def test_decided_session_stays_where_it_was_saved():
    """仮置きの位置が変わっても、前の自動検出が見つけていたものでも、決めた位置のまま"""
    for saved in ({"start": 10, "end": 90}, {"start": 10, "end": 90, "autoStart": 10, "autoEnd": 90}):
        st, out = reopen(PLACED, saved)
        assert (st["start"], st["end"], st["enabled"]) == (10, 90, True)
        assert "provisional" not in out


def test_half_done_placement_survives_reload():
    saved = {"start": 130, "end": 230, "autoStart": 100, "autoEnd": 200, "provisional": True, "follow": "end"}
    st, out = reopen(PLACED, saved)
    assert (st["start"], st["end"], st["enabled"]) == (130, 230, False)
    assert st["follow"] == {"start": False, "end": True} and out["follow"] == "end"


def test_undecided_placement_found_later_uses_the_detected_position():
    saved = {"start": 40, "end": 140, "autoStart": 30, "autoEnd": 130, "provisional": True, "follow": "end"}
    st, out = reopen(AUTO, saved)
    assert (st["start"], st["end"], st["enabled"]) == (100, 200, True)
    assert st["follow"] == {"start": False, "end": False} and "provisional" not in out


def test_detected_session_as_before():
    assert reopen(AUTO, None, final_exists=False)[0]["enabled"] is True
    st, out = reopen(AUTO, None)  # 「書き出す」の印を外して保存したもの
    assert st["enabled"] is False and out is None
    st, out = reopen(AUTO, {"start": 90, "end": 150, "autoStart": 90, "autoEnd": 160})
    assert (st["start"], st["end"]) == (100, 150)  # 直していない方だけ、新しい自動値になる
    assert out["autoStart"] == 100


@pytest.mark.parametrize("outside", [False, True])
def test_placed_note_says_why(outside):
    """なぜ仮置きなのか。自動検出をしない設定のときは「見つからなかった」とは言わない"""
    html = files("confcut").joinpath("review_template.html").read_text()
    code = re.search(r"^const placedNote = .*?^};", html, re.M | re.S)[0]
    s = json.dumps({"planned_clock": "10:00:00", "shift": 0, "outside": outside})
    notes = [subprocess.run(["node", "-e", f"const DETECT = {d};\n{code}\nconsole.log(placedNote({s}))"],
                            check=True, capture_output=True, text=True).stdout for d in ("true", "false")]
    assert notes[0].startswith("自動で見つからなかったので、")
    assert notes[1].startswith("自動検出をしない設定なので、") and "見つから" not in notes[1]
    assert all(("範囲の外" in n) == outside for n in notes)
