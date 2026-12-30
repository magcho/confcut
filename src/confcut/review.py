"""各境界の前後をプレビュー用の短い動画にし、タイムラインで切り位置を調整する確認画面 review/index.html を作って配信する。
画面での調整は自動で segments_final.json に保存される（サーバー経由）。

古いタブや手で直したファイルを上書きしないように、保存は版（ファイル内容のハッシュ）を確かめてから行う。
  GET  /segments  今の segments_final.json と版を返す（ページは開いたときにこれを読む）
  POST /save      If-Match に読んだときの版を付けて送る。版が違えば 409 で断り、ファイルは変えない
"""
import functools
import hashlib
import json
import math
import sys
import threading
import wave
import webbrowser
from http.server import ThreadingHTTPServer
from importlib.resources import files

import numpy as np
from RangeHTTPServer import RangeRequestHandler

from . import transcribe
from .project import run

PEAK_HZ = 100  # 波形は10msごとの最大振幅


def build(p):
    segs, _ = p.load_segments(prefer_final=False)
    final = {s["id"]: s for s in json.loads(p.final_json.read_text())} if p.final_json.exists() else None
    win = int(p.cfg["review"]["window_sec"])
    clips = p.review_dir / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    text = transcribe.load(p)

    with wave.open(str(p.wav16k)) as w:
        sr = w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16)

    fps = p.video_info["fps"]

    def make_clip(name, center):
        # 元動画のフレーム境界から切り出す。こうするとクリップ内の時刻 + base がそのまま元動画のフレーム時刻になる
        # （整数秒から切ると、29.97fps などではクリップのフレームが元動画とフレーム未満ずれる）
        n0 = max(0, math.floor((center - win) * fps))
        base = n0 / fps
        stem = f"{name}_f{n0}"
        path = clips / f"{stem}.mp4"
        if not path.exists():
            # 切り捨てて書くことで、丸め誤差で先頭フレーム n0 を落とさないようにする
            run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{math.floor(base * 1e6) / 1e6:.6f}", "-t", f"{2 * win}",
                 "-i", str(p.video), "-vf", "scale=640:-2", "-c:v", "h264_videotoolbox", "-b:v", "1500k",
                 "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(path)])
        strip = clips / f"{stem}_strip.jpg"
        if not strip.exists():
            run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
                 "-vf", f"fps=1,scale=96:-2,tile={2 * win}x1", "-frames:v", "1", "-q:v", "4", str(strip)])
        peaks = clips / f"{stem}_peaks.json"
        if not peaks.exists():
            a = int(base * sr)
            x = np.abs(audio[a:a + 2 * win * sr].astype(np.int32))
            step = sr // PEAK_HZ
            x = x[:len(x) // step * step].reshape(-1, step).max(axis=1)
            peaks.write_text(json.dumps((np.sqrt(x / 32768) * 255).astype(int).tolist()))
        return f"clips/{stem}.mp4", base

    for s in segs:
        sv = final.get(s["id"]) if final is not None else None
        s["saved"] = sv and {k: sv.get(k) for k in ("start", "end", "autoStart", "autoEnd")}
        s["skipped"] = final is not None and sv is None
        for which in ("start", "end"):
            center = sv[which] if sv else s[which]
            s[f"clip_{which}"], s[f"clip_{which}_base"] = make_clip(f'{s["id"]}_{which}', center)
            s[f"text_{which}"] = [x for x in text if center - 25 <= x["start"] <= center + 25]
        s["expected_min"] = p.expected_minutes(p.talk(s["id"]))
        print("clip", s["id"], flush=True)

    info = p.video_info
    page = (files("confcut").joinpath("review_template.html").read_text()
            .replace("__DATA__", json.dumps(segs, ensure_ascii=False))
            .replace("__TITLE__", json.dumps(p.cfg["name"] or p.timetable.get("event", "") or p.root.name, ensure_ascii=False))
            .replace("__REC0__", str(p.rec0))
            .replace("__FPS_NUM__", str(info["fps_num"])).replace("__FPS_DEN__", str(info["fps_den"])))
    (p.review_dir / "index.html").write_text(page)
    print("→", (p.review_dir / "index.html").relative_to(p.root))


NO_FILE = "none"  # segments_final.json がまだないときの版


def read_final(path):
    """(版, 中身の bytes) を返す。版はファイル内容のハッシュ（更新時刻と違い、すぐ後の書き換えや手での編集も取りこぼさない）"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return NO_FILE, None
    return version_of(raw), raw


def version_of(raw):
    return hashlib.sha256(raw).hexdigest()[:16]


def make_handler(p):
    lock = threading.Lock()  # 版の確認から書き込みまでを、同時に来た保存と混ざらないようにする

    class Handler(RangeRequestHandler):
        def send_json(self, status, obj, version=None):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if version is not None:
                self.send_header("ETag", f'"{version}"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split("?")[0] != "/segments":
                return super().do_GET()
            with lock:
                version, raw = read_final(p.final_json)
            try:
                segments = None if raw is None else json.loads(raw)
            except ValueError as e:
                # 手で直して壊れたときなど。ページは保存できない状態で開き、壊れたファイルを上書きしない
                self.send_json(500, {"error": f"{p.final_json.name} を読めません: {e}"})
                return
            self.send_json(200, {"version": version, "segments": segments}, version)

        def do_POST(self):
            if self.path != "/save":
                self.send_error(404)
                return
            try:
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert isinstance(data, list) and all({"id", "start", "end"} <= set(x) for x in data)
            except Exception as e:  # noqa: BLE001
                self.send_error(400, str(e))
                return
            expected = (self.headers.get("If-Match") or "").strip().strip('"')
            if not expected:
                # 版を知らない保存（この仕組みより前に開いたタブなど）は、何を上書きするか分からないので断る
                self.send_json(428, {"error": "If-Match がありません。ページを再読み込みしてください"})
                return
            with lock:
                current, _ = read_final(p.final_json)
                if expected != current:
                    self.send_json(409, {"error": "segments_final.json が別の場所で更新されています", "version": current}, current)
                    return
                raw = json.dumps(data, ensure_ascii=False, indent=1).encode()
                tmp = p.final_json.with_suffix(".part.json")
                tmp.write_bytes(raw)
                tmp.replace(p.final_json)
                # 書いた bytes から版を出す（読み直すと、その間の手での編集を自分の版として返してしまう）
                current = version_of(raw)
            self.send_response(204)
            self.send_header("ETag", f'"{current}"')
            self.end_headers()

        def log_message(self, fmt, *args):
            pass

    return functools.partial(Handler, directory=str(p.review_dir))


class ReviewHTTPServer(ThreadingHTTPServer):
    # ブラウザが動画の読み込みを途中でやめると、書き込み中の接続が切れてトレースバックが大量に出る。害はないので出さない
    QUIET_ERRORS = (BrokenPipeError, ConnectionResetError)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], self.QUIET_ERRORS):
            return
        super().handle_error(request, client_address)


def serve(p, port=None, open_browser=True):
    port = port or p.cfg["review"]["port"]
    httpd = ReviewHTTPServer(("127.0.0.1", port), make_handler(p))
    url = f"http://127.0.0.1:{port}/"
    print(f"確認画面: {url}  （調整は {p.final_json.name} に自動保存。終了は Ctrl+C）")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n終了しました")
