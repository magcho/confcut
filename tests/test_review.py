import errno
import http.client
import io
import json
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

from confcut import review

SEGS = [
    {"id": "s01", "title": "日本語のタイトル", "start": 100.0, "end": 200.0, "autoStart": 99.5, "autoEnd": 201.0},
    {"id": "s02", "start": 300.0, "end": 400.0},
]

LATEST = object()  # save() の既定: 送る直前に今の版を読む（開いたばかりのタブと同じ）


class ReviewServer:
    """review の配信サーバーを本当に立てて、HTTP で話しかけるための小さなクライアント"""

    def __init__(self, project, httpd):
        self.project = project
        self.httpd = httpd
        self.host, self.port = httpd.server_address[:2]

    def request(self, method, path, body=None, headers=None, with_headers=False):
        """(ステータス, 本文の bytes) を返す（with_headers なら応答ヘッダーも）。body は bytes ならそのまま送り、それ以外は JSON にして送る"""
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers={"Content-Type": "application/json", **(headers or {})})
            res = conn.getresponse()
            out = res.status, res.read()
            return (*out, res.headers) if with_headers else out
        finally:
            conn.close()

    def latest(self):
        """GET /segments の中身（ページを開いたときに読むもの）"""
        status, body = self.request("GET", "/segments")
        assert status == 200
        return json.loads(body)

    def save(self, body, version=LATEST, headers=None):
        """version に読んだときの版を渡す。None なら If-Match を付けない"""
        if version is LATEST:
            version = self.latest()["version"]
        if version is not None:
            headers = {"If-Match": f'"{version}"', **(headers or {})}
        return self.request("POST", "/save", body, headers)

    def saved(self):
        """segments_final.json の中身（なければ None）"""
        f = self.project.final_json
        return json.loads(f.read_text()) if f.exists() else None


@pytest.fixture
def review_server(project):
    """一時ディレクトリのプロジェクトに対して make_handler() のサーバーを空いているポートで立てる"""
    project.review_dir.mkdir(parents=True, exist_ok=True)
    httpd = review.ReviewHTTPServer(("127.0.0.1", 0), review.make_handler(project))
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    t.start()
    try:
        yield ReviewServer(project, httpd)
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=5)


def test_save_writes_final_json(review_server):
    status, _ = review_server.save(SEGS)
    assert status == 204
    assert review_server.saved() == SEGS
    assert review_server.project.load_segments()[0] == SEGS  # 書き出し側からもそのまま読める
    assert not review_server.project.final_json.with_suffix(".part.json").exists()  # 途中のファイルを残さない


def test_save_replaces_previous_save(review_server):
    review_server.save(SEGS)
    status, _ = review_server.save(SEGS[:1])
    assert status == 204
    assert review_server.saved() == SEGS[:1]


def test_broken_json_is_rejected_and_keeps_previous_save(review_server):
    review_server.save(SEGS)
    status, _ = review_server.save(b'[{"id": "s01", "start": 1')
    assert status == 400
    assert review_server.saved() == SEGS


@pytest.mark.parametrize("body", [
    {"id": "s01", "start": 1, "end": 2},  # 配列でない
    "s01",  # JSON の文字列
    [{"id": "s01", "start": 1}],  # end がない
    [{"start": 1, "end": 2}],  # id がない
    [{"id": "s01", "start": 1, "end": 2}, "x"],  # 一部だけおかしい
    [{"id": "s01", "start": "1", "end": 2}],  # start が数でない
    [{"id": "s01", "start": 1, "end": None}],  # end が数でない
    [{"id": "s01", "start": True, "end": 2}],  # 真偽値は数として扱わない
    [{"id": "s01", "start": float("nan"), "end": 2}],  # NaN
])
def test_unexpected_shape_is_rejected(review_server, body):
    status, _ = review_server.save(body)
    assert status == 400
    assert review_server.saved() is None


def test_other_post_path_is_not_found(review_server):
    status, _ = review_server.request("POST", "/other", SEGS)
    assert status == 404
    assert review_server.saved() is None


def test_get_serves_review_dir(review_server):
    (review_server.project.review_dir / "index.html").write_text("<p>ok</p>")
    status, body = review_server.request("GET", "/index.html")
    assert status == 200
    assert body == b"<p>ok</p>"


# --- 古いタブ・再読み込み・手での編集で、ほかの調整を上書きしない（版の確認） ---


def test_latest_before_first_save(review_server):
    assert review_server.latest() == {"version": review.NO_FILE, "segments": None}


