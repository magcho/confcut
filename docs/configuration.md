# 設定ファイルの書き方

プロジェクトフォルダには `event.json`（設定）と `timetable.json`（タイムテーブル）を置きます。
`confcut init` で雛形ができます。書いていない項目は既定値が使われます。

- [event.json](#eventjson)
  - [基本](#基本)
  - [audio](#audio) / [layout](#layout) / [caption](#caption) / [trim](#trim) / [transcribe](#transcribe) / [review](#review) / [export](#export)
- [timetable.json](#timetablejson)
- [時刻と座標の書き方](#時刻と座標の書き方)

## event.json

設定例は [examples/sample/event.json](../examples/sample/event.json)。

### 基本

| キー | 既定 | 説明 |
|---|---|---|
| `name` | `""` | イベント名。確認画面の見出しになる |
| `video` | （必須） | 録画ファイル。プロジェクトフォルダからの相対パスか絶対パス |
| `recording_start` | （必須） | 録画を開始した時刻 `HH:MM:SS`。分単位で合っていれば十分 |
| `timetable` | `"timetable.json"` | タイムテーブルのファイル |

### audio

外部で録った音声（ミキサー出力をレコーダーで録った WAV など）に差し替えるときに設定します。空なら録画の音声を使います。

| キー | 既定 | 説明 |
|---|---|---|
| `files` | `[]` | 音声ファイル。分割されている場合は**録音順**に並べる。つなげて1本として扱う |
| `offset` | `"auto"` | 録画とのズレ（秒）。`"auto"` なら `confcut prepare` / `confcut sync` で測った値（`audio/sync.json`）を使う。数値を書けばそれを使う。`confcut clean --yes` は、消す前に測った値をここに書く |

ズレは「録画の t 秒 = 外部音声の t + offset 秒」の意味です。録画内の5か所で相互相関を取り、その中央値を使います。

### layout

「登壇中か休憩中か」を画面の一部の見た目で判定します。

| キー | 既定 | 説明 |
|---|---|---|
| `enabled` | `true` | `false` にすると判定を省き、録画全体をテロップ OCR で調べる（遅いが、レイアウトが変わらない配信でも使える） |
| `crop` | （必須） | 登壇中と休憩中で見た目がはっきり変わる領域 `[幅, 高さ, x, y]` |
| `ref_time` | 自動 | 確実に登壇中の時刻。省略時はタイムテーブル上の最初の通常セッションの開始10分後 |
| `min_run_sec` | `60` | これより短い「登壇中」は無視する |

### caption

セッションを特定するテロップの読み取り設定です。

| キー | 既定 | 説明 |
|---|---|---|
| `enabled` | `true` | `false` にすると、`layout` と `segment` の自動検出を省き、全セッションを確認画面にタイムテーブルの位置で仮置きする（テロップの出ない配信向け。`layout.crop` と `caption.crop` は要らない） |
| `crop` | （必須） | テロップの帯 `[幅, 高さ, x, y]` |
| `sample_sec` | `20` | 登壇中の区間を何秒おきに読むか。短い LT が続くなら小さくしてもよい |
| `match_min` | `0.45` | タイトル照合のスコアがこれ未満なら「該当なし」扱い |
| `languages` | `["ja-JP", "en-US"]` | OCR の言語（Apple Vision の言語コード） |

### trim

| キー | 既定 | 説明 |
|---|---|---|
| `silence_db` | `-50` | 区間の端にあるこれより小さい音（マイクのミュート）を削る |

### transcribe

| キー | 既定 | 説明 |
|---|---|---|
| `model` | `"mlx-community/whisper-large-v3-turbo"` | Whisper のモデル（MLX 版） |
| `language` | `"ja"` | 言語。`""` なら自動判定 |
| `prompt` | `""` | 専門用語のヒント。イベント名や頻出する技術用語を並べると表記が安定する（長すぎると無視される。200字程度まで） |
| `chunk_min` | `30` | 何分ごとに区切って処理・保存するか |

### review

| キー | 既定 | 説明 |
|---|---|---|
| `port` | `8765` | 確認画面のポート（`--port` でも変えられる） |
| `window_sec` | `30` | 境界の前後何秒をプレビューするか |

### export

| キー | 既定 | 説明 |
|---|---|---|
| `pad` | `0` | 区間の前後に足す秒数。`0` なら区間の切り位置（確認画面で直したならその位置）どおりに書き出す |
| `filename` | `"{id}_{title}"` | 出力ファイル名。`{id}` `{title}` `{speaker}` のほか、timetable のセッションに書いた任意の項目が使える。80文字で切る |
| `workers` | `["x264", "vt"]` | 同時に動かすエンコーダ。`x264`（CPU）と `vt`（VideoToolbox） |
| `x264_crf` | `16` | x264 の品質（小さいほど高画質・大きいファイル） |
| `vt_bitrate` | `"8M"` | VideoToolbox のビットレート |
| `audio_bitrate` | `"256k"` | AAC のビットレート |
| `normalize` | `true` | セッションごとに音量をそろえる |
| `lufs` | `-16.0` | 目標ラウドネス（YouTube の基準は -14） |
| `true_peak` | `-1.5` | ピークの上限（dBTP） |
| `highpass` | `80` | 低域カット（Hz）。空調や振動のノイズを減らす。`0` で無効 |
| `video_filters` | `{}` | セッション id ごとの ffmpeg 映像フィルタ（下記） |
| `audio_filters` | `{}` | セッション id ごとの ffmpeg 音声フィルタ。`highpass` の後、音量を測る前にかかる（例: `{"s03": "anlmdn=s=0.0002"}` でヒスノイズを減らす）。変えたら `--only <id> --fix-audio` で音声だけ作り直せます |
| `denoise` | `{}` | DeepFilterNet3 でノイズ除去するセッション（[下記](#denoise-の例)）。書いたセッションだけにかかる |
| `denoise_atten_lim_db` | `100` | `denoise` で `atten_lim_db` を書かなかったセッションの減衰の上限（dB）。`100` は上限なし（いちばん強い） |
| `deep_filter` | `"deep-filter"` | DeepFilterNet のコマンド。PATH にないときは実行ファイルのパスを書く（プロジェクトフォルダからの相対パスか絶対パス） |

- `pad` や切り位置を変えたあとに `--fix-audio` で音声だけ作り直すと、映像と音声の位置と長さがずれます。`--force`（切り位置を変えたセッションだけなら `--only <id> --force`）で作り直してください。`pad` の既定が `2.0` だった版で書き出した動画も同じです

#### video_filters の例

登壇者 PC の色がおかしかったセッションだけ、スライド領域に色補正の LUT をかける例（冒頭10秒の待機画面は補正しない）:

```json
"video_filters": {
  "s02": "split[a][b];[b]crop=1502:844:24:32,format=rgb24,lut3d=file=colorfix.cube:interp=tetrahedral[c];[a][c]overlay=24:32:enable='gte(t,10)',format=yuv420p"
}
```

- ffmpeg はプロジェクトフォルダで実行されるので、LUT などのファイルはプロジェクトフォルダからの相対パスで書けます
- `t` は書き出す動画の先頭からの秒です。`pad` を足しているときは動画の先頭が区間の開始より `pad` 秒前になるので、区間の開始から数えた秒は `t - pad` です
- `--fix-audio` は映像をコピーするだけなので、フィルタを変えたら `--only <id> --force` で作り直してください

#### denoise の例

録音レベルが低くて、音量をそろえるとヒスノイズ（サーッという音）が目立つセッションだけ、DeepFilterNet3 でノイズを除きます。

```json
"denoise": {
  "s03": true,
  "s07": {"atten_lim_db": 18}
}
```

- `true` なら `denoise_atten_lim_db`（既定 `100`）の強さでかけます。`{"atten_lim_db": 数値}` でセッションごとに変えられます。数値はノイズを最大で何 dB 下げるかで、小さいほど元の音が多く残り、弱めになります（`0` はかけないのと同じ。DeepFilterNet は 0.01 未満を素通しにするので、それも同じに扱います）。`12`〜`18` あたりも試して、聞いて決めてください
- `false` を書くか、そのセッションを書かなければかかりません（区間にない id を書いたときは、書き出しの最初に注意を出して、そのままかけずに書き出します）。**標準ではどのセッションにもかけません**（聞き比べて、全セッションの標準にはしないことにしました）
- かかる順番は「区間の音声を切り出す（外部音声があればそちら）→ **DeepFilterNet3** → `highpass` → `audio_filters` → 音量を測ってゲイン → リミッター」です。フィルタやリミッターで変える前の音にかけるほうが、声が自然に残ります
- 小さく録れた音は、DeepFilterNet3 にかける間だけ自動で持ち上げ、同じだけ戻します。小さいままかけると、弱い声や語尾がノイズと一緒に消えるためです。持ち上げた量は書き出し中に表示します。設定は要りません（[仕組み](how-it-works.md#音声)）
- 小さい声に合わせて持ち上げるので、途中の大きい音（拍手や動画など）は、割れないようにリミッターで抑えます。`normalize` を `false` にしていても、そこだけは元より小さくなることがあります
- 変えたら `confcut export --only <id> --fix-audio` で音声だけ作り直せます
- 切り出した音声（48kHz・16bit の WAV）と DeepFilterNet3 の出力は一時フォルダ（macOS では `$TMPDIR` の下）に置き、セッションを書き出し終えたら（失敗しても）消します。1時間のモノラル音声で約0.7GB の空きが要ります（ステレオならその倍）。ノイズ除去するセッションは切り出しから書き出しの終わりまでを同時に2つまでにしているので、最大でその2つ分です
- DeepFilterNet3 は CPU で動き、区間の音声をまるごとメモリに読むので、そのセッションの書き出しはふだんより時間とメモリを使います。ノイズ除去は同時に2セッションまでにしています

#### deep-filter の入れ方

DeepFilterNet3 は Python の依存には入れておらず、[DeepFilterNet](https://github.com/Rikorose/DeepFilterNet) のコマンド `deep-filter` を外部コマンドとして呼びます。`denoise` を使うときだけ必要です。

1. [DeepFilterNet のリリース](https://github.com/Rikorose/DeepFilterNet/releases)から Apple Silicon 用のバイナリ（`deep-filter-0.5.6-aarch64-apple-darwin` など、名前に `aarch64-apple-darwin` が付いたもの）をダウンロードする。DeepFilterNet3 のモデルが組み込まれています
2. 実行できるようにして、PATH の通った場所に `deep-filter` という名前で置く

   ```bash
   chmod +x deep-filter-0.5.6-aarch64-apple-darwin
   xattr -d com.apple.quarantine deep-filter-0.5.6-aarch64-apple-darwin  # ブラウザで落とした場合に Gatekeeper に止められないように（No such xattr と出たら不要だったということで、問題ありません）
   mv deep-filter-0.5.6-aarch64-apple-darwin ~/.local/bin/deep-filter
   deep-filter --version
   ```

3. PATH に置かない場合は、`event.json` の `export.deep_filter` に実行ファイルのパスを書く

`denoise` に書いたセッションを書き出すのに `deep-filter` が見つからないときは、書き出しを始める前にエラーで止まります。

## timetable.json

```json
{
  "event": "MyConf 2026",
  "blocks": [
    { "start": "10:30", "end": "10:40", "kind": "opening",
      "talks": [{ "id": "opening", "title": "オープニング", "speaker": "" }] },
    { "start": "10:40", "end": "11:25", "talks": [
      { "id": "s01", "title": "型で設計を語る", "speaker": "山田 太郎 / taro" },
      { "id": "s02", "title": "ビルドを速くする10の方法", "speaker": "鈴木 花子", "minutes": 20 }
    ]}
  ]
}
```

### blocks（ブロック）

時間枠のまとまりです。公式タイムテーブルの1コマ（「20分×2本」「LT×6本」など）をそのまま1ブロックにすると楽です。

| キー | 必須 | 説明 |
|---|---|---|
| `start` | ✓ | 開始予定 `HH:MM` |
| `end` | | 終了予定。セッションの予定の長さ（= 枠の長さ ÷ 本数）の計算に使う |
| `kind` | | 種別のメモ（`opening` / `closing` は基準フレームの自動選択で除外される） |
| `talks` | ✓ | セッションの配列 |

### talks（セッション）

| キー | 必須 | 説明 |
|---|---|---|
| `id` | ✓ | 一意な id。出力ファイル名の先頭になる（`s01`、`lt03` など） |
| `title` | ✓ | タイトル。テロップの表記に近いほど照合が確実 |
| `speaker` | | 登壇者名。`/` や `(` より前の部分がテロップに含まれていると照合が強くなる |
| `minutes` | | 予定の長さ（分）。省略時は枠の長さから計算。予定と大きく違う区間を警告するのに使う |
| `start` | | このセッション自体の開始予定。省略時はブロックの開始 |

時刻は「同じセッションが複数見つかったときに予定に近いほうを選ぶ」「長さの警告」「見つからなかったセッションを確認画面のどこに仮置きするか」に使うだけなので、当日の押し・巻きは気にしなくて構いません。
任意の項目（`url` など）を追加してもよく、`export.filename` から参照できます。

## 時刻と座標の書き方

- **時刻**: `ref_time` やコマンドの引数で、`"HH:MM"` / `"HH:MM:SS"` は**実際の時刻**（`recording_start` を基準に録画内の位置へ変換）、数値は**録画の先頭からの秒数**です
- **座標**: `[幅, 高さ, 左端x, 上端y]`。録画の解像度（1920x1080 など）そのままのピクセル座標です。`confcut calibrate` の画像に 100px ごとの目盛りが入っています
