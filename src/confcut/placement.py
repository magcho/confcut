"""自動で見つからなかったセッションを、タイムテーブルの予定から録画内に「仮置き」する。

仮置きは確認画面（review）が使うだけで、segments.json には書かない（segments.json は自動で見つけた区間だけにしておく）。
  1. 予定の位置  セッションの start。なければ、枠（ブロック）の開始から前のセッションの長さを順に足した位置
  2. 押し・巻き  近くの見つかったセッション（最大3つ）が予定から何秒ずれているかの中央値だけずらす
  3. 前後の区間  タイムテーブルで前後にあるセッションの区間とは重ならないようにする（入る所がなければそのまま。ずれが大きく違うものは使わない）
  4. 録画の範囲  はみ出す分は切る。範囲の外なら、録画の端に置いて outside を付ける
あくまで探し始める場所の目安なので、人が決めるまで書き出しには使わない。
"""
from statistics import median

from .project import parse_hms

DEFAULT_MINUTES = 20  # 枠の終わりも次の枠もなく、予定の長さが分からないとき
MAX_GAP_SEC = 1800  # 近くのセッションとのずれの差がこれより大きいものは、別の場所を誤って拾ったとみなし、前後の区間に使わない
MIN_SEC = 60  # 前後の区間とのすき間や、録画に残る長さがこれより短ければ、入る所がないとみなす


def plan(p):
    """タイムテーブルどおりなら録画の何秒目から何秒目か: {id: (開始, 終了)}"""
    out = {}
    blocks = p.timetable["blocks"]
    talks = {t["id"]: t for t in p.talks}
    for i, b in enumerate(blocks):
        begin = parse_hms(b["start"]) - p.rec0
        later = [parse_hms(x["start"]) - p.rec0 for x in blocks[i + 1:]]
        after = min((x for x in later if x > begin), default=None)
        cursor = begin
        for t in b["talks"]:
            tk = talks[t["id"]]
            minutes = p.expected_minutes(tk)
            if not minutes or minutes <= 0:  # 枠の終わりが書かれていなければ、次の枠の開始までを等分する
                minutes = (after - begin) / 60 / tk["block_size"] if after is not None else DEFAULT_MINUTES
            start = p.sched_offset(tk) if tk.get("start") else cursor
            out[tk["id"]] = (start, start + minutes * 60)
            cursor = start + minutes * 60
    return out


def place_missing(p, segs):
    """segs（自動で見つけた区間）にないセッションの仮置きを、segments.json と同じ形で返す"""
    planned = plan(p)
    found = {s["id"]: s for s in segs if s["id"] in planned}
    total = p.video_info["duration"]
    delays = {i: s["start"] - planned[i][0] for i, s in found.items()}
    out = []
    for k, tk in enumerate(p.talks):
        if tk["id"] in found:
            continue
        a, b = planned[tk["id"]]
        near = sorted(found, key=lambda i: abs(planned[i][0] - a))[:3]
        delay = median(delays[i] for i in near) if near else 0.0
        a, b = a + delay, b + delay
        outside = b <= 0 or a >= total
        if outside:
            a = 0.0 if b <= 0 else max(0.0, total - (b - a))
            b = min(total, a + (planned[tk["id"]][1] - planned[tk["id"]][0]))
        else:
            ok = {i for i in found if abs(delays[i] - delay) <= MAX_GAP_SEC}
            placed = {s["id"]: s["end"] for s in out if not s["outside"]}
            prev_end = next((found[t["id"]]["end"] if t["id"] in ok else placed[t["id"]]
                             for t in reversed(p.talks[:k]) if t["id"] in ok or t["id"] in placed), 0.0)
            next_start = next((found[t["id"]]["start"] for t in p.talks[k + 1:] if t["id"] in ok), total)
            if next_start - prev_end >= MIN_SEC:
                length = b - a
                a = min(max(a, prev_end), next_start - MIN_SEC)
                b = min(a + length, next_start)
            a, b = max(a, 0.0), min(b, total)
        out.append({"id": tk["id"], "title": tk["title"], "speaker": tk.get("speaker", ""),
                    "start": round(a, 1), "end": round(b, 1), "start_clock": p.clock(a), "end_clock": p.clock(b),
                    "provisional": True, "planned_clock": p.clock(planned[tk["id"]][0]), "shift": round(a - planned[tk["id"]][0], 1),
                    "outside": outside})
    return out
