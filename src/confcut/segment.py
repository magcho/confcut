"""登壇レイアウト判定（layout.json）と下部テロップの OCR から、各セッションの開始・終了位置を推定する。
出力: segments.json

1. layout.json の差を大津の方法で二値化し、60秒以上続く「登壇中」の区間を拾う
2. 区間内を sample_sec ごとに OCR し、テロップをタイムテーブルのタイトル・登壇者名と照合する
3. ラベルが変わる位置を二分探索で数秒まで詰める
4. 同じ id が何度も出たら（リハーサル等）予定時刻に最も近いものを採る
5. 前後のミュート区間を削る
"""
import difflib
import io
import json
import re
import unicodedata

import numpy as np
from PIL import Image

from .project import run


def norm(x):
    x = unicodedata.normalize("NFKC", x).lower()
    return re.sub(r"[\s\-ー─—–〜~/／・、。,.!！?？「」『』（）()]", "", x)


def grab_band(p, t):
    w, h, x, y = p.cfg["caption"]["crop"]
    png = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(p.video),
               "-frames:v", "1", "-vf", f"crop={w}:{h}:{x}:{y}", "-f", "image2pipe", "-vcodec", "png", "-"],
              capture_output=True).stdout
    return Image.open(io.BytesIO(png)) if png else None


def ocr(p, img):
    from ocrmac import ocrmac
    return " ".join(r[0] for r in ocrmac.OCR(img, language_preference=p.cfg["caption"]["languages"]).recognize())


def match(p, text):
    """テロップの文字列に最も近いセッションを返す: (id または None, スコア)"""
    n = norm(text)
    best, score = None, 0.0
    for tk in p.talks:
        cand = norm(tk["title"])
        sc = difflib.SequenceMatcher(None, cand, n[:len(cand) + 10]).ratio() if cand else 0
        if tk.get("speaker"):
            sp = norm(tk["speaker"].split("/")[0].split("(")[0].split("（")[0])
            if sp and sp in n:
                sc = max(sc, 0.6) + 0.2
        if sc > score:
            best, score = tk["id"], sc
    return (best if score >= p.cfg["caption"]["match_min"] else None), round(score, 2)


class Labeler:
    def __init__(self, p):
        self.p = p
        try:
            self.cache = {float(k): tuple(v) for k, v in json.loads(p.ocr_cache.read_text()).items()}
        except FileNotFoundError:
            self.cache = {}
        self.dirty = 0

    def __call__(self, t):
        t = round(t, 1)
        if t not in self.cache:
            img = grab_band(self.p, t)
            text = "" if img is None else ocr(self.p, img)
            lab, sc = match(self.p, text)
            self.cache[t] = (lab, sc, text)
            self.dirty += 1
            if self.dirty % 100 == 0:
                self.save()
                print(f"  OCR {len(self.cache)} 枚（{self.p.clock(t)} 付近）", flush=True)
        return self.cache[t][0]

    def save(self):
        self.p.ocr_cache.write_text(json.dumps({str(k): v for k, v in self.cache.items()}, ensure_ascii=False))


def otsu(d):
    hist, edges = np.histogram(d, bins=100)
    best_thr, best_var = edges[1], -1
    c = (edges[:-1] + edges[1:]) / 2
    for i in range(1, 100):
        w0, w1 = hist[:i].sum(), hist[i:].sum()
        if not w0 or not w1:
            continue
        m0, m1 = (hist[:i] * c[:i]).sum() / w0, (hist[i:] * c[i:]).sum() / w1
        var = w0 * w1 * (m0 - m1) ** 2
        if var > best_var:
            best_thr, best_var = edges[i], var
    return best_thr


def talk_runs(p, quiet=False):
    """登壇レイアウトが続く区間 [(開始, 終了), ...]"""
    if not p.cfg["layout"]["enabled"]:
        return [(0.0, p.video_info["duration"])]
    if not p.layout_json.exists():
        raise SystemExit("layout.json がありません。先に `confcut layout` を実行してください。")
    layout = json.loads(p.layout_json.read_text())
    ts = np.array([x[0] for x in layout])
    d = np.array([x[1] for x in layout])
    thr = otsu(d)
    mask = d < thr
    # 10秒程度のノイズを多数決で除去（キーフレーム間隔に合わせて窓の大きさを決める）
    step = float(np.median(np.diff(ts))) if len(ts) > 1 else 2.0
    k = max(1, int(round(10 / step)))
    k += 1 - k % 2
    mask = np.convolve(mask.astype(int), np.ones(k, int), "same") > k // 2
    runs, start = [], None
    for t, v in zip(ts, mask):
        if v and start is None:
            start = t
        if not v and start is not None:
            runs.append((float(start), float(t)))
            start = None
    if start is not None:
        runs.append((float(start), float(ts[-1])))
    runs = [r for r in runs if r[1] - r[0] >= p.cfg["layout"]["min_run_sec"]]
    if not quiet:
        print(f"しきい値 {thr:.1f} で登壇中の区間 {len(runs)} 個")
    return runs


