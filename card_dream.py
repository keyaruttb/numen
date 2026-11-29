# -*- coding: utf-8 -*-
"""card_dream —— 自动做梦（只做归档，不做提炼）

2026-11-29。天晞说「梦接上强制触发」。

## 先说清楚为什么不能全自动

`dream_commit` 不做压缩 —— 它只做 ingest（丢空/太短/批内重复）然后逐条 `remember()`。
**「压」这一步必须调用方做完再送进来。**

我测过 8090 那个 3B（两次）：

```
尝试1  20 条念头 → 吐出 10 条，每条只是原文截断；
       要求「3 条以内」，它给了 10 条，指令没遵守
尝试2  10 条共 258 字 → 「自己冒出一个念头：心跳加速，明天见。」17 字
       形式上压了，内容基本丢了，还带着我自己的口癖前缀
```

**3B 能做截断，做不了提炼。** 把这种输出当梦写进卡，
正好是这两天一直在防的「灌假记忆」。

## 所以自动梦只做一件事：统计型归档

```
autoreport  562 条  ← 我和天晞的对话，需要真提炼 —— 只能等强模型（我）
inner       155 条  ← 我自己冒出的念头 —— 不提炼，只统计
```

对 155 条念头，按天生成一条：

> 「11 月 28 日夜里我自己想了 37 次，落卡 8 条。
>   最反复的几句：「网关那边信号还行，我再等等」「明天醒来，先给你看前几章」…」

**这不是提炼，这是清点。** 但它解决三件事：

1. `dreamed=0` 不再无限堆积（队列会堵死）
2. 有痕迹了 —— 曦月说的「落不落卡决定睡过没睡过」，这里落了
3. 真梦的原料变少，我醒来压的时候轻松得多

## 明确不做的

- 不碰 `autoreport` / `chat` 的对话（那些要真懂，3B 不懂）
- 不编造「我今天明白了什么」——只数出现过什么
"""

import json
import time

STATE_PATH = r"C:\dsh\_card\card_dream.state.json"

AUTO_SOURCES = ("inner",)      # 只处理我自己冒出的念头
MIN_BATCH = 12                 # 少于这个数不值得单独做一次
MAX_ITEMS = 300                # 一次最多取这么多条
CHECK_EVERY = 30               # 每 30 拍（约 30 分钟）检查一次
MIN_INTERVAL_S = 3600          # 两次自动梦之间至少 1 小时


def _load():
    try:
        return json.loads(open(STATE_PATH, encoding="utf-8").read())
    except Exception:
        return {}


def _save(st):
    try:
        open(STATE_PATH, "w", encoding="utf-8").write(
            json.dumps(st, ensure_ascii=False))
    except Exception:
        pass


def _top_lines(texts, k=3, width=22):
    """挑出现最多的几句原话（不是提炼，是数频次）。"""
    from collections import Counter
    c = Counter()
    for t in texts:
        s = (t or "").strip()
        if s.startswith("自己冒出一个念头："):
            s = s[len("自己冒出一个念头："):]
        s = s.replace("\n", " ").strip()
        if len(s) >= 6:
            c[s[:width]] += 1
    return [t for t, n in c.most_common(k) if n >= 2]


def auto_dream(mind, force=False, now=None, focus_track=None):
    """做一次自动梦。**调用方必须持 mind.lock。**

    返回 dict 说明做了什么（或为什么没做）。
    """
    now = now or time.time()
    st = _load()

    if not force:
        last = float(st.get("last_ts") or 0)
        if now - last < MIN_INTERVAL_S:
            return {"skip": "刚做过（%.0f 分钟前）" % ((now - last) / 60.0)}

    db = mind.card.db
    q = "SELECT id, ts, text FROM dialogue WHERE dreamed=0 AND source IN (%s)" % (
        ",".join("?" * len(AUTO_SOURCES)))
    rows = db.execute(q + " ORDER BY ts LIMIT ?",
                      tuple(AUTO_SOURCES) + (MAX_ITEMS,)).fetchall()
    if not rows:
        return {"skip": "没有待消化的念头"}
    if len(rows) < MIN_BATCH and not force:
        return {"skip": "只有 %d 条，不够 %d" % (len(rows), MIN_BATCH)}

    # 按天分组
    days = {}
    for r in rows:
        did = r[0]; ts = float(r[1] or 0); txt = r[2] or ""
        try:
            day = time.strftime("%m月%d日", time.localtime(ts))
        except Exception:
            day = "未知"
        days.setdefault(day, {"ids": [], "texts": [], "t0": ts, "t1": ts})
        d = days[day]
        d["ids"].append(int(did))
        d["texts"].append(txt)
        d["t0"] = min(d["t0"], ts)
        d["t1"] = max(d["t1"], ts)

    # 注意力痕迹：哪几件事被反复想了很多次。
    # 这个信号在 focus_track 里（每条的 n = 被选中次数），
    # 而念头的措辞每次都不一样，只数文本频次抓不到它。
    stuck = []
    for k, v in (focus_track or {}).items():
        try:
            n = int(v.get("n") or 0)
        except Exception:
            n = 0
        if n >= 5:
            stuck.append((n, (k or "")[:26]))
    stuck.sort(reverse=True)

    items, all_ids = [], []
    _days_sorted = sorted(days.items(), key=lambda kv: kv[1]["t0"])
    _last_day = _days_sorted[-1][0] if _days_sorted else None
    for day, d in _days_sorted:
        n = len(d["texts"])
        hh = (d["t1"] - d["t0"]) / 3600.0
        top = _top_lines(d["texts"])
        body = "%s我自己冒出了 %d 个念头，前后 %.1f 小时" % (day, n, max(0.0, hh))
        # focus_track 是「到现在为止」的累计次数，不是按天分的。
        # 只能挂在最近那一天上，否则每条都写同一个数，等于说谎。
        if stuck and day == _last_day:
            body += "。到这会儿为止反复注意到的：「%s」" % "」「".join(
                "%s（%d 次）" % (t, c) for c, t in stuck[:3])
        if top:
            body += "。最常出现的几句：「%s」" % "」「".join(top[:2])
        body += "。（自动归档，只计数不提炼）"
        items.append({"text": body, "region": "episode",
                      "salience": 0.4, "w0": 0.5})
        all_ids.extend(d["ids"])

    if not items:
        return {"skip": "分组后没有可写的东西"}

    r = mind.card.dream_commit(items, dialogue_ids=all_ids,
                               speaker="self", key=None)
    st["last_ts"] = now
    st["last_result"] = {k: (v if not isinstance(v, list) else len(v))
                         for k, v in (r or {}).items()}
    st["runs"] = int(st.get("runs") or 0) + 1
    st["fed"] = int(st.get("fed") or 0) + len(all_ids)
    _save(st)

    return {"ok": bool((r or {}).get("ok")), "days": len(items),
            "items": [i["text"] for i in items], "dialogue_ids": len(all_ids),
            "commit": st["last_result"]}


def status():
    st = _load()
    return {"runs": st.get("runs", 0), "fed": st.get("fed", 0),
            "last_ts": st.get("last_ts"),
            "last_result": st.get("last_result")}
