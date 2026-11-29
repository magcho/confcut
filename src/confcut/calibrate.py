"""設定した切り抜き位置が配信レイアウトに合っているかを確かめる。
指定した時刻のフレームに layout.crop（青）と caption.crop（赤）を描いた画像を書き出し、
テロップの OCR 結果とタイムテーブル照合の結果、基準フレームとの差を表示する。"""
import numpy as np
from PIL import ImageDraw, ImageFont

from . import layout, segment
from .project import run


def frame(p, t):
    import io

    from PIL import Image
    png = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(p.video),
               "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
    return Image.open(io.BytesIO(png)).convert("RGB")


def main(p, times):
    out = p.root / "calibrate"
    out.mkdir(exist_ok=True)
    info = p.video_info
    print(f'録画: {info["width"]}x{info["height"]} {info["fps"]:.3f}fps {info["duration"] / 3600:.2f}時間')
    lc, cc = p.cfg["layout"]["crop"], p.cfg["caption"]["crop"]
    ref = None
    if lc and p.cfg["layout"]["enabled"]:
        rt = layout.ref_time(p)
        ref = layout.grab(p, rt, lc)
        print(f"レイアウト基準フレーム: {p.clock(rt)}")
    if not times:
        times = [p.clock(layout.ref_time(p))]
    for spec in times:
        t = p.to_rec(spec)
        img = frame(p, t)
        d = ImageDraw.Draw(img)
        font = ImageFont.load_default(size=max(14, img.height // 50))
        # 座標を読み取りやすいよう 100px ごとの目盛りを描く
        for gx in range(0, img.width, 100):
            d.line([gx, 0, gx, img.height], fill=(255, 255, 0) if gx % 500 == 0 else (128, 128, 128), width=1)
            d.text((gx + 3, 2), str(gx), fill=(255, 255, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
        for gy in range(0, img.height, 100):
            d.line([0, gy, img.width, gy], fill=(255, 255, 0) if gy % 500 == 0 else (128, 128, 128), width=1)
            d.text((3, gy + 2), str(gy), fill=(255, 255, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
        for crop, color in ((lc, (47, 111, 222)), (cc, (225, 29, 72))):
            if crop:
                w, h, x, y = crop
                d.rectangle([x, y, x + w - 1, y + h - 1], outline=color, width=6)
        f = out / f"{p.clock(t).replace(':', '')}.jpg"
        img.save(f, quality=85)
        print(f"\n{p.clock(t)}（録画 {t:.0f} 秒）→ {f.relative_to(p.root)}")
        if ref is not None:
            diff = float(np.abs(layout.grab(p, t, lc) - ref).mean())
            print(f"  レイアウト差: {diff:.1f}（登壇中なら小さく、休憩画面なら大きくなるはず）")
        if cc:
            band = segment.grab_band(p, t)
            text = segment.ocr(p, band) if band else ""
            lab, sc = segment.match(p, text)
            print(f"  テロップ OCR: {text[:80]!r}")
            print(f"  照合結果: {lab or '該当なし'}（スコア {sc}、しきい値 {p.cfg['caption']['match_min']}）")
