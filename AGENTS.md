# AGENTS.md（開発メモ）

AI エージェントや、新しく開発に加わる人向けのメモです。使い方は [README.md](README.md)、設定は [docs/configuration.md](docs/configuration.md)、検出や書き出しの仕組みは [docs/how-it-works.md](docs/how-it-works.md)、リリースの手順と版の上げ方は [docs/releasing.md](docs/releasing.md) にあります。ここには、作業の前に知っておくと調べ直さずに済むことだけを書きます。

## 前提

- 本番の処理は macOS（Apple Silicon）専用です。`ocrmac`（テロップの OCR）は pyobjc に依存していて macOS でしか動かず、`mlx-whisper`（文字起こし）は Apple Silicon の GPU（Metal）向けです。
- この 2 つは `pyproject.toml` の環境マーカー（`sys_platform == 'darwin'`）で macOS のときだけ入ります。Linux でも `uv sync` は通り、テストと lint は動きますが、`transcribe` や `segment` などの本番の処理は動きません。
- Python は 3.12（`requires-python = ">=3.12,<3.13"`）。依存は uv で管理し、`uv.lock` をコミットしています。
- 実行時に `ffmpeg` / `ffprobe` を呼びます（Python の依存ではなく、別に入れる前提）。`export.denoise` を使うときだけ、DeepFilterNet のコマンド `deep-filter` も呼びます（同じく外部コマンド。`export.deep_filter` で場所を指定でき、見つからなければ書き出しの前に止めます）。

## コマンド

```bash
uv sync                # 開発用の pytest / ruff も入る
uv run pytest -q       # テスト
uv run ruff check .    # lint
```

- CI はワークフローが 2 つあります（ほかにリリース用が 1 つ）。`.github/workflows/ci.yml` は PR と main への push のたびに `ubuntu-latest` で動き、`lint` ジョブ（開発用の依存だけを入れて `ruff check .`）と `test` ジョブ（`uv sync --locked` → `pytest -q`）を並べて回します。`.github/workflows/ci-macos.yml` の `test-macos` ジョブは、macOS で `uv sync --locked` のあと `mlx_whisper` と `ocrmac` が読み込めることを確かめてから `pytest -q` を動かします。こちらが動くのは、`pyproject.toml`・`uv.lock`・このワークフローを変える PR と、main への push、手での実行のときだけです。
- `.github/workflows/release.yml` は `v*` のタグの push で動き（`vX.Y.Z` の形でなければ失敗します）、タグと `pyproject.toml` の `version` を確かめてから、`CHANGELOG.md` のその版の節（`.github/scripts/release_notes.py` が取り出す）をノートにして GitHub リリースを作ります。
- 版は `pyproject.toml` の `version` だけに書きます。`confcut.__version__` は `importlib.metadata` で読みます。
- `--locked` なので、`pyproject.toml` の依存を変えたら `uv lock` で `uv.lock` も更新してください。
- 本体の依存（`project.dependencies`）には下限（`>=`）を付けます。下限がないと Renovate がその依存を追わず、脆弱性の修正 PR が出ません。普段の更新は依存ごとの PR ではなく、週 1 回のロックファイル更新（`lockFileMaintenance`）でまとめて上がります（`.github/renovate.json`）。
- ruff はバグにつながりやすいルール（`F`, `B`）だけを見ます。整形（formatter）は強制していないので、関係ない行の整形し直しはしないでください。`B905`（`zip()` の `strict=`）は、長さが違うときに短い方に合わせる前提の箇所があるので外しています。
- 1 行は 130 文字まで（`line-length = 130`）。

## モジュールの役割

`confcut.cli:main` がエントリーポイントです。各サブコマンドのモジュールは `cli.main()` の中で必要になったときに読み込みます。

| サブコマンド | ファイル | 内容 | 主な出力（プロジェクトフォルダ内） |
|---|---|---|---|
| `init` / `status` | `cli.py` | 雛形づくり、進み具合と区分ごとの容量の表示 | `event.json`, `timetable.json`（`init` のみ） |
| （共通） | `project.py` | 設定の既定値 `DEFAULTS`、出力の場所、時刻の変換、外部音声の読み方 | — |
| `calibrate` | `calibrate.py` | 切り抜き位置の確認画像と OCR 結果 | `calibrate/*.jpg` |
| `prepare` / `sync` | `prepare.py` | 16kHz 音声、1 秒ごとの音量、外部音声とのズレ | `audio/` |
| `layout` | `layout.py` | キーフレームごとの「登壇中レイアウト」との差 | `layout.json` |
| `segment` | `segment.py` | テロップ OCR とタイムテーブルの照合で区間を推定 | `segments.json`, `ocr_cache.json` |
| `transcribe` | `transcribe.py` | 文字起こし（確認画面の補助。区間の検出には使わない） | `transcript/chunk_*.json` |
| `analyze` | `cli.py` | prepare → layout → segment → transcribe をまとめて実行 | — |
| `review` | `review.py`, `review_template.html`, `placement.py` | 確認画面を作り、ローカルサーバーで配信。開いたときに `GET /segments` で今の内容と版を読み、調整は版（`If-Match`）を付けて `POST /save` で保存。版が違えば上書きせずに断る。離れた位置のプレビューは `POST /clip` でその場で作る。見つからなかったセッションは `placement.py` がタイムテーブルから位置を決めて仮置きする | `review/`, `segments_final.json` |
| `export` | `export.py` | セッションごとの動画を書き出す（選んだセッションだけ DeepFilterNet3 でノイズ除去） | `out/*.mp4` |
| `clean` | `clean.py` | ファイルを素材・プロジェクト・書き出し・キャッシュ・その他に分けて一覧にし、`--yes` でキャッシュを消す。消す前に自動の値を固定する | `event.json` の `audio.offset`、`segments_final.json`（固定するときだけ） |

