"""宣伝動画用のデモ録画を作る（架空のイベント・登壇者のみ）。
出力: <out>/raw/20261205095830.mp4（配信録画）、rec.wav / rec-1.wav（外部レコーダー、遅れて開始・2分割）"""
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

out = Path(sys.argv[1])
raw, work = out / "raw", out / "work"
raw.mkdir(parents=True, exist_ok=True)
work.mkdir(parents=True, exist_ok=True)
W, H, SR = 1920, 1080, 24000
F = {w: f"/System/Library/Fonts/ヒラギノ角ゴシック W{w}.ttc" for w in (3, 6, 8)}
font = lambda size, w=6: ImageFont.truetype(F[w], size)
EVENT = "Demo Conf 2026"

# (id, タイトル, 登壇者, 声, スライド色, 長さ秒, スライド[(見出し, [箇条書き])], 話す文)
TALKS = [
    ("opening", "オープニング", "", "Kyoko", (52, 84, 160), 240,
     [("ようこそ Demo Conf 2026 へ", ["本日のタイムテーブル", "会場とオンラインの両方で配信中", "ハッシュタグは #democonf"]),
      ("おねがい", ["写真撮影は登壇者の許可を得てから", "質問はセッション後に", "休憩中は水分補給を"])],
     ["皆さん、おはようございます。", "デモカンファレンス二千二十六へようこそ。", "本日は一日、ワントラックでお届けします。",
      "セッションの合間には休憩があります。", "会場とオンラインの両方で配信しています。", "質問はセッションのあとにお願いします。",
      "それでは、最後まで楽しんでいってください。"]),
    ("s01", "型で設計を語る", "山田 太郎", "Eddy", (36, 120, 96), 420,
     [("型で設計を語る", ["山田 太郎"]), ("型はドキュメントになる", ["読む人に意図が伝わる", "壊れたら教えてくれる"]),
      ("小さく始める", ["境界から型を付ける", "any を減らす"]), ("まとめ", ["型は会話の道具", "チームの共通言語に"])],
     ["型は設計を語るための言葉です。", "まずは関数の境界から型を付けてみましょう。", "型があると、読む人に意図が伝わります。",
      "壊れたときに、コンパイラが教えてくれます。", "いきなり全部を完璧にする必要はありません。", "小さく始めて、少しずつ広げていきます。"]),
    ("s02", "ビルドを速くする10の方法", "鈴木 花子", "Flo", (176, 72, 64), 420,
     [("ビルドを速くする10の方法", ["鈴木 花子"]), ("まず測る", ["どこに時間がかかっているか", "推測より計測"]),
      ("キャッシュ", ["変わらないものは作り直さない", "依存関係を整理する"]), ("並列化", ["待ち時間を重ねる", "CPU を遊ばせない"])],
     ["今日はビルドを速くする方法を紹介します。", "最初にやるべきことは、時間を測ることです。", "推測ではなく、計測から始めましょう。",
      "変わらないものは、作り直さないのが基本です。", "キャッシュをうまく使うと、劇的に速くなります。", "最後に、並列化で待ち時間を減らします。"]),
    ("s03", "テストが書きたくなるコードの形", "佐藤 次郎", "Reed", (120, 80, 160), 420,
     [("テストが書きたくなるコードの形", ["佐藤 次郎"]), ("書きにくいテスト", ["依存が多すぎる", "副作用が散らばっている"]),
      ("形を整える", ["純粋な部分を切り出す", "入出力を端に寄せる"]), ("まとめ", ["テストしやすさは設計の指標"])],
     ["テストが書きにくいと感じたことはありませんか。", "それはコードの形に原因があるかもしれません。", "依存が多すぎると、準備が大変になります。",
      "純粋な部分を切り出すと、テストは簡単になります。", "入出力はなるべく端に寄せましょう。", "テストのしやすさは、良い設計の指標です。"]),
    ("s04", "小さく始めるモノレポ運用", "田中 美咲", "Sandy", (40, 110, 150), 420,
     [("小さく始めるモノレポ運用", ["田中 美咲"]), ("なぜモノレポ", ["変更をまとめて見られる", "共通部品を育てやすい"]),
      ("つまずきどころ", ["ビルド時間", "権限とオーナー"]), ("はじめの一歩", ["二つのリポジトリから", "ルールは後から足す"])],
     ["今日はモノレポの始め方についてお話しします。", "変更をまとめて見られるのが大きな利点です。", "一方で、ビルド時間には注意が必要です。",
      "最初は二つのリポジトリをまとめるところから始めました。", "ルールは、困ってから足せば十分です。", "小さく始めて、育てていきましょう。"]),
    ("lt01", "エラーメッセージを読む技術", "高橋 健", "Rocko", (150, 110, 40), 180,
     [("エラーメッセージを読む技術", ["高橋 健"]), ("最初の一行より最後の一行", ["原因は下に書いてある"])],
     ["ライトニングトークです。", "エラーメッセージ、ちゃんと読んでいますか。", "原因は、意外と最後の一行に書いてあります。",
      "落ち着いて、上から順番に読んでみましょう。"]),
    ("lt02", "毎朝5分のリファクタリング", "伊藤 さくら", "Shelley", (60, 140, 110), 180,
     [("毎朝5分のリファクタリング", ["伊藤 さくら"]), ("続けるコツ", ["小さく", "毎日", "楽しく"])],
     ["毎朝五分だけ、リファクタリングをしています。", "小さな変更でも、毎日続けると大きな差になります。", "続けるコツは、楽しむことです。"]),
    ("closing", "クロージング", "", "Kyoko", (52, 84, 160), 180,
     [("ありがとうございました", ["アンケートにご協力ください", "また来年お会いしましょう"])],
     ["本日はご参加ありがとうございました。", "アンケートへのご協力をお願いします。", "また来年お会いしましょう。"]),
]
BREAKS = [90, 60, 60, 120, 60, 60, 0, 60, 60]  # 各セッションの前の休憩（lt02 の前は 0 = LT が続けて切り替わる）
CALL = {"s01": "続いては、山田太郎さんのセッションです。", "s02": "続いては、鈴木花子さんの登壇です。",
        "s03": "午後の最初は、佐藤次郎さんです。", "s04": "続いては、田中美咲さんです。", "lt01": "ここからはライトニングトークです。",
        "closing": "最後に、クロージングです。"}


