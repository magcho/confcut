"""キーフレームごとに「登壇中にだけ出る画面の一部」を取り出し、登壇中の基準フレームとの差を記録する。
出力: layout.json = [[録画内の秒, 差], ...]  差が小さいほど登壇中のレイアウト。

配信画面は「登壇中＝スライド＋カメラ＋サイドバー」「休憩中＝全画面の告知」のように切り替わることが多い。
その違いがはっきり出る領域を event.json の layout.crop に指定する（confcut calibrate で確認できる）。"""
import json
import subprocess

import numpy as np

from .project import run

W, H = 34, 62  # 比較用に縮小するサイズ（形が違っても問題ない）


def crop_filter(crop):
    w, h, x, y = crop
    return f"crop={w}:{h}:{x}:{y},scale={W}:{H},format=gray"


def ref_time(p):
    """基準フレームの時刻。未指定ならタイムテーブル上の最初の通常セッションの開始10分後"""
    rt = p.cfg["layout"]["ref_time"]
    if rt is not None:
        return p.to_rec(rt)
    skip = {"opening", "closing", "break"}
    t = next((t for t in p.talks if t["kind"] not in skip and t["id"] not in skip), p.talks[0])
    return p.sched_offset(t) + 600


def grab(p, t, crop):
    r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(p.video),
             "-frames:v", "1", "-vf", crop_filter(crop), "-f", "rawvideo", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).astype(np.float32)


def main(p):
    c = p.cfg["layout"]
    if not p.cfg["caption"]["enabled"]:
        print("caption.enabled が false なので省略（セッションの自動検出をしないため）")
        return
    if not c["enabled"]:
        print("layout.enabled が false なので省略（録画全体をテロップ OCR で調べます）")
        return
    if not c["crop"]:
        raise SystemExit("event.json の layout.crop を設定してください（`confcut calibrate` で位置を確認できます）。")
    rt = ref_time(p)
    ref = grab(p, rt, c["crop"])
    print(f"基準フレーム: {p.clock(rt)}（録画 {rt:.0f} 秒）")

    # キーフレーム時刻は ffprobe で別に取る（ffmpeg の出力順と一致する）
    times = run(["ffprobe", "-v", "error", "-select_streams", "v", "-skip_frame", "nokey",
                 "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(p.video)],
                capture_output=True, text=True).stdout.split()
    # side data の付いたフレーム（x264 の SEI など）は "0.000000," のように区切りが付くので最初の列だけ読む
    times = [float(t.split(",")[0]) for t in times if t.split(",")[0]]
    print(f"キーフレーム {len(times)} 枚を比較しています…", flush=True)

    proc = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-skip_frame", "nokey", "-i", str(p.video),
                             "-an", "-vf", crop_filter(c["crop"]), "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                            stdout=subprocess.PIPE)
    out, i, size = [], 0, W * H
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        f = np.frombuffer(buf, np.uint8).astype(np.float32)
        t = times[i] if i < len(times) else (out[-1][0] + 2 if out else 0)
        out.append([round(t, 2), round(float(np.abs(f - ref).mean()), 2)])
        i += 1
    proc.wait()
    p.layout_json.write_text(json.dumps(out))
    print(f"レイアウト判定: {len(out)} フレーム → {p.layout_json.name}")