def test_latest_returns_current_file_and_version(review_server):
    status, _, headers = review_server.request("POST", "/save", SEGS, headers={"If-Match": f'"{review.NO_FILE}"'}, with_headers=True)
    assert status == 204
    latest = review_server.latest()
    assert latest["segments"] == SEGS
    assert headers["ETag"] == f'"{latest["version"]}"'  # 保存の応答の版で、そのまま次の保存ができる
    assert review_server.save(SEGS[:1], version=latest["version"])[0] == 204


def test_stale_tab_cannot_overwrite_newer_save(review_server):
    """前に開いたままのタブ A が、あとから別のタブ B で直した内容を上書きしない"""
    review_server.save(SEGS)
    opened = review_server.latest()["version"]  # A と B が同じ内容を開く
    tab_b = [{**SEGS[0], "start": 111.0}, SEGS[1]]
    assert review_server.save(tab_b, version=opened)[0] == 204

    tab_a = [SEGS[0], {**SEGS[1], "end": 444.0}]  # A は B の変更を知らないまま s02 を直す
    status, body = review_server.save(tab_a, version=opened)
    assert status == 409
    assert json.loads(body)["version"] == review_server.latest()["version"]
    assert review_server.saved() == tab_b  # B の調整が残っている


def test_reloaded_tab_sees_latest_save(review_server):
    """再読み込みしたタブは、review 起動時の値ではなく今のファイルの内容から始まる"""
    review_server.save(SEGS)
    changed = [{**SEGS[0], "start": 111.0}, SEGS[1]]
    review_server.save(changed)
    assert review_server.latest()["segments"] == changed


def test_hand_edit_while_open_is_not_overwritten(review_server):
    review_server.save(SEGS)
    opened = review_server.latest()["version"]
    hand = [{**SEGS[0], "end": 222.0}, SEGS[1]]
    review_server.project.final_json.write_text(json.dumps(hand))  # review を動かしたまま手で直す
    assert review_server.save(SEGS, version=opened)[0] == 409
    assert review_server.saved() == hand
    assert review_server.latest()["segments"] == hand


def test_stale_tab_cannot_create_over_file_made_elsewhere(review_server):
    """まだファイルがない状態で開いたタブも、その後にできたファイルを上書きしない"""
    review_server.save(SEGS, version=review.NO_FILE)
    assert review_server.save(SEGS[:1], version=review.NO_FILE)[0] == 409
    assert review_server.saved() == SEGS


def test_save_without_version_is_rejected(review_server):
    """版を付けない保存（この仕組みより前に開いたタブなど）は、何を上書きするか分からないので断る"""
    review_server.save(SEGS)
    assert review_server.save(SEGS[:1], version=None)[0] == 428
    assert review_server.saved() == SEGS


def test_concurrent_saves_with_same_version_only_one_wins(review_server):
    review_server.save(SEGS)
    opened = review_server.latest()["version"]
    bodies = [[{**SEGS[0], "start": 100.0 + k}] for k in range(8)]
    results = [None] * len(bodies)

    def go(k):
        results[k] = review_server.save(bodies[k], version=opened)[0]

    threads = [threading.Thread(target=go, args=(k,)) for k in range(len(bodies))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [204] + [409] * (len(bodies) - 1)
    assert review_server.saved() == bodies[results.index(204)]


def test_broken_final_json_is_not_served_or_overwritten(review_server):
    review_server.project.final_json.write_text("[{broken")
    status, body = review_server.request("GET", "/segments")
    assert status == 500
    assert "segments_final.json" in json.loads(body)["error"]
    for version in (review.NO_FILE, "0123456789abcdef"):  # ページは版を知らないので、どの版で送っても通らない
        assert review_server.save(SEGS, version=version)[0] == 409
    assert review_server.project.final_json.read_text() == "[{broken"


# --- 接続切れのログ ---


def test_dropped_video_request_is_not_logged(review_server, capsys, monkeypatch):
    """動画の読み込みをブラウザが途中でやめたときの流れを本当に起こし、トレースバックが出ないことを見る"""
    (review_server.project.review_dir / "big.mp4").write_bytes(b"\0" * 20_000_000)
    seen = []
    original = review.ReviewHTTPServer.handle_error

    def record(self, request, client_address):
        seen.append(sys.exc_info()[1])
        original(self, request, client_address)

    monkeypatch.setattr(review.ReviewHTTPServer, "handle_error", record)
    s = socket.create_connection((review_server.host, review_server.port), timeout=5)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close() で RST を送る
        s.sendall(b"GET /big.mp4 HTTP/1.1\r\nHost: x\r\nRange: bytes=0-\r\n\r\n")
        s.recv(1000)
    finally:
        s.close()
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.02)
    assert seen and review.ReviewHTTPServer.is_dropped_connection(seen[0])  # 接続切れが本当に起きた
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("exc", [BrokenPipeError(), ConnectionResetError(), OSError(errno.EPROTOTYPE, "Protocol wrong type for socket")])
def test_connection_drop_is_not_logged(review_server, capsys, exc):
    try:
        raise exc
    except OSError:
        review_server.httpd.handle_error(None, ("127.0.0.1", 0))
    assert capsys.readouterr().err == ""


