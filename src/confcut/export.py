"""segments_final.json（なければ segments.json）に従ってセッションごとの動画を書き出す。

映像: CPU(x264) とハードウェア(VideoToolbox) のワーカーで分担する。両者はほとんど干渉しない。
  Apple M2 での30秒サンプル実測（元録画との SSIM / 速度 / ビットレート）:
    x264 superfast CRF16 : 0.9989 / 16倍速 / 3.2Mbps
    VideoToolbox 8Mbps   : 0.9987 /  6倍速 / 7.2Mbps
  VideoToolbox はエンコーダが1基なので vt を2つ並べても速くならない。
音声: 外部音声（なければ録画の音声）を 80Hz ハイパス → 区間全体のラウドネスを測って一律ゲイン → リミッター。
  loudnorm は内部で 192kHz 処理になり遅く、ダイナミックモードでは音量が揺れるので使わない。
  export.denoise に書いたセッションだけ、切り出した音声に DeepFilterNet3（外部コマンド deep-filter）をかけてから
  上の処理に回す。フィルタやリミッターで変える前の音にかけるほうが自然に聞こえるため。標準ではかけない。
  DeepFilterNet3 は声が小さいとノイズと取り違えて消すので、その間だけ音を持ち上げ、同じだけ戻す（DENOISE_LUFS）。
"""
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

DENOISE_KEYS = {"atten_lim_db"}
# DeepFilterNet3 にかける間だけ、声をこの大きさまで持ち上げる（大きい録音は下げない）。
# deep-filter は平均が約 -70 dBFS より静かな 10ms を処理せずに無音にし、モデルも声が -46 dBFS あたりを切ると
# 声ごと消すので、小さく録れた録音をそのままかけると、弱い音や語尾から途切れる
DENOISE_LUFS = -27
DENOISE_MAX_GAIN = 30
DEEP_FILTER_HELP = """DeepFilterNet のコマンド deep-filter が見つかりません（export.deep_filter: {cmd!r}）。
  https://github.com/Rikorose/DeepFilterNet/releases から Mac 用のバイナリ
  （例: deep-filter-0.5.6-aarch64-apple-darwin）を落として実行できるようにし、
  PATH の通った場所に deep-filter という名前で置くか、event.json の export.deep_filter にそのパスを書いてください。
  詳しくは docs/configuration.md の「deep-filter の入れ方」を見てください。"""


def denoise_settings(c):
    """export.denoise を {id: {"atten_lim_db": ...}} に直す。true は既定のまま"""
    if not isinstance(c["denoise"], dict):
        raise SystemExit(f'export.denoise はセッション id ごとの指定（例: {{"s03": true}}）で書いてください: {c["denoise"]!r}')
    out = {}
    for sid, v in c["denoise"].items():
        if v is False or v is None:
            continue
        if v is True:
            v = {}
        if not isinstance(v, dict):
            raise SystemExit(f"export.denoise の {sid!r} は true か {{\"atten_lim_db\": 数値}} で書いてください: {v!r}")
        bad = set(v) - DENOISE_KEYS
        if bad:
            raise SystemExit(f"export.denoise の {sid!r} に知らない項目があります: {sorted(bad)}（使えるのは {sorted(DENOISE_KEYS)}）")
        lim = v.get("atten_lim_db", c["denoise_atten_lim_db"])
        if isinstance(lim, bool) or not isinstance(lim, (int, float)) or not math.isfinite(lim) or lim < 0:
            raise SystemExit(f"export.denoise の {sid!r} の atten_lim_db は 0 以上の数値で書いてください: {lim!r}")
        if lim < 0.01:
            # deep-filter は 0.01 dB 未満だと素通しにする。そのとき -D で先頭だけ詰まって音が早まるので、かけないのと同じに扱う
            continue
        out[sid] = {"atten_lim_db": lim}
    return out


