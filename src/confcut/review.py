"""各境界の前後をプレビュー用の短い動画にし、タイムラインで切り位置を調整する確認画面 review/index.html を作って配信する。
画面での調整は自動で segments_final.json に保存される（サーバー経由）。

自動で見つからなかったセッションも、タイムテーブルの位置に仮置きして（placement.py）必ず画面に出す。
人が「書き出す」に印を付けるまでは "provisional": true を付けて保存し、書き出しには使わない。

古いタブや手で直したファイルを上書きしないように、保存は版（ファイル内容のハッシュ）を確かめてから行う。
  GET  /segments  今の segments_final.json と版を返す（ページは開いたときにこれを読む）
  POST /save      If-Match に読んだときの版を付けて送る。版が違えば 409、版がなければ 428 で断り、ファイルは変えない。
                  保存できたら新しい版を ETag で返す（ページは次の保存にそれを使う）
  POST /clip      {"at": 録画内の秒} の前後のプレビューを作って返す（切り位置を離れた所へ動かすとき）
"""
import contextlib
import errno
import functools
import hashlib
import json
import math
import os
import stat
import subprocess
import tempfile
import sys
import threading
import wave
import webbrowser
from http.server import ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import urlsplit

import numpy as np
from RangeHTTPServer import RangeRequestHandler

from . import segment, transcribe
from .placement import place_missing
from .project import run

PEAK_HZ = 100  # 波形は10msごとの最大振幅


