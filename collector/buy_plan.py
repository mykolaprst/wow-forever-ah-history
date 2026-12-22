#!/usr/bin/env python3
"""Buy-list text for the AuctionPlan addon, priced against our price history.

Every item gets a B record (ceiling, want). S/T sell records appear only for items with
a "sell" block, and for "sell_only" items that are already in the bags. The addon itself only buys
units at or under the ceiling, one key press per purchase, within the limit you
type in its tab.

Usage:
  python3 collector/buy_plan.py buylists/sample.json            # plan text + table
  python3 collector/buy_plan.py buylists/sample.json --out plans/sample.txt

List file (JSON):
  {
    "lookback_days": 7,        # history window
    "percentile": 20,          # ceiling = this percentile of hourly min prices
    "item_share": 25,          # optional: one item may spend at most N % of the limit
    "items": [
      {"id": 13512, "want": 5},                   # ceiling from history
      {"id": 248708, "want": 20, "max_gold": 1.1} # ceiling also capped by hand
    ]
  }

Long-term buys (AuctionPlan 1.12.0 or newer; an older addon ignores them):
  {"id": 13512, "want": 10, "hold": [{"units": 6, "days": 14, "target_gold": 24},
                                     {"units": 4, "after": "2027-01-06", "target_gold": 26}]}
  The first units bought go to these portions in order and are not posted before the date (Kyiv
  midnight), nor under the target price; what is over "units" is for sale at once.
  "holding": [{"id": 13512, "units": 6, "after": "2027-01-06", "target_gold": 24, "cost_gold": 18}]
  at the top level sets what is already held of an item, replacing what the addon had for it
  (units 0: nothing is held any more). Leave items out to keep them as they are in the addon.

Wire format (AuctionPlan Core.lua, decode_plan):
  AP1P;<ts>;<char hex or ->;<money cap or ->;<cut bp>;[Q,<share>;]I,<id>,<src>;B,<ceiling>,<want>;...;#<adler32>
  ts is unix seconds: the addon stops buying 6 h after it, so make the plan right before use.
Prices are copper per unit. History: data/hourly/<house>/ (ours) and
data/external/umbral/hourly_<house>.csv.gz (Data by Umbral Market).
"""
import argparse
import csv
import glob
import gzip
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DATA = os.environ.get("DATA_DIR", "data")
SOURCE = "hist"     # the plan's per-item source word: [a-z0-9]{1,8}
CUT_BP = 500        # auction house cut, basis points (5 %); unused for buying


def adler32(s):
    a, b = 1, 0
    for c in s.encode("utf-8"):
        a = (a + c) % 65521
        b = (b + a) % 65521
    return f"{b:04x}{a:04x}"


ACK_FILE = os.environ.get("ACK_FILE", "ack.txt")


def ack_record():
    """K record from ack.txt ("<epoch> <last seq>" of the last report taken): the addon then
    stops reporting those journal entries and drops them a week later. Every plan must carry
    it, or the entries come back."""
    try:
        with open(ACK_FILE) as f:
            epoch, seq = f.read().split()[:2]
    except (OSError, ValueError):
        return None
    return f"K,{epoch},{int(seq)},-"


def char_hex(name):
    return name.encode("utf-8").hex() if name else "-"


