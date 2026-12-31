"""作り直せる中間ファイル（キャッシュ）を、プロジェクトファイルと区別して一覧にし、消す（#25）。

区別の軸は「素材とプロジェクトから作り直せるかどうか」だけにする。
  素材          録画と外部音声。confcut は読むだけで、一切消さない
  プロジェクト  event.json、タイムテーブル、segments_final.json。再開に必要なので消さない
  書き出し      out/ の動画。作り直せるが、既定では残す（--include-out を付けたときだけ消す）
  キャッシュ    confcut が作った中間ファイル。消してよい
  その他        confcut が作っていないファイル（LUT など）。何かわからないので触らない

キャッシュは「confcut が作る場所と名前」をフォルダごとに書き並べ、それに当たるものだけにする。
当たらないファイルはすべて「その他」になり、消さない。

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

# (フォルダ（プロジェクトからの相対、"" は直下）, ファイル名のパターン, 説明)。上から順に見る。
# フォルダは完全一致で比べるので、サブフォルダの中のファイルには当たらない
CACHE_PATTERNS = [
    ("audio", "full16k.part.wav", "途中で止めたときの書きかけ（confcut prepare）"),
    ("out", "*.part.mp4", "途中で止めたときの書きかけ（confcut export）"),
    ("", "segments_final.*.part.json", "保存の途中で止まったときの書きかけ（confcut review）"),
    ("", "event.*.part.json", "書きかえの途中で止まったときの書きかけ（confcut clean）"),
    ("audio", "full16k.wav", "解析用の 16kHz 音声（confcut prepare）"),
    ("audio", "rms_1s.json", "1 秒ごとの音量（confcut prepare）"),
    ("audio", "sync.json", "外部音声とのズレの計測結果（confcut sync）"),
    ("audio", "concat.txt", "外部音声をつなぐための一覧（confcut export）"),
    ("", "layout.json", "登壇レイアウトの判定（confcut layout）"),
    ("", "ocr_cache.json", "テロップ OCR のキャッシュ（confcut segment）"),
    ("", "segments.json", "自動検出した区間（confcut segment）"),
    ("transcript", "chunk_*.json", "文字起こし（confcut transcribe）"),
    ("review", "index.html", "確認画面（confcut review）"),
    ("review/clips", "*", "確認画面のクリップ（confcut review）"),
    ("calibrate", "*.jpg", "位置合わせの確認画像（confcut calibrate）"),
]
OUTPUT_PATTERN = ("out", "*.mp4")
# confcut が作るフォルダ。消したあとに空になっていたら消す（深い順）
CACHE_DIRS = ["review/clips", "review", "transcript", "calibrate", "audio"]
# macOS の Finder などが勝手に作るファイル。confcut のフォルダの中にあるものは、フォルダと一緒に消す
OS_JUNK = (".DS_Store", "._*")
JUNK_NOTE = "Finder などが作ったファイル"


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


def _ident(path):
    """同じファイルかどうかを比べる鍵。大文字小文字を区別しないディスクやハードリンクでも同じになるよう、
    パスではなくデバイスと inode で比べる"""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _match(folder, name, pattern):
    d, pat = pattern
    return folder == d and fnmatch.fnmatchcase(name, pat)


def protected_files(p):
    """素材とプロジェクトファイル。[(区分, 説明, Path)]"""
    return ([("material", "録画", p.video)] + [("material", "外部音声", f) for f in p.audio_files]
            + [("project", "設定", p.root / "event.json"), ("project", "タイムテーブル", p.path(p.cfg["timetable"])),
               ("project", "確認画面で決めた区間", p.final_json)])


def inventory(p, include_out=False):
    """プロジェクトのファイルを区分ごとに分ける。

    戻り値の各区分は [(表示するパス, Path, 大きさ, 説明)] のリスト（素材で見つからないものは大きさが None）。
    素材とプロジェクトファイルは、名前がパターンに当たっても消す側には入れない。"""
    root = p.root

    def show(f):
        try:
            return f.relative_to(root).as_posix()
        except ValueError:
            return str(f)

    inv = {"material": [], "project": [], "output": [], "cache": [], "other": []}
    keep = set()
    for kind, label, f in protected_files(p):
        ident = _ident(f)
        if ident is None:
            if kind == "material":
                inv["material"].append((show(f), f, None, label))
            continue
        keep.add(ident)
        inv[kind].append((show(f), f, _size(f), label))

    junk_dirs = set(CACHE_DIRS) | ({"out"} if include_out else set())
    for dirpath, dirnames, filenames in os.walk(root):  # シンボリックリンクのフォルダはたどらない
        dirnames.sort()
        folder = Path(dirpath).relative_to(root).as_posix()
        folder = "" if folder == "." else folder
        for name in sorted(filenames):
            f = Path(dirpath) / name
            if _ident(f) in keep:
                continue  # 素材とプロジェクトファイルは上で数えた
            rel = f"{folder}/{name}" if folder else name
            if _match(folder, name, OUTPUT_PATTERN) and ".part." not in name:
                inv["output"].append((rel, f, _size(f), "書き出した動画（confcut export）"))
                continue
            note = next((n for d, pat, n in CACHE_PATTERNS if _match(folder, name, (d, pat))), None)
            if note is None and folder in junk_dirs and any(fnmatch.fnmatchcase(name, j) for j in OS_JUNK):
                note = JUNK_NOTE
            inv["cache" if note else "other"].append((rel, f, _size(f), note or ""))
    return inv


def total(items):
    return sum(s or 0 for _, _, s, _ in items)


# ---- 自動で決めた値の固定 ----

def pins(p):
    """消す前にプロジェクトへ書き残す値。

    戻り値は (固定するもの [(説明, 実行する関数)], 固定できない問題 [説明])。問題があるときは消さない。"""
    todo, problems = [], []
    if p.audio_files and p.cfg["audio"]["offset"] == "auto" and p.sync_json.exists():
        try:
            offset = json.loads(p.sync_json.read_text())["offset"]
            if isinstance(offset, bool) or not isinstance(offset, (int, float)):
                raise TypeError(offset)
        except (ValueError, KeyError, TypeError):
            problems.append(f"{p.sync_json.relative_to(p.root).as_posix()} からズレの値を読めません。"
                            "`confcut sync` で測り直すか、event.json の audio.offset に数値を書いてください。")
        else:
            event = p.root / "event.json"
            _, reformat = plan_audio_offset(event, offset)
            note = "（event.json を整形し直します）" if reformat else ""
            todo.append((f'event.json の audio.offset: "auto" → {offset}（audio/sync.json で測った値）{note}',
                         lambda: set_audio_offset(event, offset)))
    # 1つも見つかっていない（空の）ときは残すものがない。空のまま固定すると、あとで見つかっても「書き出さない」扱いになる
    try:
        segs = json.loads(p.segments_json.read_text()) if not p.final_json.exists() and p.segments_json.exists() else []
    except ValueError:
        segs = []
        problems.append(f"{p.segments_json.name} を読めないので、区間を残せません。`confcut segment` をやり直してください。")
    if segs:
        todo.append((f"{p.segments_json.name} の区間を {p.final_json.name} として残す（確認画面で一度も保存していないため）。"
                     f"これからは {p.final_json.name} が書き出しに使われ、`confcut segment` をやり直しても書き出しは変わりません",
                     lambda: pin_segments(p)))
    return todo, problems


def plan_audio_offset(path, value):
    """event.json の audio.offset を value にした中身と、整形し直すかどうかを返す。

    手で書いた並びや改行を崩さないよう、文字列として 1 か所だけ書きかえ、読み直して audio.offset 以外が
    変わっていないことを確かめる。"offset": "auto" を書きかえるか、audio.offset がなければ "audio": { の直後に足す。
    どれも確かめられないときだけ、整形し直す。"""
    raw = path.read_bytes().decode()  # read_text() だと CRLF が LF になるので
    data = json.loads(raw)
    want = copy.deepcopy(data)
    want.setdefault("audio", {})["offset"] = value
    v = json.dumps(value)
    cands = [raw[:m.start()] + m.group(1) + v + raw[m.end():] for m in re.finditer(r'("offset"\s*:\s*)"auto"', raw)]
    for m in re.finditer(r'"audio"\s*:\s*\{', raw):
        cands += [raw[:m.end()] + f'"offset": {v}, ' + raw[m.end():], raw[:m.end()] + f'"offset": {v}' + raw[m.end():]]
    for cand in cands:
        try:
            if json.loads(cand) == want:
                return cand, False
        except ValueError:
            continue
    nl = "\r\n" if "\r\n" in raw else "\n"
    return json.dumps(want, ensure_ascii=False, indent=2).replace("\n", nl) + nl, True


def set_audio_offset(path, value):
    """event.json の audio.offset を書きかえる。戻り値は、整形し直したかどうか"""
    text, reformatted = plan_audio_offset(path, value)
    _write_atomic(path.resolve(), text.encode())  # シンボリックリンクなら、リンク先を書きかえる
    return reformatted


def pin_segments(p):
    """segments.json を、確認画面が保存するのと同じ形で segments_final.json に書く。

    autoStart / autoEnd（自動検出の値）は入れない。入れると、あとで segment をやり直して自動の値が変わったとき、
    確認画面が「手で直していない」とみなして新しい自動の値に差しかえるため。固定した区間を、黙って変えないようにする。"""
    segs = json.loads(p.segments_json.read_text())
    final = [{"id": s["id"], "title": s.get("title", ""), "speaker": s.get("speaker", ""),
              "start": s["start"], "end": s["end"],
              "start_clock": s.get("start_clock") or p.clock(s["start"]),
              "end_clock": s.get("end_clock") or p.clock(s["end"])} for s in segs]
    _write_atomic(p.final_json, json.dumps(final, ensure_ascii=False, indent=1).encode())


def _write_atomic(path, raw):
    from .review import write_atomic
    write_atomic(path, raw)


# ---- コマンド ----

def main(p, yes=False, include_out=False):
    inv = inventory(p, include_out)
    targets = inv["cache"] + (inv["output"] if include_out else [])
    todo, problems = pins(p) if targets else ([], [])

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
    for note in dict.fromkeys([n for _, _, n in CACHE_PATTERNS] + [JUNK_NOTE]):
        group = [x for x in inv["cache"] if x[3] == note]
        if not group:
            continue
        if len(group) == 1:
            shown = group[0][0]
        else:
            folders = sorted({x[0].rsplit("/", 1)[0] + "/" if "/" in x[0] else "./" for x in group})
            shown = "、".join(folders) + f" の {len(group)} ファイル"
        print(f"  {human(total(group)):>9}  {shown}  {note}")
    if todo:
        print("\n消す前に固定する値（作り直すと変わることがあるので、プロジェクトに書き残します）")
        for desc, _ in todo:
            print(f"  {desc}")
    if problems:
        print("\n固定できない値があるので、このままでは消せません")
        for desc in problems:
            print(f"  {desc}")

    if not targets:
        print("\n消せるものはありません。")
        return
    if problems:
        if yes:
            raise SystemExit("固定できない値があるので、何も消していません。")
        return
    if not yes:
        print(f"\n--yes を付けると、{len(targets)} ファイル {human(total(targets))} を消します（素材とプロジェクトには触れません）。")
        print("書き出しや確認画面を動かしているあいだは実行しないでください。")
        return

    for desc, fn in todo:
        fn()
        print(f"固定: {desc}")
    keep = {_ident(f) for _, _, f in protected_files(p)} - {None}
    removed = freed = 0
    for _, f, size, _ in targets:
        if _ident(f) in keep:  # 念のため。inventory で外しているので来ないはず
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
        where = "区間は segments_final.json" + ("、外部音声のズレは event.json" if p.audio_files else "")
        print(f"  書き出す:       confcut export（{where} から読みます）")
    print("  確認画面で直す: confcut analyze（または prepare → layout → segment）のあと confcut review")
