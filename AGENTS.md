# AGENTS.md（開発メモ）

AI エージェントや、新しく開発に加わる人向けのメモです。使い方は [README.md](README.md)、設定は [docs/configuration.md](docs/configuration.md)、検出や書き出しの仕組みは [docs/how-it-works.md](docs/how-it-works.md) にあります。ここには、作業の前に知っておくと調べ直さずに済むことだけを書きます。

## 前提

- macOS（Apple Silicon）専用です。`ocrmac`（テロップの OCR）は pyobjc に依存していて macOS でしか動かず、`mlx-whisper`（文字起こし）は Apple Silicon の GPU（Metal）向けです。
- Linux では `uv sync` が pyobjc のビルドで失敗します。そのため CI も macOS で動かしています。
- Python は 3.12（`requires-python = ">=3.12,<3.13"`）。依存は uv で管理し、`uv.lock` をコミットしています。
- 実行時に `ffmpeg` / `ffprobe` を呼びます（Python の依存ではなく、別に入れる前提）。

## コマンド

```bash
uv sync                # 開発用の pytest / ruff も入る
uv run pytest -q       # テスト
uv run ruff check .    # lint
```

- CI（`.github/workflows/ci.yml`）は `macos-latest` の 1 ジョブで `uv sync --locked` → `ruff check .` → `pytest -q` を順に動かします。`--locked` なので、`pyproject.toml` の依存を変えたら `uv lock` で `uv.lock` も更新してください。
- ruff はバグにつながりやすいルール（`F`, `B`）だけを見ます。整形（formatter）は強制していないので、関係ない行の整形し直しはしないでください。`B905`（`zip()` の `strict=`）は、長さが違うときに短い方に合わせる前提の箇所があるので外しています。
- 1 行は 130 文字まで（`line-length = 130`）。

## モジュールの役割

`confcut.cli:main` がエントリーポイントです。各サブコマンドのモジュールは `cli.main()` の中で必要になったときに読み込みます。

| サブコマンド | ファイル | 内容 | 主な出力（プロジェクトフォルダ内） |
|---|---|---|---|
| `init` / `status` | `cli.py` | 雛形づくり、進み具合の表示 | `event.json`, `timetable.json`（`init` のみ） |
| （共通） | `project.py` | 設定の既定値 `DEFAULTS`、出力の場所、時刻の変換、外部音声の読み方 | — |
| `calibrate` | `calibrate.py` | 切り抜き位置の確認画像と OCR 結果 | `calibrate/*.jpg` |
| `prepare` / `sync` | `prepare.py` | 16kHz 音声、1 秒ごとの音量、外部音声とのズレ | `audio/` |
| `layout` | `layout.py` | キーフレームごとの「登壇中レイアウト」との差 | `layout.json` |
| `segment` | `segment.py` | テロップ OCR とタイムテーブルの照合で区間を推定 | `segments.json`, `ocr_cache.json` |
| `transcribe` | `transcribe.py` | 文字起こし（確認画面の補助。区間の検出には使わない） | `transcript/chunk_*.json` |
| `analyze` | `cli.py` | prepare → layout → segment → transcribe をまとめて実行 | — |
| `review` | `review.py`, `review_template.html` | 確認画面を作り、ローカルサーバーで配信。調整は `POST /save` で保存 | `review/`, `segments_final.json` |
| `export` | `export.py` | セッションごとの動画を書き出す | `out/*.mp4` |

- 設定は `event.json` を `project.DEFAULTS` に `deep_merge` したものです。新しい設定項目は `DEFAULTS` に既定値を足し、`docs/configuration.md` の表にも書いてください。
- 時刻は基本的に「録画の先頭からの秒」で扱います。その日の時刻（`HH:MM[:SS]`）は、表示のほか、設定の `ref_time` や `calibrate` の引数にも使います。
- 秒と時刻の変換は `Project.clock()`（秒 → 時刻）と `Project.to_rec()`（時刻または秒 → 秒）で行います。基準は録画を始めた時刻の `recording_start`（`event.json`、なければ `timetable.json`）です。
- `review_template.html` はビルドなしの 1 ファイルです。`review.build()` が `__DATA__` などの置き場所を文字列置換して `review/index.html` を作ります。

## 実装の決まりごと

