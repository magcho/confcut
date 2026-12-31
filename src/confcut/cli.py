"""confcut のコマンドライン。各サブコマンドは -C で指定したプロジェクトフォルダ（既定はカレント）で動く。"""
import argparse
import json
import re
import sys
from pathlib import Path

from . import __version__
from .project import Project, media_duration

EVENT_TEMPLATE = {
    "name": "",
    "video": "",
    "recording_start": "",
    "timetable": "timetable.json",
    "audio": {"files": [], "offset": "auto"},
    "layout": {"enabled": True, "crop": None, "ref_time": None},
    "caption": {"crop": None},
    "transcribe": {"language": "ja", "prompt": ""},
    "export": {"lufs": -16.0, "filename": "{id}_{title}"},
}

TIMETABLE_TEMPLATE = {
    "event": "",
    "blocks": [
        {"start": "10:00", "end": "10:10", "kind": "opening",
         "talks": [{"id": "opening", "title": "オープニング", "speaker": ""}]},
        {"start": "10:10", "end": "10:50", "talks": [
            {"id": "s01", "title": "セッション1のタイトル", "speaker": "登壇者名"},
            {"id": "s02", "title": "セッション2のタイトル", "speaker": "登壇者名"},
        ]},
    ],
}


def cmd_init(a):
    root = Path(a.dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    ev = root / "event.json"
    if ev.exists() and not a.force:
        raise SystemExit(f"{ev} は既にあります（上書きするなら --force）。")
    video = Path(a.video).expanduser().resolve()
    if not video.exists():
        raise SystemExit(f"録画が見つかりません: {video}")
    cfg = json.loads(json.dumps(EVENT_TEMPLATE))
    cfg["name"] = a.name or ""
    cfg["video"] = _relpath(video, root)
    m = re.search(r"(20\d{6})[_-]?(\d{2})(\d{2})(\d{2})", video.name)
    if a.start:
        cfg["recording_start"] = a.start
    elif m:
        cfg["recording_start"] = f"{m[2]}:{m[3]}:{m[4]}"
        print(f"録画開始時刻をファイル名から推定: {cfg['recording_start']}（違っていたら event.json を直してください）")
    else:
        print("注意: 録画開始時刻がわからないので、event.json の recording_start を手で入れてください。")
    for f in a.audio or []:
        if not Path(f).exists():
            raise SystemExit(f"音声ファイルが見つかりません: {f}")
    cfg["audio"]["files"] = [_relpath(f, root) for f in a.audio or []]
    if a.audio:
        total = sum(media_duration(f) for f in a.audio)
        print(f"外部音声 {len(a.audio)} ファイル、合計 {total / 3600:.2f} 時間（指定した順につなげて使います）")
    ev.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    tt = root / "timetable.json"
    if not tt.exists():
        t = dict(TIMETABLE_TEMPLATE, event=a.name or "")
        tt.write_text(json.dumps(t, ensure_ascii=False, indent=2) + "\n")
    print(f"作成: {ev}\n      {tt}")
    print("次: timetable.json を書き、`confcut calibrate` で layout.crop と caption.crop を決めてください。")


def _relpath(f, root):
    """近くにあるファイルはプロジェクトフォルダからの相対パス（フォルダごと移動しても使える）、遠いものは絶対パスで書く"""
    import os
    f = Path(f).expanduser().resolve()
    rel = os.path.relpath(f, root)
    return rel if rel.count("..") <= 1 else str(f)


def cmd_status(p):
    segs = json.loads(p.segments_json.read_text()) if p.segments_json.exists() else None
    pending = 0
    if p.final_json.exists():
        try:
            pending = sum(1 for s in json.loads(p.final_json.read_text()) if s.get("provisional"))
        except (ValueError, AttributeError, TypeError):
            pass  # 手で直して壊れていても、進み具合の表示は続ける
    outs = [f for f in p.out_dir.glob("*.mp4") if ".part." not in f.name] if p.out_dir.exists() else []
    chunks = list(p.transcript_dir.glob("chunk_*.json")) if p.transcript_dir.exists() else []
    rows = [
        ("prepare", p.wav16k.exists() and p.rms_json.exists(), ""),
        ("sync", not p.audio_files or p.cfg["audio"]["offset"] != "auto" or p.sync_json.exists(),
         "" if not p.audio_files else (f'{json.loads(p.sync_json.read_text())["offset"] * 1000:+.1f} ms' if p.sync_json.exists() else "")),
        ("layout", not p.cfg["layout"]["enabled"] or not p.cfg["caption"]["enabled"] or p.layout_json.exists(), ""),
        ("segment", segs is not None, f"{len(segs)} / {len(p.talks)} セッション" if segs is not None else ""),
        ("transcribe", bool(chunks), f"{len(chunks)} チャンク" if chunks else ""),
        ("review", p.final_json.exists(), "未調整（segments.json で書き出し）" if not p.final_json.exists() else "segments_final.json あり"
         + (f"（切り位置を決めていない仮置き {pending} セッション）" if pending else "")),
        ("export", bool(outs), f"{len(outs)} ファイル" if outs else ""),
    ]
    print(f"{p.cfg['name'] or p.root.name}  ({p.root})")
    for name, done, note in rows:
        print(f"  {'✓' if done else '·'} {name:10} {note}")

    from .clean import human, inventory, total
    inv = inventory(p)
    missing = [shown for shown, _, size, _ in inv["material"] if size is None]
    print("\n  容量")
    print(f"    {human(total(inv['material'])):>9}  素材: 録画と外部音声（confcut は消しません）"
          + (f"  見つからない素材: {', '.join(missing)}" if missing else ""))
    print(f"    {human(total(inv['project'])):>9}  プロジェクト: event.json、タイムテーブル、segments_final.json")
    print(f"    {human(total(inv['output'])):>9}  書き出し: out/ の動画 {len(inv['output'])} ファイル")
    print(f"    {human(total(inv['cache'])):>9}  キャッシュ: 作り直せる中間ファイル（`confcut clean` で一覧、`--yes` で消せます）")
    if inv["other"]:
        print(f"    {human(total(inv['other'])):>9}  その他: confcut が作っていないファイル {len(inv['other'])} 個")
    parts = [shown for shown, _, _, _ in inv["cache"] if ".part." in shown.rsplit("/", 1)[-1]]
    if parts:
        print(f"  書きかけのファイルが {len(parts)} 個あります（途中で止めた書き出しなど）: {', '.join(parts[:3])}"
              + (" …" if len(parts) > 3 else ""))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="confcut", description="カンファレンス録画をセッションごとの動画に切り出す")
    ap.add_argument("-C", "--project", default=".", help="プロジェクトフォルダ（event.json のある場所、既定はカレント）")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<command>")

    s = sub.add_parser("init", help="プロジェクトを作る（event.json と timetable.json の雛形）")
    s.add_argument("dir", help="作るフォルダ")
    s.add_argument("--video", required=True, help="録画ファイル")
    s.add_argument("--audio", nargs="+", help="外部音声（レコーダーの WAV など）。分割されているなら順番に並べる")
    s.add_argument("--name", help="イベント名（確認画面の見出しなど）")
    s.add_argument("--start", help="録画開始時刻 HH:MM:SS（ファイル名から推定できないとき）")
    s.add_argument("--force", action="store_true")

    sub.add_parser("status", help="どこまで進んだかと、区分ごとの容量を表示")
    s = sub.add_parser("clean", help="作り直せる中間ファイル（キャッシュ）を一覧にする。--yes で消す")
    s.add_argument("--yes", action="store_true", help="一覧だけでなく、実際に消す（素材とプロジェクトには触れない）")
    s.add_argument("--include-out", action="store_true", help="書き出した動画（out/）も消す対象に入れる")
    s = sub.add_parser("calibrate", help="切り抜き位置の確認画像とテロップ OCR 結果を出す")
    s.add_argument("at", nargs="*", help="確認する時刻 HH:MM[:SS]（複数可。省略時は基準フレーム）")
    s = sub.add_parser("prepare", help="解析用の音声を取り出す（＋外部音声のズレ計測）")
    s.add_argument("--force", action="store_true")
    sub.add_parser("sync", help="外部音声と録画のズレを測り直す")
    sub.add_parser("layout", help="登壇中かどうかをキーフレームごとに判定")
    sub.add_parser("segment", help="テロップ OCR でセッションの区間を推定")
    sub.add_parser("transcribe", help="文字起こし（確認画面の補助、途中再開可）")
    s = sub.add_parser("analyze", help="prepare → layout → segment → transcribe をまとめて実行")
    s.add_argument("--no-transcribe", action="store_true")
    s = sub.add_parser("review", help="確認画面を作ってブラウザで開く")
    s.add_argument("--port", type=int)
    s.add_argument("--no-open", action="store_true", help="ブラウザを開かない")
    s.add_argument("--build-only", action="store_true", help="ページを作るだけでサーバーは起動しない")
    s = sub.add_parser("export", help="セッションごとの動画を書き出す")
    s.add_argument("--only", default="", help="書き出す id（カンマ区切り）")
    s.add_argument("--force", action="store_true", help="書き出し済みも作り直す")
    s.add_argument("--fix-audio", action="store_true", help="書き出し済みの映像はそのまま、音声だけ作り直す")
    s.add_argument("--workers", help="x264,vt のように指定（既定は event.json の export.workers）")
    s.add_argument("--audio-source", choices=["external", "video"], help="使う音声（既定は外部音声があればそちら）")

    a = ap.parse_args(argv)
    if a.cmd == "init":
        return cmd_init(a)
    p = Project(a.project)
    if a.cmd == "status":
        return cmd_status(p)
    if a.cmd == "clean":
        from . import clean
        return clean.main(p, yes=a.yes, include_out=a.include_out)
    if a.cmd == "calibrate":
        from . import calibrate
        return calibrate.main(p, a.at)
    if a.cmd in ("prepare", "analyze"):
        from . import prepare
        prepare.main(p, getattr(a, "force", False))
    if a.cmd == "sync":
        from . import prepare
        prepare.sync(p)
    if a.cmd in ("layout", "analyze"):
        from . import layout
        layout.main(p)
    if a.cmd in ("segment", "analyze"):
        from . import segment
        segment.main(p)
    if a.cmd == "transcribe" or (a.cmd == "analyze" and not a.no_transcribe):
        from . import transcribe
        transcribe.main(p)
    if a.cmd == "review":
        from . import review
        review.build(p)
        if not a.build_only:
            review.serve(p, a.port, not a.no_open)
    if a.cmd == "export":
        from . import export
        export.main(p, only=[x for x in a.only.split(",") if x], force=a.force, fix_audio=a.fix_audio,
                    workers=a.workers.split(",") if a.workers else None, audio_source=a.audio_source)


if __name__ == "__main__":
    sys.exit(main())
