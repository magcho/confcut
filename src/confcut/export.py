"""segments_final.json（なければ segments.json）に従ってセッションごとの動画を書き出す。

映像: CPU(x264) とハードウェア(VideoToolbox) のワーカーで分担する。両者はほとんど干渉しない。
  Apple M2 での30秒サンプル実測（元録画との SSIM / 速度 / ビットレート）:
    x264 superfast CRF16 : 0.9989 / 16倍速 / 3.2Mbps
    VideoToolbox 8Mbps   : 0.9987 /  6倍速 / 7.2Mbps
  VideoToolbox はエンコーダが1基なので vt を2つ並べても速くならない。
音声: 外部音声（なければ録画の音声）を 80Hz ハイパス → 区間全体のラウドネスを測って一律ゲイン → リミッター。
  loudnorm は内部で 192kHz 処理になり遅く、ダイナミックモードでは音量が揺れるので使わない。
"""
import re
import subprocess
import threading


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
    unknown = set(only) - {s["id"] for s in segs}
    if unknown:
        raise SystemExit(f"{src.name} にない id です: {sorted(unknown)}")

    def audio_input(start, dur):
        if source == "external":
            return p.external_input(start, dur)
        return ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(p.video)]

    def audio_filter(start, dur, sid):
        pre = f'highpass=f={c["highpass"]}' if c["highpass"] else "anull"
        # セッションごとの追加フィルタ（ノイズ除去など）は音量を測る前に入れる
        if sid in c["audio_filters"]:
            pre += "," + c["audio_filters"][sid]
        if not c["normalize"]:
            return pre, None
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *audio_input(start, dur), "-vn",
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
        tmp = out.with_name(out.stem + ".part.mp4")
        base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if fix_audio:
            # 書き出し済みの映像はそのままコピーし、音声だけ作り直す
            cmd = [*base, "-i", str(out), *audio_input(start, dur), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
        else:
            cmd = [*base, "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(p.video)]
            if source == "external":
                cmd += [*audio_input(start, dur), "-map", "0:v:0", "-map", "1:a:0"]
            else:
                cmd += ["-map", "0:v:0", "-map", "0:a:0"]
            if s["id"] in vfilters:
                cmd += ["-vf", vfilters[s["id"]]]
            cmd += vcodec[enc]
        af, measured = audio_filter(start, dur, s["id"])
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
            except subprocess.CalledProcessError as e:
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