- 外部コマンドは `project.run()`（`subprocess.run(..., check=True)` の薄い包み）か `subprocess.run` で呼びます。例外は `layout.py` のフレーム読み出しで、ここだけ `subprocess.Popen` を使っています。
- 次の 3 つは、一時ファイル（`.part.*`）に書いてから置きかえます: `prepare` の 16kHz WAV、`export` の動画、`review` の `/save`。途中で止めても壊れたファイルが残らないようにするためです。ほかの出力（`rms_1s.json`, `layout.json`, `segments.json`、確認画面のクリップなど）は直接書いています。
- 再実行したときの動きは段階ごとに違います。`prepare`（WAV・音量・ズレ）、`transcribe`（チャンク）、`export`（書き出し済み動画）は作成済みを飛ばし、`segment` は OCR キャッシュ（`ocr_cache.json`）を使い回します。`review` は `review/clips/` のクリップを使い回し、`index.html` は毎回作り直します。`layout.json` と `segments.json` は毎回作り直し、`confcut sync` は呼ぶたびにズレを測り直します。`--force` があるのは `init` / `prepare` / `export` だけです（`segment` や `transcribe` に付けると引数のエラーになります）。
- `segment` を作り直しても `segments_final.json`（確認画面で調整した区間）は残り、`export` はそちらを優先します（`Project.load_segments()`）。区間を作り直したのに書き出しに反映されないときは、ここを確認してください。
- `mlx_whisper`（`transcribe.py`）と `ocrmac`（`segment.ocr()`）は、モジュールの先頭ではなく関数の中で読み込んでいます。
- 利用者向けのメッセージ、コメント、ドキュメントは日本語です。コミットメッセージは英語で書いています。

## テスト

- テストは ffmpeg や OCR を実際には動かしません。`subprocess.run` を差しかえて、組み立てたコマンドを確かめます（例: `tests/test_export.py` の `ffmpeg_calls` は `monkeypatch.setattr(export.subprocess, "run", ...)`）。`project.run()` も呼ばれた時点で `subprocess.run` を参照するので、同じ差しかえが効きます。
- 区間検出は、OCR を通さずに `segment.match()` / `segment.norm()` / `segment.otsu()` を直接呼ぶか、合成した `layout.json` で `segment.talk_runs()` を確かめます（`tests/test_segment.py`）。
- `Project` の `cached_property`（`video_info`, `audio_lengths`, `audio_offset` など）は、`project.__dict__["video_info"] = {...}` のように値を入れて ffprobe を避けます。
- `tests/conftest.py` の `make_project()` と `project` fixture は、`examples/sample` の `event.json` / `timetable.json` を使ってプロジェクトを作ります。このサンプルには外部音声（`audio.files`）が 3 つ書かれているので、テストのプロジェクトも外部音声ありになります。録画の音声を使う経路を試すなら `project.audio_files = []` で空にしてください（`tests/test_export.py` の例）。逆に `tests/test_project.py` の `TestExternalInput` はこの 3 ファイルがある前提です。
- `review.py` のサーバー（`/save`）にはまだテストがありません。

## 設計方針と、採用しなかった案

- **書き出しの標準にノイズ除去は入れない。** ffmpeg の `anlmdn` を標準で入れる案は、聞き比べて採用しませんでした。ノイズが気になるセッションだけ `export.audio_filters` で個別に指定します（既定は `{}`）。
- **音量そろえに `loudnorm` は使わない。** 内部で 192kHz 処理になって遅く、ダイナミックモードでは音量が揺れるためです。区間全体のラウドネスを `ebur128` で測って一律にゲインをかけ、リミッターを通します（`export.py`）。`audio_filters` は音量を測る前にかかります。
- **映像は x264 と VideoToolbox のワーカーで分担する**（既定は `["x264", "vt"]`）。VideoToolbox はエンコーダが 1 基なので、`vt` を 2 つ並べても速くなりません。
- **文字起こしは区間の検出に使わない。** 境界の確認画面と、概要欄づくりの素材のためです。
- **同じセッションが何度も見つかったら（リハーサルなど）、予定時刻に最も近いものを採る**（`segment.py`）。
- **確認画面のクリップは元動画のフレーム境界から切る。** 整数秒から切ると、29.97fps などでクリップのフレームが元動画とフレーム未満ずれるためです（`review.build()` の中の `make_clip`）。
- **キーフレーム時刻は ffprobe の出力の最初の列だけ読む。** side data の付いたフレームは `0.000000,` のように区切りが付くためです（`layout.py`）。
- **サンプル・テスト・宣伝動画には架空のイベントだけを使う。** 公開リポジトリなので、実在のイベント名・人物・団体、実際の録画の情報は入れません（`examples/sample`、`docs/promo` も架空のデータです）。

## 知られている課題

- `review` の `/save` は、送られてきた全セッション分で `segments_final.json` を上書きします。古いタブや再読み込みしたタブから保存すると、ほかで直した調整（`review` を動かしたまま手で編集した内容も）が消えます（#8）。
