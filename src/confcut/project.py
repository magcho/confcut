"""プロジェクト（1つの録画 = 1つのトラック）の設定と、各コマンドが共有する入出力の場所。

プロジェクトフォルダの中身:
  event.json            設定（confcut init で作る）
  timetable.json        タイムテーブル
  audio/                解析用の 16kHz 音声、1秒ごとの音量、外部音声とのズレ
  transcript/           文字起こし
  layout.json           登壇レイアウト判定
  ocr_cache.json        テロップ OCR のキャッシュ
  segments.json         自動検出した区間
  segments_final.json   確認画面で調整した区間（あれば書き出しはこちらを使う）
  review/               確認画面
  out/                  書き出した動画
"""
import copy
import json
import re
import subprocess
from functools import cached_property
from pathlib import Path

DEFAULTS = {
    "name": "",
    "video": None,
    "recording_start": None,
    "timetable": "timetable.json",
    "audio": {"files": [], "offset": "auto"},
    "layout": {"enabled": True, "crop": None, "ref_time": None, "min_run_sec": 60},
    "caption": {"enabled": True, "crop": None, "sample_sec": 20, "match_min": 0.45, "languages": ["ja-JP", "en-US"]},
    "trim": {"silence_db": -50},
    "transcribe": {"model": "mlx-community/whisper-large-v3-turbo", "language": "ja", "prompt": "", "chunk_min": 30},
    "review": {"port": 8765, "window_sec": 30},
    "export": {
        "pad": 0.0,
        "filename": "{id}_{title}",
        "workers": ["x264", "vt"],
        "x264_crf": 16,
        "vt_bitrate": "8M",
        "audio_bitrate": "256k",
        "normalize": True,
        "lufs": -16.0,
        "true_peak": -1.5,
        "highpass": 80,
        "video_filters": {},
        "audio_filters": {},
        "denoise": {},
        "denoise_atten_lim_db": 100,
        "deep_filter": "deep-filter",
    },
}


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def parse_hms(s):
    """'HH:MM' / 'HH:MM:SS' / 'HH:MM:SS.ss' → 秒"""
    parts = str(s).strip().split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"時刻の形式が違います: {s!r}（HH:MM か HH:MM:SS）")
    h, m = int(parts[0]), int(parts[1])
    sec = float(parts[2]) if len(parts) == 3 else 0.0
    return h * 3600 + m * 60 + sec


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def ffprobe_json(path, *args):
    r = run(["ffprobe", "-v", "error", "-of", "json", *args, str(path)], capture_output=True, text=True)
    return json.loads(r.stdout)


def media_duration(path):
    return float(ffprobe_json(path, "-show_entries", "format=duration")["format"]["duration"])


