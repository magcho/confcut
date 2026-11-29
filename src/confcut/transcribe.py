"""16kHz 音声をチャンクごとに文字起こしし transcript/chunk_XXX.json に保存する（途中再開可）。
文字起こしは境界の確認画面と、概要欄づくりの素材に使う。区間の検出そのものには使わない。"""
import json


def main(p):
    import mlx_whisper
    from mlx_whisper.audio import SAMPLE_RATE, load_audio

    c = p.cfg["transcribe"]
    prompt = c["prompt"] or (f'{p.cfg["name"] or p.timetable.get("event", "")}の講演です。' if (p.cfg["name"] or p.timetable.get("event")) else None)
    chunk = int(c["chunk_min"] * 60)
    p.transcript_dir.mkdir(exist_ok=True)
    if not p.wav16k.exists():
        raise SystemExit("先に `confcut prepare` を実行してください。")

    audio = load_audio(str(p.wav16k))
    total = len(audio) / SAMPLE_RATE
    n = int(total // chunk) + 1
    for i in range(n):
        out = p.transcript_dir / f"chunk_{i:03d}.json"
        if out.exists():
            continue
        offset = i * chunk
        piece = audio[offset * SAMPLE_RATE:(offset + chunk) * SAMPLE_RATE]
        if len(piece) < SAMPLE_RATE:
            out.write_text("[]")
            continue
        result = mlx_whisper.transcribe(piece, path_or_hf_repo=c["model"], language=c["language"] or None,
                                        initial_prompt=prompt, condition_on_previous_text=False)
        segs = [{"start": round(s["start"] + offset, 2), "end": round(s["end"] + offset, 2), "text": s["text"].strip(),
                 "no_speech": round(s.get("no_speech_prob", 0), 3), "cr": round(s.get("compression_ratio", 0), 2)}
                for s in result["segments"]]
        out.write_text(json.dumps(segs, ensure_ascii=False, indent=0))
        print(f"文字起こし {i + 1}/{n} 完了（{len(segs)} 発話）", flush=True)
    print("文字起こし完了")


def load(p):
    out = []
    for f in sorted(p.transcript_dir.glob("chunk_*.json")):
        out += json.loads(f.read_text())
    return out
