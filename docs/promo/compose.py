"""宣伝動画（約70秒・1920x1080・無音でも伝わる）と README 用 GIF を組み立てる。
使い方: python compose.py <作業フォルダ> [シーン名...|gif]
素材: <作業>/footage/{analyze.mp4,review.webm,export.mp4}, <作業>/myconf/out/*.mp4, <作業>/raw/*.mp4
各シーンを <作業>/scenes/NN.mp4 に書き出してから連結し、<作業>/confcut_promo.mp4 を作る。"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(sys.argv[1]).resolve()  # 作業フォルダ
FOOT, SC = ROOT / "footage", ROOT / "scenes"
SC.mkdir(exist_ok=True)
W, H, FPS = 1920, 1080, 30
CFG = json.loads((Path(__file__).parent / "compose.json").read_text())
BG, FG, MUTED, ACC = (17, 19, 26), (245, 246, 250), (150, 156, 175), (255, 159, 67)
FONT = {w: f"/System/Library/Fonts/ヒラギノ角ゴシック W{w}.ttc" for w in (3, 6, 8)}
MONO = "/System/Library/Fonts/Menlo.ttc"
font = lambda s, w=6: ImageFont.truetype(FONT[w], s)
SESS = [("opening", "オープニング"), ("s01", "型で設計を語る"), ("s02", "ビルドを速くする10の方法"),
        ("s03", "テストが書きたくなるコードの形"), ("s04", "小さく始めるモノレポ運用"), ("lt01", "エラーメッセージを読む技術"),
        ("lt02", "毎朝5分のリファクタリング"), ("closing", "クロージング")]
COLORS = [(52, 84, 160), (36, 120, 96), (176, 72, 64), (120, 80, 160), (40, 110, 150), (150, 110, 40), (60, 140, 110), (52, 84, 160)]


def fit(d, text, f, width):
    """幅に収まるように末尾を … で詰める"""
    if d.textlength(text, font=f) <= width:
        return text
    while text and d.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text + "…"


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def run(cmd):
    subprocess.run(cmd, check=True)


class Writer:
    """PIL の画像を 1 フレームずつ ffmpeg に流す"""

    def __init__(self, path):
        self.p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                                   "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", str(path)],
                                  stdin=subprocess.PIPE)

    def add(self, im):
        self.p.stdin.write(im.convert("RGB").tobytes())

    def close(self):
        self.p.stdin.close()
        self.p.wait()


def text_center(d, y, s, f, fill=FG):
    d.text((W // 2, y), s, font=f, fill=fill, anchor="mm")


def caption_png(lines, path, sub=None):
    """画面下部のテロップ（透過 PNG）。lines は主文、sub は小さい補足"""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = font(54, 8)
    widths = [d.textlength(l, font=f) for l in lines]
    bw = max(widths + ([d.textlength(sub, font=font(32, 3))] if sub else [])) + 100
    bh = 84 * len(lines) + (56 if sub else 0) + 50
    y0 = H - bh - 60
    d.rounded_rectangle(((W - bw) / 2, y0, (W + bw) / 2, y0 + bh), radius=22, fill=(12, 13, 18, 228))
    d.rectangle(((W - bw) / 2, y0 + 18, (W - bw) / 2 + 8, y0 + bh - 18), fill=ACC + (255,))
    for i, l in enumerate(lines):
        d.text((W // 2, y0 + 25 + 42 + i * 84), l, font=f, fill=FG, anchor="mm")
    if sub:
        d.text((W // 2, y0 + bh - 45), sub, font=font(32, 3), fill=MUTED, anchor="mm")
    im.save(path)


def thumbs(src, n, size):
    """録画から等間隔に n 枚のサムネイル"""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                               capture_output=True, text=True).stdout)
    out = []
    for i in range(n):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{dur * (i + .5) / n:.2f}", "-i", str(src), "-frames:v", "1",
                            "-vf", f"scale={size[0]}:{size[1]}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
        out.append(Image.frombytes("RGB", size, r.stdout))
    return out


# ---------------- シーン ----------------
def s_hook(path, dur):
    """長い録画の帯が 8 本のセッションに分かれる"""
    raw = next((ROOT / "raw").glob("*.mp4"))
    strip = thumbs(raw, 40, (96, 54))
    sched = CFG["sched"]  # 録画内の [開始, 終了]
    total = CFG["rec_dur"]
    outs = sorted((ROOT / "myconf" / "out").glob("*.mp4"))
    order = {sid: i for i, (sid, _) in enumerate(SESS)}
    outs.sort(key=lambda p: order[p.name.split("_")[0]])
    cards = [thumbs(p, 1, (400, 225))[0] for p in outs]
    wr = Writer(path)
    x0, x1, sy = 120, W - 120, 300
    for fi in range(int(dur * FPS)):
        t = fi / FPS
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        a = ease((t - 1.1) / 1.2)  # 分割の進み
        if a < 1:
            # 録画の帯
            sw = (x1 - x0) / len(strip)
            for i, th in enumerate(strip):
                tx = x0 + i * sw
                im.paste(th.resize((int(sw) + 1, 90)), (int(tx), sy))
            d.text((x0, sy - 50), "conference_track_a.mp4", font=ImageFont.truetype(MONO, 30), fill=MUTED)
            d.text((x1, sy - 50), "51:30", font=ImageFont.truetype(MONO, 30), fill=MUTED, anchor="ra")
            # セッション区間を色で示す
            for i, (s, e) in enumerate(sched):
                ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                od = ImageDraw.Draw(ov)
                ax, bx = x0 + (x1 - x0) * s / total, x0 + (x1 - x0) * e / total
                od.rectangle((ax, sy + 96, bx, sy + 110), fill=COLORS[i] + (int(255 * ease(t / 0.9)),))
                im.paste(ov, (0, 0), ov)
        # カードが下から並ぶ
        if t > 1.1:
            for i, c in enumerate(cards):
                col, row = i % 4, i // 4
                tx, ty = 120 + col * 430, 470 + row * 290
                s, e = sched[i]
                fx = x0 + (x1 - x0) * (s + e) / 2 / total - 200
                k = ease((t - 1.1 - i * 0.06) / 1.0)
                px, py = fx + (tx - fx) * k, sy + (ty - sy) * k
                im.paste(c, (int(px), int(py)))
                d.rectangle((px, py + 225, px + 400, py + 270), fill=(28, 30, 40))
                d.rectangle((px, py + 225, px + 8, py + 270), fill=COLORS[i])
                d.text((px + 20, py + 247), fit(d, f"{SESS[i][0]}_{SESS[i][1]}.mp4", font(22, 6), 370), font=font(22, 6), fill=FG, anchor="lm")
        if t > 1.6:
            al = ease((t - 1.6) / 0.6)
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(ov)
            od.text((W // 2, 150), "51分の録画が、8本のセッション動画に。", font=font(76, 8), fill=FG + (int(255 * al),), anchor="mm")
            im.paste(ov, (0, 0), ov)
        wr.add(im)
    wr.close()


def s_problem(path, dur):
    """手作業のつらさ：シークバーを行ったり来たり"""
    wr = Writer(path)
    items = ["境界を探して、何度もシーク", "外部レコーダーの音声と合わせる", "セッションごとに音量をそろえる"]
    for fi in range(int(dur * FPS)):
        t = fi / FPS
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        text_center(d, 170, "カンファレンス録画の切り出し、手作業でやっていませんか？", font(64, 8))
        # シークバー
        bx0, bx1, by = 260, W - 260, 420
        d.rounded_rectangle((bx0, by, bx1, by + 16), radius=8, fill=(50, 54, 68))
        ph = 0.5 + 0.42 * np.sin(t * 5.3) * np.cos(t * 1.7)
        px = bx0 + (bx1 - bx0) * ph
        d.rounded_rectangle((bx0, by, px, by + 16), radius=8, fill=(110, 116, 140))
        d.ellipse((px - 18, by - 10, px + 18, by + 26), fill=FG)
        clock = f"{int(t * 1290) // 3600:01d}:{int(t * 1290) % 3600 // 60:02d}:{int(t * 1290) % 60:02d}"
        d.text((bx1, by + 50), clock, font=ImageFont.truetype(MONO, 34), fill=MUTED, anchor="ra")
        d.text((bx1 - 190, by + 50), "作業時間", font=font(32, 6), fill=MUTED, anchor="ra")
        for i, it in enumerate(items):
            al = ease((t - 0.8 - i * 1.0) / 0.5)
            if al <= 0:
                continue
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(ov)
            y = 600 + i * 110
            od.text((560 - 30 * (1 - al), y), "×", font=font(54, 8), fill=(235, 90, 80, int(255 * al)), anchor="lm")
            od.text((640 - 30 * (1 - al), y), it, font=font(54, 6), fill=FG + (int(255 * al),), anchor="lm")
            im.paste(ov, (0, 0), ov)
        al = ease((t - 4.4) / 0.5)
        if al > 0:
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(ov).text((W // 2, 990), "× セッションの数だけ", font=font(48, 8), fill=ACC + (int(255 * al),), anchor="mm")
            im.paste(ov, (0, 0), ov)
        wr.add(im)
    wr.close()


def s_footage(path, src, parts, captions, scale_from=None, highlight=None, inset=None, replay=1):
    """素材動画を区間ごとに速度を変えてつなぎ、テロップを重ねる。
    parts: [(開始, 終了, 速度)]、captions: [(出力上の開始秒, 終了秒, [行], 補足)]
    replay: 素材自体が記録の早送り再生なら、その倍率（バッジには編集の倍率と掛けた実際の倍率を出す）"""
    tmp = []
    for i, (a, b, sp) in enumerate(parts):
        p = SC / f"_part{i}.mp4"
        vf = [f"setpts=(PTS-STARTPTS)/{sp}", f"fps={FPS}"]
        if inset:  # 縮めて上寄せに置き、下をテロップ用に空ける
            iw = int(W * inset) // 2 * 2
            ih = int(H * inset) // 2 * 2
            vf += [f"scale={iw}:{ih}:flags=lanczos", f"pad={W}:{H}:({W}-{iw})/2:24:color=0x11131a"]
        else:
            vf.append(f"scale={W}:{H}:flags=lanczos")
        run(["ffmpeg", "-v", "error", "-y", "-ss", str(a), "-to", str(b), "-i", str(src), "-an", "-vf", ",".join(vf),
             "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", str(p)])
        tmp.append(p)
    lst = SC / "_parts.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in tmp))
    joined = SC / "_joined.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    inputs, chain, last = ["-i", str(joined)], [], "0:v"
    # 2倍以上に早送りした区間には「早送り」バッジを出す
    ranges, acc = [], 0.0
    for a, b, sp in parts:
        d = (b - a) / sp
        if sp >= 2:
            ranges.append((acc, acc + d, sp * replay))
        acc += d
    for j, (ra, rb, sp) in enumerate(ranges):
        png = SC / f"_badge{j}.png"
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dd = ImageDraw.Draw(im)
        dd.rounded_rectangle((W - 330, 40, W - 40, 110), radius=16, fill=(12, 13, 18, 220))
        dd.text((W - 185, 75), f"▶▶ 早送り ×{sp:.3g}", font=font(34, 6), fill=ACC + (255,), anchor="mm")
        im.save(png)
        inputs += ["-loop", "1", "-i", str(png)]
        idx = inputs.count("-i") - 1
        chain.append(f"[{last}][{idx}:v]overlay=0:0:enable='between(t,{ra:.2f},{rb:.2f})':shortest=1[b{j}]")
        last = f"b{j}"
    for i, (a, b, lines, sub) in enumerate(captions):
        png = SC / f"_cap{i}.png"
        caption_png(lines, png, sub)
        inputs += ["-loop", "1", "-i", str(png)]
        idx = inputs.count("-i") - 1
        chain.append(f"[{idx}:v]format=rgba,fade=in:st={a}:d=0.3:alpha=1,fade=out:st={b - 0.3}:d=0.3:alpha=1[c{i}];"
                     f"[{last}][c{i}]overlay=0:0:enable='between(t,{a},{b})':shortest=1[v{i}]")
        last = f"v{i}"
    if highlight:  # (開始秒, [x0,y0,x1,y1])
        hs, (hx0, hy0, hx1, hy1) = highlight
        chain.append(f"[{last}]drawbox=x={hx0}:y={hy0}:w={hx1 - hx0}:h={hy1 - hy0}:color=0xff9f43@0.95:t=8:enable='gte(t,{hs})'[vh]")
        last = "vh"
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chain), "-map", f"[{last}]",
         "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(FPS), str(path)])


def s_outputs(path, dur):
    """書き出された 8 本のサムネイルとファイル名"""
    outs = sorted((ROOT / "myconf" / "out").glob("*.mp4"))
    order = {sid: i for i, (sid, _) in enumerate(SESS)}
    outs.sort(key=lambda p: order[p.name.split("_")[0]])
    th = [thumbs(p, 1, (400, 225))[0] for p in outs]
    durs = [float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                 capture_output=True, text=True).stdout) for p in outs]
    wr = Writer(path)
    for fi in range(int(dur * FPS)):
        t = fi / FPS
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        text_center(d, 140, "out/ に 8 本の動画ができました", font(64, 8))
        for i, (c, p) in enumerate(zip(th, outs)):
            k = ease((t - i * 0.08) / 0.5)
            col, row = i % 4, i // 4
            x, y = 120 + col * 430, 260 + row * 340 + 40 * (1 - k)
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(ov)
            cc = c.convert("RGBA"); cc.putalpha(int(255 * k))
            ov.paste(cc, (int(x), int(y)))
            od.rectangle((x, y + 225, x + 400, y + 300), fill=(28, 30, 40, int(255 * k)))
            od.rectangle((x, y + 225, x + 8, y + 300), fill=COLORS[i] + (int(255 * k),))
            od.text((x + 20, y + 250), fit(od, p.name, font(22, 6), 370), font=font(22, 6), fill=FG + (int(255 * k),), anchor="lm")
            m, s = divmod(int(durs[i]), 60)
            od.text((x + 20, y + 282), f"{m}:{s:02d}", font=ImageFont.truetype(MONO, 22), fill=MUTED + (int(255 * k),), anchor="lm")
            im.paste(ov, (0, 0), ov)
        wr.add(im)
    wr.close()


def s_numbers(path, dur):
    n = CFG["numbers"]
    boxes = n["boxes"]  # [[ラベル, 表示, 分]]
    total = sum(b[2] for b in boxes)
    wr = Writer(path)
    for fi in range(int(dur * FPS)):
        t = fi / FPS
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        text_center(d, 200, "51分・8セッションの録画を", font(60, 6), MUTED)
        k = ease(t / 1.2)
        text_center(d, 360, f"約 {round(total * k)} 分で 8 本に", font(120, 8))
        for i, (label, shown, _) in enumerate(boxes):
            al = ease((t - 1.0 - i * 0.35) / 0.5)
            ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(ov)
            x = W // 2 + (i - (len(boxes) - 1) / 2) * 450
            od.rounded_rectangle((x - 200, 520, x + 200, 760), radius=24, fill=(28, 30, 40, int(255 * al)))
            od.text((x, 590), label, font=font(34, 6), fill=MUTED + (int(255 * al),), anchor="mm")
            od.text((x, 680), shown, font=font(64, 8), fill=FG + (int(255 * al),), anchor="mm")
            im.paste(ov, (0, 0), ov)
        text_center(d, 860, n["note"], font(30, 3), MUTED)
        wr.add(im)
    wr.close()


def s_cta(path, dur):
    wr = Writer(path)
    mono = ImageFont.truetype(MONO, 40)
    for fi in range(int(dur * FPS)):
        t = fi / FPS
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        k = ease(t / 0.8)
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        od.text((W // 2, 300 - 20 * (1 - k)), "confcut", font=ImageFont.truetype(MONO, 150), fill=FG + (int(255 * k),), anchor="mm")
        od.text((W // 2, 430), "カンファレンス録画を、セッションごとの動画に。", font=font(52, 6), fill=FG + (int(255 * k),), anchor="mm")
        al = ease((t - 0.8) / 0.6)
        # コマンドの幅を測り、左右に余白を取った枠を中央に置く
        cmd, cf = "$ uv tool install git+https://github.com/magcho/confcut", ImageFont.truetype(MONO, 34)
        cw = od.textlength(cmd, font=cf)
        od.rounded_rectangle(((W - cw) / 2 - 50, 540, (W + cw) / 2 + 50, 640), radius=18, fill=(28, 30, 40, int(255 * al)))
        od.text(((W - cw) / 2, 590), cmd, font=cf,
                fill=(166, 227, 161, int(255 * al)), anchor="lm")
        od.text((W // 2, 740), "github.com/magcho/confcut", font=mono, fill=ACC + (int(255 * al),), anchor="mm")
        od.text((W // 2, 820), "オープンソース ・ macOS（Apple Silicon）", font=font(36, 3), fill=MUTED + (int(255 * al),), anchor="mm")
        im.paste(ov, (0, 0), ov)
        wr.add(im)
    wr.close()


def build(only=None):
    c = CFG
    scenes = [
        ("01_hook", lambda p: s_hook(p, 5.0)),
        ("02_problem", lambda p: s_problem(p, 6.5)),
        ("03_analyze", lambda p: s_footage(p, FOOT / "analyze.mp4", c["analyze_parts"], c["analyze_captions"],
                                           highlight=c.get("analyze_highlight"), replay=c["analyze_replay"])),
        ("04_review", lambda p: s_footage(p, FOOT / "review.webm", c["review_parts"], c["review_captions"], inset=0.74)),
        ("05_export", lambda p: s_footage(p, FOOT / "export.mp4", c["export_parts"], c["export_captions"],
                                          replay=c["export_replay"])),
        ("06_outputs", lambda p: s_outputs(p, 3.5)),
        ("07_numbers", lambda p: s_numbers(p, 6.5)),
        ("08_cta", lambda p: s_cta(p, 6.0)),
    ]
    for name, fn in scenes:
        if only and name not in only:
            continue
        print("scene", name, flush=True)
        fn(SC / f"{name}.mp4")
    lst = SC / "list.txt"
    lst.write_text("".join(f"file '{n}.mp4'\n" for n, _ in scenes))
    # シーン間を短いクロスフェードでつなぐ
    files = [SC / f"{n}.mp4" for n, _ in scenes]
    durs = [float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                                 capture_output=True, text=True).stdout) for f in files]
    inputs, chain, last, off, X = [], [], "0:v", 0.0, 0.35
    for i, f in enumerate(files):
        inputs += ["-i", str(f)]
    for i in range(1, len(files)):
        off += durs[i - 1] - X
        chain.append(f"[{last}][{i}:v]xfade=transition=fade:duration={X}:offset={off:.3f}[x{i}]")
        last = f"x{i}"
    out = ROOT / "confcut_promo.mp4"
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chain), "-map", f"[{last}]",
         "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)])
    print(out, f"{sum(durs) - X * (len(files) - 1):.1f}秒")


def gif():
    """README 用の約14秒 GIF: 冒頭 → 確認画面で赤線をドラッグ → 書き出された 8 本"""
    cuts = [("01_hook.mp4", 0.0, 5.0), ("04_review.mp4", 2.8, 8.0), ("06_outputs.mp4", 0.0, 3.5)]
    parts = []
    for i, (f, a, b) in enumerate(cuts):
        p = SC / f"_gif{i}.mp4"
        run(["ffmpeg", "-v", "error", "-y", "-ss", str(a), "-to", str(b), "-i", str(SC / f), "-c:v", "libx264", "-crf", "16", str(p)])
        parts.append(p)
    (SC / "_gif.txt").write_text("".join(f"file '{p.name}'\n" for p in parts))
    out = ROOT / "demo.gif"
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(SC / "_gif.txt"), "-filter_complex",
         "fps=12,scale=960:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];"
         "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle", str(out)])
    print(out, f"{out.stat().st_size / 1e6:.1f}MB")


if sys.argv[2:] == ["gif"]:
    gif()
else:
    build(sys.argv[2:] or None)
