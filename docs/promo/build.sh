#!/usr/bin/env bash
# 宣伝動画と README 用 GIF を一から作り直す（架空のデモ録画を生成するところから）。
# 使い方: docs/promo/build.sh <作業フォルダ>
# 必要なもの: macOS（say・ヒラギノ）、uv、ffmpeg、vhs（brew install vhs）
set -euo pipefail

PROMO=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$PROMO/../.." && pwd)
mkdir -p "$1"
WORK=$(cd "$1" && pwd)
PORT=${PORT:-8790}
PY=(uv run -q --project "$REPO" python)
CONFCUT=(uv run -q --project "$REPO" confcut)
PYBIN=$("${PY[@]}" -c 'import sys; print(sys.executable)')  # 撮影用シェルから記録を再生する Python
replay() { "${PY[@]}" -c "import json; print(json.load(open('$PROMO/compose.json'))['$1_replay'])"; }

echo "== 1/7 デモ録画を生成"
"${PY[@]}" "$PROMO/make_recording.py" "$WORK"

echo "== 2/7 プロジェクトを用意して解析（出力をタイミング付きで記録）"
rm -rf "$WORK/myconf" && mkdir -p "$WORK/myconf" "$WORK/footage"
cp "$PROMO"/config/*.json "$WORK/myconf/"
cd "$WORK/myconf"
"${PY[@]}" "$PROMO/capture.py" rec "$WORK/footage/analyze_rec.json" -- "${CONFCUT[@]}" analyze --no-transcribe
"${CONFCUT[@]}" transcribe

echo "== 3/7 確認画面の操作を録画"
uv run -q --with playwright playwright install chromium
"${CONFCUT[@]}" review --port "$PORT" --no-open &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
until curl -sf -o /dev/null "http://127.0.0.1:$PORT/"; do sleep 1; done
uv run -q --with playwright python "$PROMO/record_review.py" "http://127.0.0.1:$PORT/" "$WORK/footage"
kill $SERVER

echo "== 4/7 書き出し（出力をタイミング付きで記録）"
"${PY[@]}" "$PROMO/capture.py" rec "$WORK/footage/export_rec.json" -- "${CONFCUT[@]}" export

echo "== 5/7 ターミナルを撮影（記録を早送りで再生）"
for t in analyze export; do
  sed -e "s#@WORK@#$WORK#g" -e "s#@PROMO@#$PROMO#g" -e "s#@PY@#$PYBIN#g" -e "s#@REPLAY@#$(replay $t)#g" \
    "$PROMO/tapes/$t.tape.in" > "$WORK/$t.tape"
  vhs "$WORK/$t.tape"
done

echo "== 6/7 動画を組み立て"
"${PY[@]}" "$PROMO/compose.py" "$WORK"

echo "== 7/7 README 用 GIF"
"${PY[@]}" "$PROMO/compose.py" "$WORK" gif

echo "完成: $WORK/confcut_promo.mp4, $WORK/demo.gif"