def denoise_gain(log):
    """ebur128 のログから、DeepFilterNet3 にかける間だけ持ち上げる量（dB）を決める。
    声の大きさは、0.4秒ごとの音量（M）の上から 1/4 の値とみなす。区間全体の値（I）は、途中に拍手や動画などの
    大きい音があるとそちらに引っぱられ、中央値は間が多いと声より小さくなるため。完全な無音は数えない。"""
    m = sorted(v for v in map(float, re.findall(r"\bM:\s*(-?[\d.]+)", log)) if v > -100)
    if not m:
        return 0.0
    return min(max(DENOISE_LUFS - m[len(m) * 3 // 4], 0.0), DENOISE_MAX_GAIN)


def find_deep_filter(p, cmd):
    """deep-filter の実行ファイルの場所。/ を含むならプロジェクトフォルダからのパス、含まないなら PATH から探す"""
    if not isinstance(cmd, str) or not cmd:
        raise SystemExit(f"export.deep_filter は deep-filter のコマンド名かパスを文字列で書いてください: {cmd!r}")
    exe = shutil.which(str(p.path(cmd))) if "/" in cmd or cmd.startswith("~") else shutil.which(cmd)
    if not exe:
        raise SystemExit(DEEP_FILTER_HELP.format(cmd=cmd))
    return str(Path(exe).resolve())


def main(p, only=(), force=False, fix_audio=False, workers=None, audio_source=None):
    c = p.cfg["export"]
    segs, src = p.load_segments()
    p.out_dir.mkdir(exist_ok=True)
    source = audio_source or ("external" if p.audio_files else "video")
    if source == "external" and not p.audio_files:
        raise SystemExit("外部音声（audio.files）が設定されていません。")
    if source == "external":
        _ = p.audio_offset  # 未計測ならここで止める
    vcodec = {
        "x264": ["-c:v", "libx264", "-preset", "superfast", "-crf", str(c["x264_crf"]), "-pix_fmt", "yuv420p"],
        "vt": ["-c:v", "h264_videotoolbox", "-b:v", str(c["vt_bitrate"]), "-profile:v", "high"],
    }
    vfilters = c["video_filters"]
    # 仮置きのまま（見つからず、確認画面でも決めていない）の区間は、位置が当てにならないので書き出さない
    pending = [s["id"] for s in segs if s.get("provisional")]
    segs = [s for s in segs if not s.get("provisional")]
    absent = [t["id"] for t in p.talks if t["id"] not in {s["id"] for s in segs} | set(pending)]
    if src == p.segments_json:
        pending += absent
    elif p.segments_json.exists():
        # 自動で見つかっていて segments_final.json にないものは、確認画面で「書き出す」の印を外したもの。
        # どちらにもないものは、見つからないまま抜けている（仮置きを出さなかった版で保存したときなど）
        detected = {s["id"] for s in json.loads(p.segments_json.read_text())}
        pending += [i for i in absent if i not in detected]
    order = [t["id"] for t in p.talks]
    pending.sort(key=lambda i: order.index(i) if i in order else len(order))
    undecided = [i for i in pending if i in only]
    if undecided:
        raise SystemExit(f"切り位置をまだ決めていないセッションです: {undecided}\n"
                         "`confcut review` の確認画面で切り位置を決め、「書き出す」に印を付けてください。")
    unknown = set(only) - {s["id"] for s in segs}
    if unknown:
        raise SystemExit(f"{src.name} にない id です: {sorted(unknown)}")
    denoise = denoise_settings(c)
    typo = set(denoise) - {s["id"] for s in segs} - set(pending)
    if typo:
        print(f"注意: export.denoise に {src.name} にない id があります（かけません）: {sorted(typo)}", flush=True)
    # ノイズ除去するセッションがあるなら、書き出しを始める前に deep-filter があるか確かめる
    deep_filter = None
    if any(s["id"] in denoise for s in segs if not only or s["id"] in only):
        deep_filter = find_deep_filter(p, c["deep_filter"])
    # deep-filter は区間の音声をまるごとメモリに読み、中間の WAV も大きいので、
    # ノイズ除去するセッションを同時に進めるのは2つまでにする（--fix-audio はワーカーが4つ）。
    # 中間の WAV は書き出しが終わるまで残るので、切り出しから書き出しの終わりまでを数える
    deep_filter_slots = threading.Semaphore(2)

    def audio_input(start, dur):
        if source == "external":
            return p.external_input(start, dur)
        return ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(p.video)]

    def denoised_input(start, dur, sid, tmpdir):
        """区間の音声を切り出して DeepFilterNet3 をかけ、(その WAV を読む ffmpeg 入力引数, 持ち上げた量 dB) を返す。
        ハイパスや音量そろえより前の音にかける。DeepFilterNet3 は 48kHz で処理するので 48kHz で切り出す。
        声が小さい録音は、かける前に持ち上げる（denoise_gain）。戻すのは audio_filter で行う。
        deep-filter の出力は 16bit の WAV なので、切り出しも 16bit にして一時ファイルを小さくする。
        aresample=first_pts=0: 録画の音声が映像より遅れて始まる（start_time > 0）とき、区間が録画の先頭にかかると
        WAV にはその遅れが残らず音が早まるので、先頭を無音で埋めて区間の開始にそろえる。"""
        raw = Path(tmpdir) / f"{sid}.wav"
        out_dir = Path(tmpdir) / "denoised"
        source_args = [*audio_input(start, dur), "-map", "0:a:0", "-af"]
        pre = "aresample=first_pts=0"
        log = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *source_args, f"{pre},ebur128=framelog=info", "-f", "null", "-"],
                             capture_output=True, text=True, check=True, cwd=p.root).stderr
        gain = denoise_gain(log)
        if gain:
            # 途中の大きい音が割れないように、-1dBFS を超える所だけリミッターで抑える。latency: リミッターの先読みの遅れを詰める
            pre += f",volume={gain:.2f}dB,alimiter=limit=0.8913:attack=2:release=50:level=false:latency=true"
        print(f'.. {sid} ノイズ除去（DeepFilterNet3, atten_lim_db={denoise[sid]["atten_lim_db"]}、'
              f'かける間だけ {gain:+.1f} dB）', flush=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *source_args, pre,
                        "-ar", "48000", "-c:a", "pcm_s16le", str(raw)], check=True, cwd=p.root)
        # -D: 処理の遅れ（約30ms）を詰めて映像と合わせる。-a: 減衰の上限（dB）。100 は上限なし
        subprocess.run([deep_filter, "-D", "-a", str(denoise[sid]["atten_lim_db"]), "-o", str(out_dir), str(raw)],
                       check=True, cwd=p.root)
        return ["-i", str(out_dir / raw.name)], gain

    def audio_filter(ain, dur, sid, raised):
        pre = f'highpass=f={c["highpass"]}' if c["highpass"] else "anull"
        if sid in denoise:
            # deep-filter の出力は末尾が少し短くなるので、無音を足して区間の長さにそろえ、持ち上げた分を戻す
            undo = f"volume={-raised:.2f}dB," if raised else ""
            pre = f"apad=whole_dur={dur:.3f},{undo}{pre}"
        # セッションごとの追加フィルタは音量を測る前に入れる
        if sid in c["audio_filters"]:
            pre += "," + c["audio_filters"][sid]
        if not c["normalize"]:
            return pre, None
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *ain, "-vn",
                            "-af", f"{pre},ebur128", "-f", "null", "-"],
                           capture_output=True, text=True, check=True, cwd=p.root).stderr
        measured = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r)[-1])
        gain = c["lufs"] - measured
        limit = 10 ** ((c["true_peak"] - 0.5) / 20)  # サンプル間ピークの余裕として 0.5dB 低めに
        return f"{pre},volume={gain:.2f}dB,alimiter=limit={limit:.4f}:attack=2:release=50:level=false", measured

    def export(s, enc):
        start = max(0.0, s["start"] - c["pad"])
        dur = s["end"] + c["pad"] - start
        out = p.out_dir / f"{p.out_name(s)}.mp4"
        if fix_audio and not out.exists():
            print(f'-- {s["id"]} 未書き出しなので省略', flush=True)
            return
        if not fix_audio and out.exists() and not force:
            print(f'-- {s["id"]} 書き出し済みなので省略（作り直すなら --force）', flush=True)
            return
        if s["id"] in denoise:
            # 中間の WAV は一時フォルダに置き、書き出しが終われば（失敗しても）消す
            with deep_filter_slots, tempfile.TemporaryDirectory(prefix="confcut-denoise-") as tmpdir:
                encode(s, enc, start, dur, out, *denoised_input(start, dur, s["id"], tmpdir))
        else:
            encode(s, enc, start, dur, out, audio_input(start, dur))

    def encode(s, enc, start, dur, out, ain, raised=0.0):
        tmp = out.with_name(out.stem + ".part.mp4")
        base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if fix_audio:
            # 書き出し済みの映像はそのままコピーし、音声だけ作り直す
            cmd = [*base, "-i", str(out), *ain, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
        else:
            cmd = [*base, "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(p.video)]
            if source == "external" or s["id"] in denoise:
                cmd += [*ain, "-map", "0:v:0", "-map", "1:a:0"]
            else:
                cmd += ["-map", "0:v:0", "-map", "0:a:0"]
            if s["id"] in vfilters:
                cmd += ["-vf", vfilters[s["id"]]]
            cmd += vcodec[enc]
        af, measured = audio_filter(ain, dur, s["id"], raised)
        cmd += ["-af", af, "-c:a", "aac", "-b:a", str(c["audio_bitrate"]), "-movflags", "+faststart", str(tmp)]
        loud = f"  音量 {measured:.1f} → {c['lufs']} LUFS" if measured is not None else ""
        print(f'== [{enc}] {s["id"]} {p.clock(s["start"])} {dur / 60:.1f}分{loud}', flush=True)
        subprocess.run(cmd, check=True, cwd=p.root)
        tmp.replace(out)
        print(f'OK [{enc}] {s["id"]} → {out.relative_to(p.root)}', flush=True)

    if fix_audio:
        workers = ["copy"] * 4
    else:
        workers = list(workers or c["workers"])
        bad = set(workers) - set(vcodec)
        if bad:
            raise SystemExit(f"不明なワーカー: {sorted(bad)}（x264 / vt）")
    print(f"区間: {src.name}、音声: {'外部音声' if source == 'external' else '録画'}、ワーカー: {workers}")
    if pending and not only:
        print(f"注意: 切り位置をまだ決めていないので書き出さないセッション: {pending}\n"
              "      書き出すには、`confcut review` の確認画面で切り位置を決め、「書き出す」に印を付けてください。")
    elif absent and not only and not p.segments_json.exists():  # confcut clean のあとなど。見つからなかったのか、印を外したのか分からない
        print(f"{src.name} にないので書き出さないセッション: {absent}")

    if not segs:
        print("書き出すセッションがありません。")
        return

    # 長い順に並べ、速い x264 は先頭（長いもの）から、ほかは末尾（短いもの）から取る
    queue = sorted((s for s in segs if not only or s["id"] in only), key=lambda s: s["end"] - s["start"], reverse=True)
    lock = threading.Lock()
    errors = []

    def worker(enc):
        while True:
            with lock:
                if not queue or errors:
                    return
                s = queue.pop(0) if enc == "x264" else queue.pop()
            try:
                export(s, enc)
            except (Exception, SystemExit) as e:  # 失敗したセッションを記録して止める（スレッドだけ落ちて「完了」と出ないように）
                errors.append((s["id"], e))
                print(f'NG [{enc}] {s["id"]}: {e}', flush=True)

    threads = [threading.Thread(target=worker, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        raise SystemExit(f"失敗: {[i for i, _ in errors]}")
    print("書き出し完了")