def say(text, voice, path):
    if not path.exists():
        subprocess.run(["say", "-v", voice, "-o", str(path), "--file-format=WAVE", f"--data-format=LEI16@{SR}", text], check=True)
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def applause(sec, rng):
    n = int(sec * SR)
    x = rng.standard_normal(n).astype(np.float32)
    claps = (rng.random(n) < 0.004).astype(np.float32)  # 手拍子の粒
    x = np.convolve(x * claps, np.exp(-np.arange(400) / 60), "same") + 0.15 * x
    env = np.minimum(1, np.arange(n) / (0.4 * SR)) * np.minimum(1, (n - np.arange(n)) / (1.2 * SR))
    return 0.25 * x / (np.abs(x).max() + 1e-9) * env


# --- 画面 ---
def avatar(d, box, color):
    x0, y0, x1, y1 = box
    d.rectangle(box, fill=(70, 74, 86))
    cx, w = (x0 + x1) // 2, x1 - x0
    d.ellipse((cx - w * .16, y0 + (y1 - y0) * .18, cx + w * .16, y0 + (y1 - y0) * .55), fill=(235, 205, 180))
    d.rounded_rectangle((cx - w * .32, y0 + (y1 - y0) * .6, cx + w * .32, y1), radius=60, fill=color)


def sidebar(d):
    d.rectangle((1500, 30, 1890, 860), fill=(246, 246, 248))
    d.text((1695, 395), "SPONSORS", font=font(30), fill=(90, 90, 100), anchor="mm")
    for i, (name, col) in enumerate([("Sponsor A", (230, 90, 70)), ("Sponsor B", (60, 140, 220)),
                                     ("Sponsor C", (90, 170, 100)), ("Sponsor D", (200, 150, 50))]):
        y = 435 + i * 105
        d.rounded_rectangle((1540, y, 1850, y + 80), radius=14, fill=col)
        d.text((1695, y + 40), name, font=font(34), fill="white", anchor="mm")


def talk_frame(tk, slide, idx):
    tid, title, speaker, _, color, *_ = tk
    im = Image.new("RGB", (W, H), (18, 20, 28))
    d = ImageDraw.Draw(im)
    d.rectangle((30, 30, 1470, 840), fill=(250, 250, 252))  # スライド
    d.rectangle((30, 30, 1470, 150), fill=color)
    head, bullets = slide
    d.text((80, 90), head, font=font(56), fill="white", anchor="lm")
    for i, b in enumerate(bullets):
        d.text((110, 260 + i * 110), ("・" if idx else "") + b, font=font(52 if idx else 60, 6 if idx else 3), fill=(40, 40, 50))
    d.text((1440, 815), f"{EVENT}  {idx + 1}", font=font(22, 3), fill=(150, 150, 160), anchor="rm")
    sidebar(d)
    avatar(d, (1515, 45, 1875, 360), color)  # カメラ枠（イラスト）
    d.rectangle((0, 880, W, 1050), fill=(12, 12, 16))  # テロップ帯
    d.rectangle((0, 880, 14, 1050), fill=color)
    d.text((60, 935), title, font=font(60), fill="white", anchor="lm")
    if speaker:
        d.text((60, 1005), speaker, font=font(40, 3), fill=(210, 210, 220), anchor="lm")
    return im


