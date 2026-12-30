"""作り直せる中間ファイル（キャッシュ）を、プロジェクトファイルと区別して一覧にし、消す（#25）。

区別の軸は「素材とプロジェクトから作り直せるかどうか」だけにする。
  素材          録画と外部音声。confcut は読むだけで、一切消さない
  プロジェクト  event.json、タイムテーブル、segments_final.json。再開に必要なので消さない
  書き出し      out/ の動画。作り直せるが、既定では残す（--include-out を付けたときだけ消す）
  キャッシュ    confcut が作った中間ファイル。消してよい
  その他        confcut が作っていないファイル（LUT など）。何かわからないので触らない

消す前に、作り直すと結果が変わりうる自動の値をプロジェクトに書き残す（固定する）。
  外部音声のズレ  audio.offset が "auto" なら、audio/sync.json の値を event.json に書く
  区間            segments_final.json がなければ、segments.json の区間をそのまま segments_final.json にする
"""
import copy
import fnmatch
import json
import os
import re
from pathlib import Path

# プロジェクトフォルダからの相対パス（/ 区切り）に対するパターン。上から順に見る
CACHE_PATTERNS = [
    ("*.part.*", "途中で止めたときの書きかけ"),
    ("audio/full16k.wav", "解析用の 16kHz 音声（confcut prepare）"),
    ("audio/rms_1s.json", "1 秒ごとの音量（confcut prepare）"),
    ("audio/sync.json", "外部音声とのズレの計測結果（confcut sync）"),
    ("audio/concat.txt", "外部音声をつなぐための一覧（confcut export）"),
    ("layout.json", "登壇レイアウトの判定（confcut layout）"),
    ("ocr_cache.json", "テロップ OCR のキャッシュ（confcut segment）"),
    ("segments.json", "自動検出した区間（confcut segment）"),
    ("transcript/chunk_*.json", "文字起こし（confcut transcribe）"),
    ("review/index.html", "確認画面（confcut review）"),
    ("review/clips/*", "確認画面のクリップ（confcut review）"),
    ("calibrate/*.jpg", "位置合わせの確認画像（confcut calibrate）"),
]
OUTPUT_PATTERN = "out/*.mp4"
# 消したあとに空になっていたら消すフォルダ（深い順）
CACHE_DIRS = ["review/clips", "review", "transcript", "calibrate", "audio"]


def human(n):
    """バイト数を読みやすく（Finder と同じ 1000 区切り）"""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000


def _size(path):
    try:
        return path.lstat().st_size
    except FileNotFoundError:
        return 0


def inventory(p):
    """プロジェクトのファイルを区分ごとに分ける。

    戻り値の各区分は [(相対パスまたは絶対パスの表示, Path, 大きさ, 説明)] のリスト。
    素材とプロジェクトファイルは、パターンに当てはまっても消す側には入れない。"""
    root = p.root
    materials = [("録画", p.video)] + [("外部音声", f) for f in p.audio_files]
    timetable = p.path(p.cfg["timetable"])
    projects = [("設定", root / "event.json"), ("タイムテーブル", timetable),
                ("確認画面で決めた区間", p.final_json)]
    protected = {f.resolve() for _, f in materials + projects}

    def show(f):
        try:
            return f.relative_to(root).as_posix()
        except ValueError:
            return str(f)

    inv = {"material": [], "project": [], "output": [], "cache": [], "other": []}
    for label, f in materials:
        inv["material"].append((show(f), f, _size(f) if f.exists() else None, label))
    for label, f in projects:
        if f.exists():
            inv["project"].append((show(f), f, _size(f), label))

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            f = Path(dirpath) / name
            if f.resolve() in protected:
                continue  # 素材とプロジェクトファイルは上で数えた
            rel = f.relative_to(root).as_posix()
            if fnmatch.fnmatch(rel, OUTPUT_PATTERN) and not fnmatch.fnmatch(rel, "*.part.*"):
                inv["output"].append((rel, f, _size(f), "書き出した動画（confcut export）"))
                continue
            note = next((n for pat, n in CACHE_PATTERNS if fnmatch.fnmatch(rel, pat)), None)
            inv["cache" if note else "other"].append((rel, f, _size(f), note or ""))
    return inv


def total(items):
    return sum(s or 0 for _, _, s, _ in items)


# ---- 自動で決めた値の固定 ----

def pins(p):
    """消す前にプロジェクトへ書き残す値。[(説明, 実行する関数)]"""
    out = []
    if p.audio_files and p.cfg["audio"]["offset"] == "auto" and p.sync_json.exists():
        offset = json.loads(p.sync_json.read_text())["offset"]
        out.append((f'event.json の audio.offset: "auto" → {offset}（{p.sync_json.relative_to(p.root).as_posix()} で測った値）',
                    lambda: set_audio_offset(p.root / "event.json", offset)))
    if not p.final_json.exists() and p.segments_json.exists():
        out.append((f"{p.segments_json.name} の区間を {p.final_json.name} として残す（確認画面で一度も保存していないため）",
                    lambda: pin_segments(p)))
    return out


