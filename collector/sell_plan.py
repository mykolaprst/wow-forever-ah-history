#!/usr/bin/env python3
"""Sell-plan text for the AuctionPlan addon: what you hold, posted in price steps.

Usage:
  python3 collector/sell_plan.py holdings.json [--out plans/sell.txt]

Holdings file (JSON):
  {"items": [{"id": 248822, "qty": 11, "cost": 8400, "lot": 3}, ...]}
  qty: units to post (the addon never posts more than the bags hold),
  cost: what one unit cost you, copper (the floor never goes under its no-loss price);
        leave it out for farmed goods (floor = 90 % of the 48-hour P30),
  lot: units per auction (default: all of them, up to 10 in one lot),
  steps: 1 (default) = one price per item, 2 = split 70/30 between mid and hi,
  mid, hi: optional step prices set by hand, copper (they replace the ones below).

Mykola wants the spread across items, not across prices of one item (22.12.2026), so an
item gets one step (mid) unless the file says "steps": 2. The steps (T records):
  mid: the higher of the 48-hour P70 of hourly min prices and 5 % over no-loss,
       ceiling at the hi price; most lots go here
  hi:  the 48-hour P90 (at least 10 % over mid), 30 % of the lots
Only the last 48 hours set prices: the 17.12 patch halved herb prices, so older weeks mislead.
The addon spreads a step's lots ±1 % around its price and moves them 1c under a wall
(a price level with wall_units units) within 3 %, never under the floor.
Wire format: S,lot_size,max_units,held_avg_cost,deposit_per_unit,wall_units and
T,tag,price,weight|-,floor,ceiling (Core.lua decode_plan; the first step's weight is "-").
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from buy_plan import CUT_BP, ack_record, adler32, char_hex, gold, latest, load_history, percentile  # noqa: E402

DEPOSIT = 1  # copper per unit since the 17 Nov change


def no_loss(cost, cut_bp=CUT_BP, deposit=DEPOSIT):
    keep = 10000 - cut_bp
    p = max(0, ((cost + deposit) * 10000 + keep - 1) // keep)
    while (p * keep) // 10000 - deposit < cost:
        p += 1
    while p > 0 and ((p - 1) * keep) // 10000 - deposit >= cost:
        p -= 1
    return p


def build(cfg, house, char=None, now=None):
    now = now or int(time.time())
    t = datetime.fromtimestamp(now, timezone.utc)
    items = cfg["items"]
    ids = [int(x["id"]) for x in items]
    week = load_history(house, ids, t - timedelta(days=7))
    two = {i: {k: v for k, v in week[i].items() if k >= t - timedelta(hours=48)} for i in ids}
    cur, cur_hour = latest(house)
    try:
        with open(os.path.join(os.environ.get("DATA_DIR", "data"), "items.json")) as f:
            names = json.load(f)
    except OSError:
        names = {}

    recs = ["AP1P", str(now), char_hex(char), "-", str(CUT_BP)]
    k = ack_record()
    if k:
        recs.append(k)
    table = []
    for x in items:
        i, qty, lot = int(x["id"]), int(x["qty"]), int(x.get("lot") or min(int(x["qty"]), 10))
        cost = x.get("cost")
        vals = list(two[i].values())
        if not vals:
            continue  # no recent prices: not posted rather than guessed
        # farmed (no cost): never under 90 % of the 48-hour P30
        floor = no_loss(int(cost)) if cost is not None else int(0.9 * percentile(vals, 30))
        p70 = percentile(vals, 70)
        p90 = percentile(list(two[i].values()), 90) or p70
        c = cur.get(i)
        now_min = int(c["min"]) if c else None
        mid = int(max(p70, floor * 1.05))
        if now_min and now_min - 1 > mid:
            mid = now_min - 1  # the market is above its 48-hour level: just under it
        hi = int(max(p90, mid * 1.10))
        if x.get("mid"):  # prices set by hand win, never under no-loss
            mid = max(int(x["mid"]), floor)
            hi = max(int(x.get("hi", mid * 1.10)), mid)
        wall = max(lot * 4, 10)
        recs += [f"I,{i},hist",
                 f"S,{lot},{qty},{cost if cost is not None else '-'},{DEPOSIT},{wall}",
                 f"T,mid,{mid},-,{floor},{hi}"]
        two_steps = int(x.get("steps", cfg.get("steps", 1))) == 2
        if two_steps:
            recs.append(f"T,hi,{hi},30,{floor},{int(hi * 1.1)}")
        table.append({"name": names.get(str(i)) or f"#{i}", "qty": qty, "cost": cost,
                      "floor": floor, "mid": mid, "hi": hi if two_steps else None,
                      "now": int(c["min"]) if c else None})
    body = ";".join(recs)
    return body + ";#" + adler32(body), table, cur_hour


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("holdings")
    ap.add_argument("--house", default=os.environ.get("HOUSE", "111"))
    ap.add_argument("--char")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.holdings) as f:
        cfg = json.load(f)
    plan, table, cur_hour = build(cfg, a.house, a.char)
    lines = [f"Ціни: дім {a.house}, знімок {cur_hour} UTC.", "",
             "| Предмет | Штук | Купив по | Не нижче | Ціна | Висока (30%) | Зараз мін |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    gross = 0
    for r in table:
        lines.append(f"| {r['name']} | {r['qty']} | {gold(r['cost']) if r['cost'] is not None else 'фарм'} | {gold(r['floor'])} | {gold(r['mid'])} "
                     f"| {gold(r['hi'])} | {gold(r['now'])} |")
        gross += r["qty"] * (r["mid"] if r["hi"] is None else 0.7 * r["mid"] + 0.3 * r["hi"])
    lines += ["", f"Якщо все продасться за планом: ~{gold(int(gross * (10000 - CUT_BP) / 10000))} після комісії."]
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            f.write(plan + "\n")
    print("\n".join(lines))
    print()
    print(plan)


if __name__ == "__main__":
    sys.exit(main())
