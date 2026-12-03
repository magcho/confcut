"""コマンドを擬似端末で実行し、出力をタイミング付きで記録する / 記録を早送りで再生する。
記録: python capture.py rec <out.json> -- <command...>
再生: python capture.py play <out.json> [倍速]"""
import json
import os
import pty
import sys
import time


def rec(path, cmd):
    t0, chunks = time.time(), []

    def read(fd):
        data = os.read(fd, 4096)
        chunks.append([round(time.time() - t0, 3), data.decode("utf-8", "replace")])
        return data

    pty.spawn(cmd, read)
    json.dump(chunks, open(path, "w"), ensure_ascii=False)


def play(path, speed):
    chunks, prev = json.load(open(path)), 0.0
    for t, s in chunks:
        time.sleep(max(0.0, (t - prev) / speed))
        prev = t
        sys.stdout.write(s)
        sys.stdout.flush()


if sys.argv[1] == "rec":
    rec(sys.argv[2], sys.argv[sys.argv.index("--") + 1:])
else:
    play(sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 1.0)
