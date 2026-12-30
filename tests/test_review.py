import errno
import http.client
import io
import json
import socket
import struct
import sys
import threading
import time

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
