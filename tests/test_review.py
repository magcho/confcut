import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from confcut import review

SEGS = [
    {"id": "s01", "title": "日本語のタイトル", "start": 100.0, "end": 200.0, "autoStart": 99.5, "autoEnd": 201.0},
    {"id": "s02", "start": 300.0, "end": 400.0},
]


class ReviewServer:
    """review の配信サーバーを本当に立てて、HTTP で話しかけるための小さなクライアント"""

    def __init__(self, project, httpd):
        self.project = project
        self.host, self.port = httpd.server_address[:2]

    def request(self, method, path, body=None, headers=None):
        """(ステータス, 本文の bytes) を返す。body は bytes ならそのまま送り、それ以外は JSON にして送る"""
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers={"Content-Type": "application/json", **(headers or {})})
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    def save(self, body, headers=None):
        return self.request("POST", "/save", body, headers)

    def saved(self):
        """segments_final.json の中身（なければ None）"""
        f = self.project.final_json
        return json.loads(f.read_text()) if f.exists() else None


@pytest.fixture
def review_server(project):
    """一時ディレクトリのプロジェクトに対して make_handler() のサーバーを空いているポートで立てる"""
    project.review_dir.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), review.make_handler(project))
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