def set_audio_offset(path, value):
    """event.json の audio.offset だけを書きかえる。

    手で書いた並びや改行を崩さないよう、"offset": "auto" の 1 か所だけを文字列として置きかえ、
    読み直して audio.offset 以外が変わっていないことを確かめる。確かめられないときだけ、整形し直して書く。
    戻り値は、整形し直したかどうか。"""
    text = path.read_text()
    data = json.loads(text)
    want = copy.deepcopy(data)
    want.setdefault("audio", {})["offset"] = value
    new, reformatted = None, False
    found = list(re.finditer(r'("offset"\s*:\s*)"auto"', text))
    if len(found) == 1:
        m = found[0]
        cand = text[:m.start()] + m.group(1) + json.dumps(value) + text[m.end():]
        if json.loads(cand) == want:
            new = cand
    if new is None:
        new = json.dumps(want, ensure_ascii=False, indent=2) + "\n"
        reformatted = True
    _write_atomic(path, new.encode())
    return reformatted


def pin_segments(p):
    """segments.json を、確認画面が保存するのと同じ形で segments_final.json に書く。
    autoStart / autoEnd も入れておくので、あとで確認画面を開いて自動の値が変わっても、手で直していない扱いになる。"""
    segs = json.loads(p.segments_json.read_text())
    final = [{"id": s["id"], "title": s.get("title", ""), "speaker": s.get("speaker", ""),
              "start": s["start"], "end": s["end"],
              "start_clock": s.get("start_clock") or p.clock(s["start"]), "end_clock": s.get("end_clock") or p.clock(s["end"]),
              "autoStart": s["start"], "autoEnd": s["end"]} for s in segs]
    _write_atomic(p.final_json, json.dumps(final, ensure_ascii=False, indent=1).encode())


def _write_atomic(path, raw):
    from .review import write_atomic
    write_atomic(path, raw)


# ---- コマンド ----

def main(p, yes=False, include_out=False):
    inv = inventory(p)
    targets = inv["cache"] + (inv["output"] if include_out else [])
    todo = pins(p) if targets else []

    print(f"{p.cfg['name'] or p.root.name}  ({p.root})")
    print("\n素材（confcut は消しません）")
    for shown, _, size, label in inv["material"]:
        print(f"  {human(size) if size is not None else '見つかりません':>9}  {shown}  {label}")
    print("\nプロジェクト（再開に必要なので残します）")
    for shown, _, size, label in inv["project"]:
        print(f"  {human(size):>9}  {shown}  {label}")
    if inv["other"]:
        print(f"\nその他（confcut が作っていないファイルなので触りません） {len(inv['other'])} ファイル {human(total(inv['other']))}")
        for shown, _, size, _ in inv["other"][:10]:
            print(f"  {human(size):>9}  {shown}")
        if len(inv["other"]) > 10:
            print(f"  …ほか {len(inv['other']) - 10} ファイル")
    out_note = "消します" if include_out else "残します。消すなら --include-out"
    print(f"\n書き出した動画（{out_note}） {len(inv['output'])} ファイル {human(total(inv['output']))}")
    print(f"\nキャッシュ（作り直せるので消せます） {len(inv['cache'])} ファイル {human(total(inv['cache']))}")
    for pattern, note in CACHE_PATTERNS:
        group = [x for x in inv["cache"] if x[3] == note]
        if not group:
            continue
        shown = group[0][0] if len(group) == 1 else (pattern.rsplit("/", 1)[0] + "/" if "/" in pattern else pattern)
        count = f"（{len(group)} ファイル）" if len(group) > 1 else ""
        print(f"  {human(total(group)):>9}  {shown}{count}  {note}")
    if todo:
        print("\n消す前に固定する値（作り直すと変わることがあるので、プロジェクトに書き残します）")
        for desc, _ in todo:
            print(f"  {desc}")

    if not targets:
        print("\n消せるものはありません。")
        return
    if not yes:
        print(f"\n--yes を付けると、{len(targets)} ファイル {human(total(targets))} を消します（素材とプロジェクトには触れません）。")
        return

    for desc, fn in todo:
        if fn():
            print(f"固定: {desc}（event.json を整形し直しました）")
        else:
            print(f"固定: {desc}")
    protected = {f.resolve() for _, f, _, _ in inv["material"] + inv["project"]}
    removed = freed = 0
    for _, f, size, _ in targets:
        if f.resolve() in protected:  # 念のため。inventory で外しているので来ないはず
            continue
        try:
            f.unlink()
        except FileNotFoundError:
            continue
        removed += 1
        freed += size
    for d in CACHE_DIRS + (["out"] if include_out else []):
        try:
            (p.root / d).rmdir()
        except OSError:
            pass  # ないか、空でない（素材やその他のファイルがある）
    print(f"\n{removed} ファイル {human(freed)} を消しました。")
    print("もう一度使うとき:")
    if p.final_json.exists():
        print("  書き出す:       confcut export（区間は segments_final.json、外部音声のズレは event.json から読みます）")
    print("  確認画面で直す: confcut analyze（または prepare → layout → segment）のあと confcut review")