def test_other_errors_are_still_logged(review_server, monkeypatch):
    err = io.StringIO()
    monkeypatch.setattr("sys.stderr", err)
    try:
        raise ValueError("boom")
    except ValueError:
        review_server.httpd.handle_error(None, ("127.0.0.1", 0))
    assert "ValueError: boom" in err.getvalue()


def test_hand_edit_with_wrong_shape_is_reported(review_server):
    review_server.project.final_json.write_text("{}")
    status, body = review_server.request("GET", "/segments")
    assert status == 500
    assert "配列ではありません" in json.loads(body)["error"]


def test_shape_check_does_not_rely_on_assert():
    """python -O でも形のチェックが効く（assert に頼らない）"""
    with pytest.raises(ValueError):
        review.check_segments([{"id": "s01", "start": 1}])


def test_concurrent_saves_leave_no_temp_files(review_server):
    review_server.save(SEGS)
    threads = [threading.Thread(target=review_server.save, args=([{**SEGS[0], "start": 100.0 + k}],)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(x.name for x in review_server.project.root.iterdir() if "part" in x.name) == []
    assert review_server.saved()[0]["id"] == "s01"


def test_save_keeps_file_permissions(review_server):
    review_server.save(SEGS)
    f = review_server.project.final_json
    assert f.stat().st_mode & 0o777 != 0o600  # 一時ファイルの 0600 のままにならない
    f.chmod(0o640)
    review_server.save(SEGS[:1])
    assert f.stat().st_mode & 0o777 == 0o640


def test_build_without_wav_says_to_prepare(project):
    (project.segments_json).write_text("[]")
    with pytest.raises(SystemExit, match="confcut prepare"):
        review.build(project)


# --- 見つからなかったセッションの仮置きと、離れた位置のプレビュー ---


@pytest.fixture
def analyzed(project, monkeypatch):
    """s01 だけ見つかったプロジェクト。ffmpeg は動かさず、呼ばれたコマンドを ran に記録する"""
    project.__dict__["video_info"] = {"width": 1920, "height": 1080, "fps_num": 30000, "fps_den": 1001,
                                      "fps": 30000 / 1001, "duration": 8 * 3600.0}
    project.segments_json.write_text(json.dumps([{"id": "s01", "title": "a", "speaker": "", "start": 2500.0, "end": 3700.0}]))
    project.wav16k.parent.mkdir(parents=True)
    with wave.open(str(project.wav16k), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\x10" * 16000 * 100)  # 100 秒ぶん（それより後ろのプレビューは波形なし）
    project.ran = []

    def fake_run(cmd, **kw):
        project.ran.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")

    monkeypatch.setattr(review, "run", fake_run)
    return project


def page_data(p):
    html = (p.review_dir / "index.html").read_text()
    assert "__" not in re.sub(r"[\"'].*?[\"']", "", html)  # 置き場所が残っていない
    return {k: json.loads(re.search(rf"^const {k} = (.*?);(?:  //.*)?$", html, re.M)[1]) for k in ("DATA", "OVERVIEW", "WIN")}


def test_every_timetable_session_is_on_the_review_page(analyzed, capsys):
    review.build(analyzed)
    data = page_data(analyzed)["DATA"]
    assert sorted(s["id"] for s in data) == sorted(t["id"] for t in analyzed.talks)
    assert [s["start"] for s in data] == sorted(s["start"] for s in data)
    assert [s["id"] for s in data if not s.get("provisional")] == ["s01"]
    for s in data:
        for which in ("start", "end"):
            assert (analyzed.review_dir / s[f"clip_{which}"]).exists()
    assert "仮置きしました" in capsys.readouterr().out
    assert [s["id"] for s in analyzed.load_segments()[0]] == ["s01"]  # segments.json は見つかったものだけのまま


def test_review_page_opens_with_nothing_detected(analyzed):
    analyzed.segments_json.write_text("[]")
    review.build(analyzed)
    assert all(s["provisional"] for s in page_data(analyzed)["DATA"])


def test_wording_when_detection_is_turned_off(analyzed, capsys):
    """自動検出をしない設定のときに「見つからなかった」とは言わない"""
    analyzed.segments_json.write_text("[]")
    review.build(analyzed)
    assert "const DETECT = true;" in (analyzed.review_dir / "index.html").read_text()
    assert "自動で見つからなかった" in capsys.readouterr().out
    analyzed.cfg["caption"]["enabled"] = False
    review.build(analyzed)
    assert "const DETECT = false;" in (analyzed.review_dir / "index.html").read_text()
    out = capsys.readouterr().out
    assert "自動検出をしない設定なので" in out and "見つからなかった" not in out


def test_saved_session_that_detection_lost_stays_on_the_page(analyzed, capsys):
    """前に見つけて保存したセッションを、あとの segment が見つけられなくても、画面から（次の保存で）消えない"""
    analyzed.final_json.write_text(json.dumps([{"id": "s02", "start": 5000.0, "end": 6000.0}, {"id": "old", "start": 1, "end": 2}]))
    review.build(analyzed)
    s02 = next(s for s in page_data(analyzed)["DATA"] if s["id"] == "s02")
    assert (s02["saved"]["start"], s02["saved"]["end"], s02["saved"]["provisional"]) == (5000.0, 6000.0, None)
    assert abs(s02["clip_start_base"] - 4970) < 0.1  # プレビューは仮置きの位置ではなく、保存した位置
    assert "タイムテーブルにないセッションがあります: ['old']" in capsys.readouterr().out


def test_overview_has_volume_and_talk_runs(analyzed):
    analyzed.rms_json.write_text("[-90.0, -20.4, -21.6]")
    analyzed.layout_json.write_text(json.dumps([[t, 1.0 if t < 600 else 30.0] for t in range(0, 1200, 2)]))
    review.build(analyzed)
    page = page_data(analyzed)
    assert page["OVERVIEW"]["rms"] == [-90, -20, -22] and page["OVERVIEW"]["duration"] == 8 * 3600
    assert len(page["OVERVIEW"]["runs"]) == 1 and page["WIN"] == 30


@pytest.fixture
def clip_server(analyzed, review_server):
    return review_server  # 同じ project を配信する


def test_clip_far_from_the_cut(clip_server):
    p = clip_server.project
    p.transcript_dir.mkdir()
    (p.transcript_dir / "chunk_000.json").write_text(json.dumps([
        {"start": 9000, "end": 9010, "text": "近い"}, {"start": 9100, "end": 9110, "text": "遠い"}]))
    status, body = clip_server.request("POST", "/clip", {"at": 9000})
    got = json.loads(body)
    assert status == 200
    assert 8969.9 < got["base"] <= 8970 and [x["text"] for x in got["text"]] == ["近い"]
    assert (p.review_dir / got["clip"]).exists()
    n = len(p.ran)
    assert json.loads(clip_server.request("POST", "/clip", {"at": 9000})[1]) == got
    assert len(p.ran) == n  # 2 回目は使い回す
    assert not [f for f in (p.review_dir / "clips").iterdir() if ".part" in f.name]


@pytest.mark.parametrize(("at", "base"), [(-50, 0), (10**9, 8 * 3600 - 30)])
def test_clip_is_kept_inside_the_recording(clip_server, at, base):
    got = json.loads(clip_server.request("POST", "/clip", {"at": at})[1])
    assert abs(got["base"] - base) < 0.1


@pytest.mark.parametrize("body", [{}, [], {"at": "10"}, {"at": None}, {"at": True}, b'{"at": NaN}', b"{"])
def test_clip_rejects_bad_requests(clip_server, body):
    assert clip_server.request("POST", "/clip", body)[0] == 400
    assert clip_server.project.ran == []


def test_clip_only_accepts_json(clip_server):
    """別のサイトのページは、許可なしには JSON を送れない。ほかの形で送られても動画を作らない"""
    assert clip_server.request("POST", "/clip", {"at": 10}, headers={"Content-Type": "text/plain"})[0] == 415
    assert clip_server.project.ran == []


def test_failed_clip_is_reported_and_not_reused(clip_server, monkeypatch):
    def broken(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"half")
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(review, "run", broken)
    status, body = clip_server.request("POST", "/clip", {"at": 9000})
    assert status == 500 and "プレビューを作れませんでした" in json.loads(body)["error"]
    assert not list((clip_server.project.review_dir / "clips").glob("at_f*[0-9].mp4"))  # 書きかけを完成品として残さない


def test_undecided_placement_can_be_saved_and_read_back(review_server):
    segs = [SEGS[0], {**SEGS[1], "provisional": True}]
    assert review_server.save(segs)[0] == 204
    assert review_server.latest()["segments"] == segs