def main(p):
    if not p.cfg["caption"]["enabled"]:
        p.segments_json.write_text("[]")
        print(f"caption.enabled が false なので、自動検出はしません。全 {len(p.talks)} セッションを、"
              "`confcut review` の確認画面にタイムテーブルの位置で仮置きします。")
        return
    if not p.cfg["caption"]["crop"]:
        raise SystemExit("event.json の caption.crop を設定してください（`confcut calibrate` で位置を確認できます）。")
    label = Labeler(p)
    sample = p.cfg["caption"]["sample_sec"]

    pieces = []
    for a, b in talk_runs(p):
        samples = [(t, label(t)) for t in np.arange(a + 4, b - 2, sample)]
        cur_label, cur_start, prev_t = None, a, a
        for t, lab in samples:
            if lab != cur_label:
                lo, hi = prev_t, t
                while hi - lo > 2.5:
                    mid = (lo + hi) / 2
                    if label(mid) == lab:
                        hi = mid
                    else:
                        lo = mid
                boundary = a if prev_t == a else hi
                if cur_label is not None:
                    pieces.append({"id": cur_label, "start": cur_start, "end": boundary})
                cur_label, cur_start = lab, boundary
            prev_t = t
        if cur_label is not None:
            pieces.append({"id": cur_label, "start": cur_start, "end": b})
    label.save()

    # 同じ id で隣接する断片をまとめる（間が60秒以内）
    merged = []
    for pc in pieces:
        if merged and merged[-1]["id"] == pc["id"] and pc["start"] - merged[-1]["end"] < 60:
            merged[-1]["end"] = pc["end"]
        else:
            merged.append(dict(pc))

    rms = json.loads(p.rms_json.read_text()) if p.rms_json.exists() else None

    def trim_to_sound(a, b, need=3):
        """区間の前後にある無音（ミュート）を削る"""
        if rms is None:
            return a, b
        thr = p.cfg["trim"]["silence_db"]
        a_i, b_i = int(a), min(int(b), len(rms) - 1)
        while a_i < b_i - need and not all(v > thr for v in rms[a_i:a_i + need]):
            a_i += 1
        while b_i > a_i + need and not all(v > thr for v in rms[b_i - need:b_i]):
            b_i -= 1
        return float(a_i), float(b_i)

    # 同じ id が複数回出た場合（リハーサル等）は予定時刻に最も近いものを採用
    best = {}
    for pc in merged:
        if pc["id"] is None:
            continue
        dist = abs(pc["start"] - p.sched_offset(p.talk(pc["id"])))
        if pc["id"] not in best or dist < best[pc["id"]][0]:
            best[pc["id"]] = (dist, pc)
    merged = sorted((v[1] for v in best.values()), key=lambda x: x["start"])

    segs = []
    for pc in merged:
        a, b = trim_to_sound(pc["start"], pc["end"])
        tk = p.talk(pc["id"])
        segs.append({"id": pc["id"], "title": tk["title"], "speaker": tk.get("speaker", ""),
                     "start": round(a, 1), "end": round(b, 1),
                     "start_clock": p.clock(a), "end_clock": p.clock(b),
                     "duration_min": round((b - a) / 60, 1)})
    p.segments_json.write_text(json.dumps(segs, ensure_ascii=False, indent=1))

    found = {s["id"] for s in segs}
    for s in segs:
        exp = p.expected_minutes(p.talk(s["id"]))
        warn = "  ← 予定と長さが大きく違う" if exp and not (0.5 * exp <= s["duration_min"] <= 1.25 * exp) else ""
        print(f'{s["id"]:8} {s["start_clock"]}-{s["end_clock"]} ({s["duration_min"]:5.1f}分) {s["title"][:30]}{warn}')
    missing = [t["id"] for t in p.talks if t["id"] not in found]
    print("見つからなかったセッション:", missing or "なし")
    if missing:
        print("  確認画面（confcut review）にタイムテーブルの位置で仮置きして出すので、そこで切り位置を決められます。")
    print(f"→ {p.segments_json.name}")