- 設定は `event.json` を `project.DEFAULTS` に `deep_merge` したものです。新しい設定項目は `DEFAULTS` に既定値を足し、`docs/configuration.md` の表にも書いてください。
- 時刻は基本的に「録画の先頭からの秒」で扱います。その日の時刻（`HH:MM[:SS]`）は、表示のほか、設定の `ref_time` や `calibrate` の引数にも使います。
- 秒と時刻の変換は `Project.clock()`（秒 → 時刻）と `Project.to_rec()`（時刻または秒 → 秒）で行います。基準は録画を始めた時刻の `recording_start`（`event.json`、なければ `timetable.json`）です。
- `review_template.html` はビルドなしの 1 ファイルです。`review.build()` が `__DATA__` などの置き場所を文字列置換して `review/index.html` を作ります。

## 実装の決まりごと

- 外部コマンドは `project.run()`（`subprocess.run(..., check=True)` の薄い包み）か `subprocess.run` で呼びます。例外は `layout.py` のフレーム読み出しで、ここだけ `subprocess.Popen` を使っています。
- 次のものは、一時ファイル（`.part.*`）に書いてから置きかえます: `prepare` の 16kHz WAV、`export` の動画、`review` の `/save` と確認画面のクリップ、`clean` が固定のために書く `event.json` と `segments_final.json`。途中で止めても壊れたファイルが残らないようにするためです。`export.denoise` の中間の WAV は `tempfile.TemporaryDirectory`（`confcut-denoise-*`）に置き、そのセッションの書き出しが終われば失敗しても消します（プロジェクトフォルダの外なので `clean` の対象ではありません）。ほかの出力（`rms_1s.json`, `layout.json`, `segments.json`、`review/index.html` など）は直接書いています。
- 再実行したときの動きは段階ごとに違います。`prepare`（WAV・音量・ズレ）、`transcribe`（チャンク）、`export`（書き出し済み動画）は作成済みを飛ばし、`segment` は OCR キャッシュ（`ocr_cache.json`）を使い回します。`review` は `review/clips/` のクリップを使い回し、`index.html` は毎回作り直します。`layout.json` と `segments.json` は毎回作り直し、`confcut sync` は呼ぶたびにズレを測り直します。`--force` があるのは `init` / `prepare` / `export` だけです（`segment` や `transcribe` に付けると引数のエラーになります）。
- `segment` を作り直しても `segments_final.json`（確認画面で調整した区間）は残り、`export` はそちらを優先します（`Project.load_segments()`）。区間を作り直したのに書き出しに反映されないときは、ここを確認してください。
- `segments.json` には自動で見つけた区間だけを書きます。見つからなかったセッションの仮置きは、`review.build()` が毎回計算します。人が「書き出す」に印を付けるまで、確認画面はその区間を `"provisional": true` 付きで `segments_final.json` に保存します。`load_segments()` はそれも返すので、書き出しなど位置を信じて使う側では除いてください。印を付けた区間には `autoStart` / `autoEnd` を付けません（仮置きの位置が変わったときに、一緒に動かさないため）。
- 新しい中間ファイルを足したら、`clean.CACHE_PATTERNS` にも足してください（フォルダとファイル名のパターンの組で、フォルダは完全一致）。パターンに当たらないファイルは「その他」として `clean` で消されません（消してよいものだけを書き並べる形にして、LUT など利用者のファイルを消さないため）。素材とプロジェクトファイルは、パターンに当たっても消しません。
- `mlx_whisper`（`transcribe.py`）と `ocrmac`（`segment.ocr()`）は、モジュールの先頭ではなく関数の中で読み込んでいます。
- 利用者向けのメッセージ、コメント、ドキュメント、コミットメッセージは日本語で書きます。squash マージでは PR の題がそのままコミットの題になるので、PR の題と本文も日本語にしてください。Renovate が自動で作る依存更新のコミットと PR は英語のままです。

## テスト