def break_frame(next_title):
    im = Image.new("RGB", (W, H), (245, 196, 66))
    d = ImageDraw.Draw(im)
    d.text((W // 2, 400), EVENT, font=font(130, 8), fill=(35, 35, 45), anchor="mm")
    d.text((W // 2, 560), "休憩中・まもなく再開します", font=font(64), fill=(35, 35, 45), anchor="mm")
    if next_title:
        d.text((W // 2, 700), f"次のセッション：{next_title}", font=font(48, 3), fill=(60, 60, 70), anchor="mm")
    return im


rng = np.random.default_rng(7)
total = sum(BREAKS) + sum(t[5] for t in TALKS) + 60
audio = np.zeros(int(total * SR), np.float32)
lst, t, img_i, sched = [], 0, 0, []


def add_img(im, dur):
    global img_i
    p = work / f"img{img_i:03d}.png"
    im.save(p)
    lst.append((p.name, dur))
    img_i += 1


for tk, brk in zip(TALKS, BREAKS):
    tid, title, speaker, voice, color, dur, slides, lines = tk
    if brk:
        add_img(break_frame(title if tid != "opening" else ""), brk)
        if tid in CALL:  # 司会の呼び込みは休憩画面の終わりに
            v = say(CALL[tid], "Kyoko", work / f"call_{tid}.wav")
            a = int((t + brk - len(v) / SR - 1.0) * SR)
            audio[a:a + len(v)] += v * 0.9
        t += brk
    sched.append((tid, t, t + dur))
    # スライドを均等に送る
    for i, sl in enumerate(slides):
        add_img(talk_frame(tk, sl, i), dur / len(slides))
    # 話す（文の間に間を空けて繰り返す）。最後の数秒は拍手
    pos, k, end = t + 2.0, 0, t + dur - (4 if tid not in ("opening", "lt01") else 1)
    while True:
        v = say(lines[k % len(lines)], voice, work / f"{tid}_{k % len(lines)}.wav")
        if pos + len(v) / SR > end:
            break
        a = int(pos * SR)
        audio[a:a + len(v)] += v
        pos += len(v) / SR + rng.uniform(0.5, 1.6)
        k += 1
    if tid not in ("opening", "lt01"):
        ap = applause(5, rng)
        a = int((t + dur - 3.5) * SR)
        audio[a:a + len(ap)] += ap
    t += dur
add_img(break_frame(""), total - t)
(work / "list.txt").write_text("".join(f"file '{n}'\nduration {d}\n" for n, d in lst) + f"file '{lst[-1][0]}'\n")

# 外部レコーダー（きれいな音）: 録画より 1.5 秒遅れて録り始め、途中で 2 ファイルに分かれた
clean = np.clip(audio, -1, 1)
lag = int(1.5 * SR)
rec = clean[lag:]
cut = int(1500 * SR)
for name, part in [("rec.wav", rec[:cut]), ("rec-1.wav", rec[cut:])]:
    with wave.open(str(raw / name), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((part * 32767).astype(np.int16).tobytes())
# 配信録画の音（会場マイクを拾った想定でこもらせ、ノイズを足す）
room = np.convolve(clean, np.ones(6) / 6, "same") * 0.7 + rng.standard_normal(len(clean)).astype(np.float32) * 0.006
with wave.open(str(work / "room.wav"), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((np.clip(room, -1, 1) * 32767).astype(np.int16).tobytes())

video = raw / "20261205095830.mp4"
subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-i", str(work / "list.txt"),
                "-i", str(work / "room.wav"), "-vf", "fps=30000/1001,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-tune", "stillimage", "-g", "60", "-c:a", "aac", "-ar", "48000", "-b:a", "128k", "-t", str(total), str(video)], check=True)
for tid, a, b in sched:
    print(f"{tid:8} {a:7.1f} - {b:7.1f}")
print(video, f"{total / 60:.1f}分")