class Project:
    def __init__(self, root):
        self.root = Path(root).resolve()
        cfg_file = self.root / "event.json"
        if not cfg_file.exists():
            raise SystemExit(f"{cfg_file} がありません。先に `confcut init` でプロジェクトを作ってください。")
        self.cfg = deep_merge(DEFAULTS, json.loads(cfg_file.read_text()))
        if not self.cfg["video"]:
            raise SystemExit("event.json の video が空です。")
        self.video = self.path(self.cfg["video"])
        self.audio_files = [self.path(x) for x in self.cfg["audio"]["files"]]

    # ---- 場所 ----
    def path(self, p):
        p = Path(p).expanduser()
        return p if p.is_absolute() else (self.root / p).resolve()

    @property
    def wav16k(self):
        return self.root / "audio" / "full16k.wav"

    @property
    def rms_json(self):
        return self.root / "audio" / "rms_1s.json"

    @property
    def sync_json(self):
        return self.root / "audio" / "sync.json"

    @property
    def transcript_dir(self):
        return self.root / "transcript"

    @property
    def layout_json(self):
        return self.root / "layout.json"

    @property
    def ocr_cache(self):
        return self.root / "ocr_cache.json"

    @property
    def segments_json(self):
        return self.root / "segments.json"

    @property
    def final_json(self):
        return self.root / "segments_final.json"

    @property
    def review_dir(self):
        return self.root / "review"

    @property
    def out_dir(self):
        return self.root / "out"

    # ---- 録画 ----
    @cached_property
    def video_info(self):
        info = ffprobe_json(self.video, "-select_streams", "v:0",
                            "-show_entries", "stream=width,height,r_frame_rate:format=duration")
        st = info["streams"][0]
        num, den = (int(x) for x in st["r_frame_rate"].split("/"))
        return {"width": st["width"], "height": st["height"], "fps_num": num, "fps_den": den,
                "fps": num / den, "duration": float(info["format"]["duration"])}

    @cached_property
    def timetable(self):
        f = self.path(self.cfg["timetable"])
        if not f.exists():
            raise SystemExit(f"タイムテーブル {f} がありません。")
        return json.loads(f.read_text())

    @cached_property
    def rec0(self):
        """録画開始の時刻（その日の0時からの秒）"""
        s = self.cfg["recording_start"] or self.timetable.get("recording_start")
        if not s:
            raise SystemExit("event.json に recording_start（録画を開始した時刻 HH:MM:SS）を書いてください。")
        return parse_hms(s)

    @cached_property
    def talks(self):
        out = []
        for b in self.timetable["blocks"]:
            for t in b["talks"]:
                out.append(t | {"block_start": b["start"], "block_end": b.get("end"), "block_size": len(b["talks"]),
                                "kind": t.get("kind", b.get("kind", ""))})
        ids = [t["id"] for t in out]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise SystemExit(f"timetable.json の id が重複しています: {sorted(dup)}")
        return out

    def talk(self, tid):
        return next(t for t in self.talks if t["id"] == tid)

    def sched_offset(self, talk):
        """セッション（の枠）の予定開始が録画の何秒目か"""
        return parse_hms(talk.get("start") or talk["block_start"]) - self.rec0

    def expected_minutes(self, talk):
        if talk.get("minutes"):
            return float(talk["minutes"])
        if talk.get("block_end"):
            return (parse_hms(talk["block_end"]) - parse_hms(talk["block_start"])) / 60 / talk["block_size"]
        return None

    def clock(self, sec, ms=False):
        x = self.rec0 + sec
        s = int(x)
        base = f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
        return f"{base}.{int((x - s) * 1000):03d}" if ms else base

    def to_rec(self, value):
        """数値はそのまま録画内の秒、'HH:MM[:SS]' は時刻として録画内の秒に変換"""
        if isinstance(value, (int, float)):
            return float(value)
        return parse_hms(value) - self.rec0

    # ---- 外部音声（レコーダーの WAV など） ----
    @cached_property
    def audio_lengths(self):
        return [media_duration(f) for f in self.audio_files]

    @cached_property
    def audio_offset(self):
        """録画の t 秒 = 外部音声（連結）の t + offset 秒"""
        off = self.cfg["audio"]["offset"]
        if off != "auto":
            return float(off)
        if self.sync_json.exists():
            return json.loads(self.sync_json.read_text())["offset"]
        raise SystemExit("外部音声とのズレが未計測です。`confcut sync` を実行してください。")

    def external_input(self, start, dur):
        """録画の start 秒から dur 秒ぶんに当たる外部音声を読む ffmpeg 入力引数。
        1つのファイルに収まるなら直接シークする（concat 経由のシークは先頭から読むので遅い）。"""
        t = start + self.audio_offset
        for f, length in zip(self.audio_files, self.audio_lengths):
            if t < 0:
                break
            if t + dur <= length:
                return ["-ss", f"{t:.3f}", "-t", f"{dur:.3f}", "-i", str(f)]
            if t < length:
                break
            t -= length
        concat = self.root / "audio" / "concat.txt"
        concat.parent.mkdir(exist_ok=True)
        concat.write_text("".join(f"file '{f}'\n" for f in self.audio_files))
        return ["-f", "concat", "-safe", "0", "-ss", f"{max(0.0, start + self.audio_offset):.3f}",
                "-t", f"{dur:.3f}", "-i", str(concat)]

    # ---- 区間 ----
    def load_segments(self, prefer_final=True):
        """区間のリストと、読んだファイル。segments_final.json には、確認画面でまだ決めていない仮置きの区間
        （"provisional": true）も入っていることがある。書き出しに使うときは除くこと"""
        if prefer_final and self.final_json.exists():
            return json.loads(self.final_json.read_text()), self.final_json
        if self.segments_json.exists():
            return json.loads(self.segments_json.read_text()), self.segments_json
        raise SystemExit("segments.json がありません。先に `confcut segment` を実行してください。")

    def out_name(self, seg):
        talk = next((t for t in self.talks if t["id"] == seg["id"]), {})
        fields = {"id": seg["id"], "title": seg.get("title", ""), "speaker": seg.get("speaker", "")} | {
            k: v for k, v in talk.items() if isinstance(v, (str, int, float))}
        name = self.cfg["export"]["filename"].format_map(_Missing(fields))
        return re.sub(r'[\\/:*?"<>|\n]', "_", name).strip()[:80]


class _Missing(dict):
    def __missing__(self, k):
        return ""
