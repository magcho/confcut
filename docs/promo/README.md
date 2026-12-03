# 宣伝動画の作り方

README の GIF（`demo.gif`）と宣伝動画（約70秒・1920×1080・無音）を作るためのスクリプトです。
素材は**架空のイベント「Demo Conf 2026」**の録画を生成して使います。実在のイベント・人物・団体の情報は含みません（登壇者はイラスト、声は macOS の読み上げ音声、スポンサーは「Sponsor A」など）。

## 作り直す

```bash
brew install vhs            # ターミナルの撮影に使う
docs/promo/build.sh /tmp/confcut-promo
```

`/tmp/confcut-promo/confcut_promo.mp4` と `/tmp/confcut-promo/demo.gif` ができます（Apple M2 で15分ほど）。
GIF を差し替えるときは `demo.gif` をこのフォルダにコピーしてください。

## 何をしているか

| 段階 | スクリプト | 内容 |
|---|---|---|
| 1 | `make_recording.py` | 約51分・8セッションの配信録画（スライド・カメラ枠・テロップ・司会の呼び込み・拍手）と、1.5秒遅れて始まり2分割された外部レコーダーの音声を生成 |
| 2, 4 | `capture.py rec` | `confcut analyze` と `confcut export` を実際に実行し、出力をタイミング付きで記録 |
| 3 | `record_review.py` | Playwright で確認画面を操作して録画（見た目用のカーソルとキー表示を重ねる） |
| 5 | `tapes/*.tape.in` + `capture.py play` | VHS で、記録した出力を早送りで再生しながらターミナルを撮影 |
| 6, 7 | `compose.py` | タイトル・テロップ・数字の場面を描き、素材を早送りしてつなぐ。最後に GIF を切り出す |

- ターミナルの場面は、実際の出力を早送りで再生して撮っています。動画では早送りした区間に実際の倍率（記録の再生倍率×編集の倍率）を表示します
- 長時間の処理を VHS で直接撮ると、途中で接続が切れて失敗することがあるため、この方式にしています

## 調整するとき

- 場面の切り方とテロップは `compose.json` にあります。`*_parts` は素材のどこを何倍速で使うか（`[開始秒, 終了秒, 倍率]`）、`*_captions` は出力上の表示区間とテロップです
- 素材を撮り直すと各場面の時刻がずれることがあります。`ffmpeg -i footage/analyze.mp4 -vf "fps=1,tile=6x6" sheet.jpg` のように1秒ごとの一覧を作って確認してください
- 数字の場面（`numbers`）の時間は、ほかの処理と重ならない状態で `confcut analyze --no-transcribe` / `transcribe` / `export` を単独で実行して測った値です。計測し直したら書き換えてください