- テストは ffmpeg や OCR を実際には動かしません。`subprocess.run` を差しかえて、組み立てたコマンドを確かめます（例: `tests/test_export.py` の `ffmpeg_calls` は `monkeypatch.setattr(export.subprocess, "run", ...)`）。`project.run()` も呼ばれた時点で `subprocess.run` を参照するので、同じ差しかえが効きます。
- 区間検出は、OCR を通さずに `segment.match()` / `segment.norm()` / `segment.otsu()` を直接呼ぶか、合成した `layout.json` で `segment.talk_runs()` を確かめます（`tests/test_segment.py`）。
- `Project` の `cached_property`（`video_info`, `audio_lengths`, `audio_offset` など）は、`project.__dict__["video_info"] = {...}` のように値を入れて ffprobe を避けます。
- `tests/conftest.py` の `make_project()` と `project` fixture は、`examples/sample` の `event.json` / `timetable.json` を使ってプロジェクトを作ります。サンプルに書かれた外部音声（`audio.files`）は既定で空にするので、テストのプロジェクトは録画の音声を使います。外部音声が要るテストだけ `make_project(..., audio_files=[...])` で渡してください（例: `tests/test_project.py` の `TestExternalInput`）。サンプルをそのまま写したものが要るときは `sample_dir` fixture を使います。
- `review.py` のサーバーは、`tests/test_review.py` の `review_server` fixture で `review.ReviewHTTPServer` と `make_handler()` を空いているポートに実際に立て、HTTP で確かめます。

## 設計方針と、採用しなかった案

- **書き出しの標準にノイズ除去は入れない。** ffmpeg の `anlmdn` を標準で入れる案は、聞き比べて採用しませんでした。ノイズが気になるセッションだけ個別に指定します。いちばん自然だったのは DeepFilterNet3 で、`export.denoise` に書いたセッションだけにかけます（既定は `{}`）。ffmpeg のフィルタで済むものは `export.audio_filters` で指定します（既定は `{}`）。
- **DeepFilterNet3 は音量そろえの前、切り出した元の音にかける。** 聞き比べて採用したのは、音量そろえのゲインやリミッターより前の元の音にかけてから音量をそろえる順番です（今の `audio_filters` はハイパスの後ろで、外部コマンドも挟めないので別の項目にしました）。ffmpeg のフィルタではないので、区間の音量を測って 48kHz の WAV に切り出し（小さければ持ち上げ）、`deep-filter -D -a <atten_lim_db>` に通し、その出力を元の大きさに戻してから `highpass` → `audio_filters` → 計測・ゲイン → リミッターに回します。`-D` は処理の遅れを詰めて映像と合わせるためで、出力の末尾が少し短くなる分は `apad` で区間の長さに戻します。中間の WAV は一時フォルダに置いて、セッションごとに消します。
- **DeepFilterNet3 にかける間だけ音を持ち上げる**（`export.denoise_gain()`）。`deep-filter` 0.5.6 は 10ms ごとの二乗平均が `1e-7`（約 -70 dBFS）未満だと処理せずに無音を返し（`libDF/src/tract.rs` の `process()`）、モデルも声が -46 dBFS あたりを切ると声ごと消すため、小さい録音をそのままかけると弱い声が途切れました。-70 dBFS の判定だけを避けても、モデルのほうは直りません。基準の -27 LUFS は、合成した声を大きさとノイズの量を変えて測り、弱い声が残ることと、途中のもっと小さい声（質疑など）への余裕から決めました。大きさを区間全体のラウドネスで決めないのは、途中の大きい音に引っぱられて小さい声が持ち上がらないためです。
- **音量そろえに `loudnorm` は使わない。** 内部で 192kHz 処理になって遅く、ダイナミックモードでは音量が揺れるためです。区間全体のラウドネスを `ebur128` で測って一律にゲインをかけ、リミッターを通します（`export.py`）。`audio_filters` は音量を測る前にかかります。
- **映像は x264 と VideoToolbox のワーカーで分担する**（既定は `["x264", "vt"]`）。VideoToolbox はエンコーダが 1 基なので、`vt` を 2 つ並べても速くなりません。
- **文字起こしは区間の検出に使わない。** 境界の確認画面と、概要欄づくりの素材のためです。
- **見つからなかったセッションは、仮置きのまま書き出さない。** 位置は予定からの推測で数分ずれることがあり、気づかずに違う場面の動画ができるほうが困るためです。書き出さなかったことは `export` の最初に知らせます。
- **同じセッションが何度も見つかったら（リハーサルなど）、予定時刻に最も近いものを採る**（`segment.py`）。
- **確認画面のクリップは元動画のフレーム境界から切る。** 整数秒から切ると、29.97fps などでクリップのフレームが元動画とフレーム未満ずれるためです（`review.make_clip()`）。
- **キーフレーム時刻は ffprobe の出力の最初の列だけ読む。** side data の付いたフレームは `0.000000,` のように区切りが付くためです（`layout.py`）。
- **サンプル・テスト・宣伝動画には架空のイベントだけを使う。** 公開リポジトリなので、実在のイベント名・人物・団体、実際の録画の情報は入れません（`examples/sample`、`docs/promo` も架空のデータです）。