def load_history(house, ids, since):
    """item id -> {hour datetime: min copper}; ours wins over Umbral for the same hour."""
    hist = {i: {} for i in ids}
    upath = os.path.join(DATA, "external", "umbral", f"hourly_{house}.csv.gz")
    if os.path.exists(upath):
        with gzip.open(upath, "rt") as f:
            for r in csv.DictReader(f):
                i = int(r["item_id"])
                if i in hist:
                    t = datetime.strptime(r["ts_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    if t >= since:
                        hist[i][t] = int(r["min"])
    for path in sorted(glob.glob(os.path.join(DATA, "hourly", str(house), "*", "*", "*", "*.csv.gz"))):
        y, m, d, h = path.split(os.sep)[-4:]
        t = datetime(int(y), int(m), int(d), int(h[:2]), tzinfo=timezone.utc)
        if t < since:
            continue
        with gzip.open(path, "rt") as f:
            for r in csv.DictReader(f):
                i = int(r["item_id"])
                if i in hist:
                    hist[i][t] = int(r["min"])
    return hist


def load_daily(house, ids, since):
    """Fallback for items outside Umbral's hourly top list: daily min prices."""
    out = {i: [] for i in ids}
    path = os.path.join(DATA, "external", "umbral", f"daily_{house}.csv.gz")
    if not os.path.exists(path):
        return out
    day0 = since.date().isoformat()
    with gzip.open(path, "rt") as f:
        for r in csv.DictReader(f):
            i = int(r["item_id"])
            if i in out and r["date"] >= day0:
                out[i].append(int(r["min"]))
    return out


def latest(house):
    paths = sorted(glob.glob(os.path.join(DATA, "hourly", str(house), "*", "*", "*", "*.csv.gz")))
    if not paths:
        return {}, None
    with gzip.open(paths[-1], "rt") as f:
        rows = {int(r["item_id"]): r for r in csv.DictReader(f)}
    return rows, "/".join(paths[-1].split(os.sep)[-4:])[:-7]


def percentile(vals, p):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def gold(c):
    if c is None:
        return "-"
    return f"{c / 10000:.4f}".rstrip("0").rstrip(".") + "g"


def sell_records(x):
    """S/T records for an item with a "sell" block (prices in copper, set by hand):
    {"lot": 1, "qty": 5, "cost": 5859, "floor": 6169, "mid": 7090, "hi": 7790}.
    The addon never posts more than the bags hold. See sell_plan.py for the format."""
    s = x.get("sell")
    if not s:
        return []
    lot, cost = int(s.get("lot") or min(int(s["qty"]), 10)), s.get("cost")
    recs = [f"S,{lot},{int(s['qty'])},{'-' if cost is None else int(cost)},1,{max(lot * 4, 10)}",
            f"T,mid,{s['mid']},-,{s['floor']},{s['hi']}"]
    if int(s.get("steps", 1)) == 2:  # one price per item unless asked otherwise
        recs.append(f"T,hi,{s['hi']},30,{s['floor']},{int(s['hi'] * 1.1)}")
    return recs


def hold_record(mode, h, now, cost=None):
    """H,b|h,units,after,target,cost|-: b = units this plan buys, h = units already held."""
    if h.get("after"):
        after = int(datetime.strptime(h["after"], "%Y-%m-%d")
                    .replace(tzinfo=ZoneInfo("Europe/Kyiv")).timestamp())
    elif h.get("days") is not None:
        after = now + int(h["days"]) * 86400
    elif int(h["units"]) == 0:
        after = now
    else:
        raise ValueError(f"hold without days or after: {h}")
    target = int(round(float(h.get("target_gold", 0.0001)) * 10000))
    if int(h["units"]) > 0 and "target_gold" not in h:
        raise ValueError(f"hold without target_gold: {h}")
    return f"H,{mode},{int(h['units'])},{after},{target},{'-' if cost is None else cost}"


def holding_records(cfg, now):
    out = {}
    for h in cfg.get("holding", []):
        c = h.get("cost_gold")
        out.setdefault(int(h["id"]), []).append(
            hold_record("h", h, now, None if c is None else int(round(float(c) * 10000))))
    return out


def build(cfg, house, char=None, now=None):
    now = now or int(time.time())
    days = int(cfg.get("lookback_days", 7))
    pct = float(cfg.get("percentile", 20))
    since = datetime.fromtimestamp(now, timezone.utc) - timedelta(days=days)
    items = cfg["items"]
    ids = [int(x["id"]) for x in items]
    hist = load_history(house, ids, since)
    daily = load_daily(house, ids, since)
    cur, cur_hour = latest(house)
    try:
        with open(os.path.join(DATA, "items.json")) as f:
            names = json.load(f)
    except OSError:
        names = {}

    recs = ["AP1P", str(now), char_hex(char), "-", str(CUT_BP)]
    k = ack_record()
    if k:
        recs.append(k)
    share = cfg.get("item_share")
    if share:
        recs.append(f"Q,{int(share)}")
    table = []
    holding = holding_records(cfg, now)
    for x in items:
        i, want = int(x["id"]), int(x["want"])
        pts = list(hist[i].values())
        basis = f"{len(pts)} год"
        if len(pts) < 24 and daily[i]:
            pts, basis = daily[i], f"{len(daily[i])} дн"
        ceil = percentile(pts, pct)
        if x.get("max_gold") is not None:
            cap = int(round(float(x["max_gold"]) * 10000))
            ceil = cap if ceil is None else min(ceil, cap)
        name = x.get("name") or names.get(str(i)) or f"#{i}"
        c = cur.get(i)
        cmin = int(c["min"]) if c else None
        row = {"id": i, "name": name, "want": want, "basis": basis,
               "ceiling": None if ceil is None else max(1, int(ceil)),
               "median": percentile(pts, 50), "now": cmin}
        table.append(row)
        if row["ceiling"] is None:
            continue  # no history: left out rather than guessed
        recs.append(f"I,{i},{SOURCE}")
        recs.append(f"B,{row['ceiling']},{want}")
        recs += sell_records(x)
        recs += holding.pop(i, [])
        for h in x.get("hold", []):
            rec = hold_record("b", h, now)
            if int(rec.split(",")[4]) * (10000 - CUT_BP) < row["ceiling"] * 10000:
                raise ValueError(f"{name}: the target after the cut is under the ceiling")
            recs.append(rec)
    bought = {r["id"] for r in table if r["ceiling"] is not None}
    for x in cfg.get("sell_only", []):
        if int(x["id"]) not in bought:
            recs.append(f"I,{int(x['id'])},{SOURCE}")
            recs += sell_records(x)
            recs += holding.pop(int(x["id"]), [])
    for i, hs in holding.items():
        recs += [f"I,{i},{SOURCE}"] + hs
    body = ";".join(recs)
    return body + ";#" + adler32(body), table, cur_hour


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("list")
    ap.add_argument("--house", default=os.environ.get("HOUSE", "111"))
    ap.add_argument("--char", help="Name-Realm: the addon warns when another character pastes it")
    ap.add_argument("--out", help="write the plan text (and a .md table next to it)")
    a = ap.parse_args()
    with open(a.list) as f:
        cfg = json.load(f)
    plan, table, cur_hour = build(cfg, a.house, a.char)

    lines = [f"Ціни: дім {a.house}, останній знімок {cur_hour} UTC; стеля = P{cfg.get('percentile', 20)} "
             f"мінімальної ціни за {cfg.get('lookback_days', 7)} дн. Data by Umbral Market + власні знімки.",
             "", "| Предмет | Скільки | Стеля | Медіана | Зараз мін | Купиться зараз? |",
             "|---|---:|---:|---:|---:|---|"]
    total = 0
    for r in table:
        ok = r["now"] is not None and r["ceiling"] is not None and r["now"] <= r["ceiling"]
        lines.append(f"| {r['name']} | {r['want']} | {gold(r['ceiling'])} | {gold(r['median'] and int(r['median']))} "
                     f"| {gold(r['now'])} | {'так' if ok else 'ні, чекати'} |")
        if r["ceiling"]:
            total += r["ceiling"] * r["want"]
    lines += ["", f"Найбільше, що піде, якщо все купиться по стелі: {gold(total)}"]
    report = "\n".join(lines)

    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            f.write(plan + "\n")
        with open(os.path.splitext(a.out)[0] + ".md", "w") as f:
            f.write(report + "\n\n```\n" + plan + "\n```\n")
    print(report)
    print()
    print(plan)


if __name__ == "__main__":
    sys.exit(main())