def make_clip(p, name, center):
    """center 秒の前後 window_sec 秒の、プレビュー用の動画・サムネイル・波形を review/clips/ に作る（あれば使い回す）。
    (ページから見た動画のパス, 動画の先頭が録画の何秒目か) を返す。

    どれも一時ファイルに書いてから置きかえる（途中で止めたときの壊れたファイルを、次から使い回さないように）。"""
    win = int(p.cfg["review"]["window_sec"])
    clips = p.review_dir / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    fps = p.video_info["fps"]
    # 元動画のフレーム境界から切り出す。こうするとクリップ内の時刻 + base がそのまま元動画のフレーム時刻になる
    # （整数秒から切ると、29.97fps などではクリップのフレームが元動画とフレーム未満ずれる）
    n0 = max(0, math.floor((center - win) * fps))
    base = n0 / fps
    stem = f"{name}_f{n0}"
    path = clips / f"{stem}.mp4"
    if not path.exists():
        # 切り捨てて書くことで、丸め誤差で先頭フレーム n0 を落とさないようにする
        part = clips / f"{stem}.part.mp4"
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{math.floor(base * 1e6) / 1e6:.6f}", "-t", f"{2 * win}",
             "-i", str(p.video), "-vf", "scale=640:-2", "-c:v", "h264_videotoolbox", "-b:v", "1500k",
             "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(part)])
        part.replace(path)
    strip = clips / f"{stem}_strip.jpg"
    if not strip.exists():
        part = clips / f"{stem}_strip.part.jpg"
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
             "-vf", f"fps=1,scale=96:-2,tile={2 * win}x1", "-frames:v", "1", "-q:v", "4", str(part)])
        part.replace(strip)
    peaks = clips / f"{stem}_peaks.json"
    if not peaks.exists():
        with wave.open(str(p.wav16k)) as w:
            sr = w.getframerate()
            w.setpos(min(int(base * sr), w.getnframes()))
            x = np.abs(np.frombuffer(w.readframes(2 * win * sr), np.int16).astype(np.int32))
        step = sr // PEAK_HZ
        x = x[:len(x) // step * step].reshape(-1, step).max(axis=1)
        write_atomic(peaks, json.dumps((np.sqrt(x / 32768) * 255).astype(int).tolist()).encode())
    return f"clips/{stem}.mp4", base


def words_near(p, text, center):
    """center 秒の前後のプレビューに出す文字起こし"""
    win = int(p.cfg["review"]["window_sec"])
    return [x for x in text if center - win <= x["end"] and x["start"] <= center + win]


def overview(p):
    """離れた位置を探すための、録画全体の見取り図: 1秒ごとの音量と、登壇中と判定した区間"""
    rms = json.loads(p.rms_json.read_text()) if p.rms_json.exists() else []
    runs = []
    if p.cfg["layout"]["enabled"] and p.layout_json.exists() and json.loads(p.layout_json.read_text()):
        runs = segment.talk_runs(p, quiet=True)
    return {"duration": p.video_info["duration"], "rms": [round(v) for v in rms], "runs": runs}


def build(p):
    segs, _ = p.load_segments(prefer_final=False)
    if not p.wav16k.exists():  # confcut clean で消したあとなど
        raise SystemExit(f"{p.wav16k.relative_to(p.root)} がありません。先に `confcut prepare` を実行してください。")
    placed = place_missing(p, segs)
    segs = sorted(segs + placed, key=lambda s: s["start"])
    if placed:
        what = "自動で見つからなかったセッションを" if p.cfg["caption"]["enabled"] else "自動検出をしない設定なので、セッションを"
        print(f"{what}タイムテーブルの位置に仮置きしました: {[s['id'] for s in placed]}\n"
              "      確認画面で切り位置を決めて「書き出す」に印を付けるまで、書き出されません。")
    final = {s["id"]: s for s in json.loads(p.final_json.read_text())} if p.final_json.exists() else None
    lost = [i for i in (final or {}) if i not in {s["id"] for s in segs}]
    if lost:
        # 確認画面はタイムテーブルにあるセッションだけを保存するので、ここにないものは次の保存で segments_final.json から消える
        print(f"注意: {p.final_json.name} にあるのにタイムテーブルにないセッションがあります: {lost}\n"
              f"      確認画面で保存すると、これらは {p.final_json.name} から消えます（書き出されなくなります）。"
              f"残したいなら、保存する前に {p.final_json.name} を写しておいてください。")
    text = transcribe.load(p)

    for s in segs:
        sv = final.get(s["id"]) if final is not None else None
        s["saved"] = sv and {k: sv.get(k) for k in ("start", "end", "autoStart", "autoEnd", "provisional", "follow")}
        s["skipped"] = final is not None and sv is None
        for which in ("start", "end"):
            center = sv[which] if sv else s[which]
            s[f"clip_{which}"], s[f"clip_{which}_base"] = make_clip(p, f'{s["id"]}_{which}', center)
            s[f"text_{which}"] = words_near(p, text, center)
        s["expected_min"] = p.expected_minutes(p.talk(s["id"]))
        print("clip", s["id"], flush=True)

    info = p.video_info
    page = (files("confcut").joinpath("review_template.html").read_text()
            .replace("__DATA__", json.dumps(segs, ensure_ascii=False))
            .replace("__DETECT__", json.dumps(bool(p.cfg["caption"]["enabled"])))
            .replace("__OVERVIEW__", json.dumps(overview(p)))
            .replace("__WINDOW__", str(int(p.cfg["review"]["window_sec"])))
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


def check_segments(data):
    """保存する区間の形を確かめる（assert だと python -O で消えるので、例外で断る）"""
    if not isinstance(data, list):
        raise ValueError("区間の配列ではありません")
    for x in data:
        if not isinstance(x, dict) or not {"id", "start", "end"} <= set(x):
            raise ValueError(f"id / start / end のない区間があります: {x!r}")
        for k in ("start", "end"):
            if isinstance(x[k], bool) or not isinstance(x[k], (int, float)) or not math.isfinite(x[k]):
                raise ValueError(f"{x['id']} の {k} が数ではありません: {x[k]!r}")
    return data


# 普通に作ったファイルと同じ権限。umask は読むだけでも書きかえが要るので、スレッドが動き出す前の読み込み時に一度だけ読む
_umask = os.umask(0)
os.umask(_umask)
NEW_FILE_MODE = 0o666 & ~_umask


def write_atomic(path, raw):
    """同じフォルダの一時ファイルに書いてから置きかえる（一時ファイルは毎回別の名前にして、ほかの書き込みとぶつけない）"""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = NEW_FILE_MODE
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.stem}.", suffix=".part.json")
    try:
        with os.fdopen(fd, "wb") as w:
            os.fchmod(w.fileno(), mode)  # mkstemp は 0600 で作るので、前のファイルの権限に合わせる
            w.write(raw)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def make_handler(p):
    lock = threading.Lock()  # 版の確認から書き込みまでを、同時に来た保存と混ざらないようにする
    clip_lock = threading.Lock()  # プレビューは1つずつ作る（同じ場所を同時に頼まれても、同じファイルに書き合わない）

    class Handler(RangeRequestHandler):
        def send_json(self, status, obj, version=None):
            body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if version is not None:
                self.send_header("ETag", f'"{version}"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if urlsplit(self.path).path != "/segments":
                return super().do_GET()
            with lock:
                version, raw = read_final(p.final_json)
            try:
                segments = None if raw is None else check_segments(json.loads(raw))
            except ValueError as e:
                # 手で直して壊れたときなど。ページは保存できない状態で開き、壊れたファイルを上書きしない
                self.send_json(500, {"error": f"{p.final_json.name} を読めません: {e}"})
                return
            self.send_json(200, {"version": version, "segments": segments}, version)

        def do_POST(self):
            path = urlsplit(self.path).path
            if path == "/clip":
                self.post_clip()
                return
            if path != "/save":
                self.send_error(404)
                return
            try:
                data = check_segments(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            except Exception as e:  # noqa: BLE001  壊れた JSON、Content-Length がない、形が違う、など
                self.send_json(400, {"error": str(e)})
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
                write_atomic(p.final_json, raw)
                # 書いた bytes から版を出す（読み直すと、その間の手での編集を自分の版として返してしまう）
                current = version_of(raw)
            self.send_response(204)
            self.send_header("ETag", f'"{current}"')
            self.end_headers()

        def post_clip(self):
            # ほかのサイトのページから勝手に動画を作らされないように、JSON だけを受ける（ブラウザは別サイトへ JSON を送る前に許可を求める）
            if self.headers.get_content_type() != "application/json":
                self.send_json(415, {"error": "application/json で送ってください"})
                return
            try:
                at = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["at"]
                if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
                    raise ValueError(f"at が数ではありません: {at!r}")
            except Exception as e:  # noqa: BLE001  壊れた JSON、Content-Length がない、at がない、など
                self.send_json(400, {"error": str(e)})
                return
            at = min(max(at, 0.0), p.video_info["duration"])
            try:
                with clip_lock:
                    clip, base = make_clip(p, "at", at)
            except (OSError, subprocess.CalledProcessError) as e:
                self.send_json(500, {"error": f"プレビューを作れませんでした: {e}"})
                return
            try:
                text = words_near(p, transcribe.load(p), at)
            except ValueError:  # 別に動かしている confcut transcribe が、ちょうど書いている途中など
                text = []
            self.send_json(200, {"clip": clip, "base": base, "text": text})

        def log_message(self, fmt, *args):
            pass

    return functools.partial(Handler, directory=str(p.review_dir))


class ReviewHTTPServer(ThreadingHTTPServer):
    # ブラウザが動画の読み込みを途中でやめると、書き込み中の接続が切れてトレースバックが大量に出る。害はないので出さない
    QUIET_ERRORS = (BrokenPipeError, ConnectionResetError)

    @classmethod
    def is_dropped_connection(cls, e):
        # macOS では、切れかけの接続に書くと EPIPE ではなく EPROTOTYPE になることがある（同じ「相手が切った」）
        return isinstance(e, cls.QUIET_ERRORS) or (isinstance(e, OSError) and e.errno == errno.EPROTOTYPE)

    def handle_error(self, request, client_address):
        if self.is_dropped_connection(sys.exc_info()[1]):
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
