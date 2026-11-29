"""解析用の音声を用意する: 16kHz モノラル WAV、1秒ごとの音量、外部音声とのズレ。"""
import json
import wave

import numpy as np

from .project import run

SR = 16000


def extract(p, force=False):
    p.wav16k.parent.mkdir(exist_ok=True)
    if p.wav16k.exists() and not force:
        print(f"skip: {p.wav16k.name} は作成済み")
        return
    print("録画から 16kHz モノラル音声を取り出しています…")
    tmp = p.wav16k.with_suffix(".part.wav")
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", str(p.video),
         "-vn", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(tmp)])
    tmp.rename(p.wav16k)


def rms(p, force=False):
    """1秒ごとの RMS（dBFS）。無音は -90。ミュート区間で区間の端を詰めるのに使う。"""
    if p.rms_json.exists() and not force:
        print(f"skip: {p.rms_json.name} は作成済み")
        return
    out = []
    with wave.open(str(p.wav16k)) as w:
        while True:
            buf = w.readframes(SR * 600)
            if not buf:
                break
            x = np.frombuffer(buf, np.int16).astype(np.float64) / 32768
            n = len(x) // SR * SR
            blocks = [x[:n].reshape(-1, SR)] + ([x[n:][None, :]] if len(x) > n else [])
            for b in blocks:
                r = np.sqrt((b ** 2).mean(axis=1))
                out += [round(float(20 * np.log10(v)), 2) if v > 0 else -90.0 for v in r]
    p.rms_json.write_text(json.dumps(out))
    print(f"音量: {len(out)} 秒ぶん → {p.rms_json.name}")


def _read16k(p, start, dur):
    with wave.open(str(p.wav16k)) as w:
        w.setpos(int(start * SR))
        return np.frombuffer(w.readframes(int(dur * SR)), np.int16).astype(np.float32)


def _read_external(p, start, dur):
    """外部音声を「offset=0 とみなして」録画の start 秒から読む"""
    total = sum(p.audio_lengths)
    start = max(0.0, min(start, total - dur))
    t, args = start, None
    for f, length in zip(p.audio_files, p.audio_lengths):
        if t + dur <= length:
            args = ["-ss", f"{t:.3f}", "-t", f"{dur:.3f}", "-i", str(f)]
            break
        t -= length
    if args is None:
        return None, start
    r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", *args, "-ac", "1", "-ar", str(SR),
             "-f", "s16le", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32), start


def sync(p, search=2.0, win=30.0, points=5):
    """録画の音声と外部音声の相互相関からズレを測り audio/sync.json に保存する。
    録画内の何か所かで測り、中央値を採用する（ばらつきが大きければ警告）。"""
    if not p.audio_files:
        print("外部音声（event.json の audio.files）が設定されていないので不要です。")
        return
    dur = min(p.video_info["duration"], sum(p.audio_lengths))
    results = []
    for k in range(points):
        t = dur * (k + 1) / (points + 1)
        ref = _read16k(p, t, win)
        ext, ext_start = _read_external(p, t - search, win + 2 * search)
        if ext is None or len(ref) < win * SR * 0.9 or ref.std() < 50:
            continue
        a = (ref - ref.mean()) / (ref.std() + 1e-9)
        b = (ext - ext.mean()) / (ext.std() + 1e-9)
        n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
        corr = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)[: len(b) - len(a) + 1]
        lag = int(np.argmax(corr))
        seg = b[lag:lag + len(a)]
        score = float(corr[lag] / (len(a) * (seg.std() + 1e-9)))  # 重なった部分どうしの相関係数
        offset = ext_start + lag / SR - t
        results.append((offset, score))
        print(f"  {p.clock(t)}  ズレ {offset * 1000:+.1f} ms  （一致度 {score:.2f}）")
    good = [o for o, s in results if s > 0.2]
    if not good:
        raise SystemExit("ズレを測れませんでした。外部音声が同じ会場の音か、audio.files の順番が正しいかを確認してください。")
    offset = float(np.median(good))
    spread = max(good) - min(good)
    if spread > 0.02:
        print(f"注意: 測定値のばらつきが {spread * 1000:.0f} ms あります（録音中にズレが変化している可能性）。")
    p.sync_json.write_text(json.dumps({"offset": round(offset, 4), "measurements": results}, indent=1))
    print(f"外部音声のズレ: {offset * 1000:+.1f} ms（録画の t 秒 = 外部音声の t{offset:+.3f} 秒）→ {p.sync_json.name}")


def main(p, force=False):
    extract(p, force)
    rms(p, force)
    if p.audio_files and p.cfg["audio"]["offset"] == "auto" and (force or not p.sync_json.exists()):
        sync(p)
