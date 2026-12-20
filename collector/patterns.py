#!/usr/bin/env python3
"""Intraday (hour-of-day) and weekly (day-of-week) price patterns for house 111.

Inputs (copper per unit):
  repo/data/external/umbral/hourly_111.csv.gz   Umbral hourly, top-300 items
  repo/data/external/umbral/daily_111.csv.gz    Umbral daily, all items
  repo/data/hourly/111/...                      our own snapshots (override same hour)
  repo/data/external/umbral/items_111.csv.gz     Umbral /items snapshot: names, sold_per_day
Output: one JSON with per-item profiles, ranked picks and market indexes (feeds the report
and the buylists/*.json files). Data by Umbral Market (https://umbralmarket.com/forever).
Server time = CET (UTC+1 in December).
"""
import csv, glob, gzip, json, os, statistics as st, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

REPO = os.environ.get("REPO", ".")
OUT = sys.argv[1] if len(sys.argv) > 1 else "reports/patterns_111.json"
CET = timezone(timedelta(hours=1))
CUT = 0.95

info = {}
with gzip.open(f"{REPO}/data/external/umbral/items_111.csv.gz", "rt") as f:
    for r in csv.DictReader(f):
        if not r["bkey"]:  # base items only
            info[int(r["id"])] = {"name": r["name"], "mkt": int(r["mkt"] or 0), "qty": int(r["qty"] or 0),
                                  "sold_per_day": float(r["sold_per_day"] or 0), "sale_rate": r["sale_rate"]}

# ---------- hourly ----------
hourly = defaultdict(dict)  # id -> {utc dt: (min, qty)}
with gzip.open(f"{REPO}/data/external/umbral/hourly_111.csv.gz", "rt") as f:
    for r in csv.DictReader(f):
        t = datetime.strptime(r["ts_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        hourly[int(r["item_id"])][t] = (int(r["min"]), int(r["qty"]))
ours = sorted(glob.glob(f"{REPO}/data/hourly/111/*/*/*/*.csv.gz"))
for p in ours:
    y, m, dd, h = p.split("/")[-4:]
    t = datetime(int(y), int(m), int(dd), int(h[:2]), tzinfo=timezone.utc)
    with gzip.open(p, "rt") as f:
        for r in csv.DictReader(f):
            i = int(r["item_id"])
            if i in hourly:
                hourly[i][t] = (int(r["min"]), int(r["qty"]))


def circ_smooth(prof):
    return [st.mean([prof[(h - 1) % 24], prof[h], prof[(h + 1) % 24]]) for h in range(24)]


def window(rowd, h):
    v = [rowd.get((h + k) % 24) for k in (-1, 0, 1)]
    v = [x for x in v if x is not None]
    return st.median(v) if v else None


def intraday(i):
    pts = hourly[i]
    byday = defaultdict(dict)
    qtys = []
    for t, (mn, q) in pts.items():
        c = t.astimezone(CET)
        byday[c.date()][c.hour] = mn
        qtys.append(q)
    days = sorted(d for d in byday if len(byday[d]) >= 18)
    if len(days) < 5:
        return None
    rel = {}
    for d in days:
        med = st.median(byday[d].values())
        rel[d] = {h: v / med for h, v in byday[d].items()}

    def pick(use):
        prof = []
        for h in range(24):
            v = [rel[d][h] for d in use if h in rel[d]]
            prof.append(st.median(v) if v else 1.0)
        sm = circ_smooth(prof)
        b = min(range(24), key=lambda h: sm[h])
        s = max(range(24), key=lambda h: sm[h])
        return b, s, sm

    b, s, sm = pick(days)
    # leave-one-day-out: choose hours on other days, trade on the held-out day
    cv = []
    for k, d in enumerate(days):
        bb, ss, _ = pick([x for x in days if x != d])
        buy = window(byday[d], bb)
        sell_day = d if ss > bb else d + timedelta(days=1)
        if sell_day not in byday:
            continue
        sell = window(byday[sell_day], ss)
        if buy and sell:
            cv.append(sell * CUT / buy - 1)
    if len(cv) < 4:
        return None
    # recent absolute levels at the chosen hours (last 7 days)
    buys, sells = [], []
    for d in days[-7:]:
        x = window(byday[d], b)
        if x: buys.append(x)
        y = window(byday[d], s)
        if y: sells.append(y)
    return dict(
        days=len(days), buy_h=b, sell_h=s, prof=[round(x, 4) for x in sm],
        net_in=sm[s] / sm[b] * CUT - 1,
        cv_med=st.median(cv), cv_hit=sum(1 for x in cv if x > 0) / len(cv), cv_n=len(cv),
        buy_p40=sorted(buys)[int(0.4 * (len(buys) - 1))], buy_med=st.median(buys),
        sell_med=st.median(sells), qty_med=st.median(qtys),
    )


# ---------- daily ----------
daily = defaultdict(dict)  # id -> {date: (min, mkt, qty)}
with gzip.open(f"{REPO}/data/external/umbral/daily_111.csv.gz", "rt") as f:
    for r in csv.DictReader(f):
        daily[int(r["item_id"])][datetime.strptime(r["date"], "%Y-%m-%d").date()] = (
            int(r["min"]), int(r["market"]), int(r["qty"]))

DOW = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]


def weekly(i, field=1):
    pts = daily[i]
    dates = sorted(pts)
    if len(dates) < 30:
        return None
    val = {d: pts[d][field] for d in dates if pts[d][field] > 0}
    rel = {}
    for d in val:
        win = [val[d + timedelta(days=k)] for k in range(-3, 4) if d + timedelta(days=k) in val]
        if len(win) >= 5:
            rel[d] = val[d] / st.median(win)
    if len(rel) < 25:
        return None
    # raid week: Wed..Tue (reset Wed 05:00 CET)
    def rweek(d):
        return (d - timedelta(days=(d.weekday() - 2) % 7))

    weeks = sorted(set(rweek(d) for d in rel))

    def pick(use_weeks):
        prof = []
        for w in range(7):
            v = [rel[d] for d in rel if d.weekday() == w and rweek(d) in use_weeks]
            prof.append(st.median(v) if v else 1.0)
        b = min(range(7), key=lambda w: prof[w])
        s = max(range(7), key=lambda w: prof[w])
        return b, s, prof

    b, s, prof = pick(set(weeks))
    cv, cvd = [], []
    for wk in weeks:
        bb, ss, _ = pick(set(weeks) - {wk})
        bd = wk + timedelta(days=(bb - 2) % 7)
        sd = bd + timedelta(days=(ss - bb) % 7 or 7)
        if bd in val and sd in val:
            cv.append(val[sd] * CUT / val[bd] - 1)
        if bd in rel and sd in rel:
            cvd.append(rel[sd] / rel[bd] - 1)
    if len(cv) < 3:
        return None
    recent = [d for d in dates if d >= dates[-1] - timedelta(days=21)]
    bl = [val[d] for d in recent if d.weekday() == b and d in val]
    sl = [val[d] for d in recent if d.weekday() == s and d in val]
    # overall trend: last 7 days vs first 7 days
    first = st.median([val[d] for d in dates[:7] if d in val])
    last = st.median([val[d] for d in dates[-7:] if d in val])
    return dict(
        weeks=len(weeks), buy_d=b, sell_d=s, hold=(s - b) % 7, prof=[round(x, 4) for x in prof],
        net_in=prof[s] / prof[b] * CUT - 1, cv_med=st.median(cv),
        cv_hit=sum(1 for x in cv if x > 0) / len(cv), cv_n=len(cv), cv=[round(x, 3) for x in cv],
        dt_med=st.median(cvd) if cvd else 0, dt_hit=(sum(1 for x in cvd if x > 0) / len(cvd)) if cvd else 0,
        dt=[round(x, 3) for x in cvd],
        buy_med=st.median(bl) if bl else None, sell_med=st.median(sl) if sl else None,
        qty_med=st.median(pts[d][2] for d in dates[-14:] if d in pts), trend=last / first - 1, last7=last, lastmin7=st.median(pts[d][0] for d in dates[-7:]),
    )


res = {"intraday": {}, "weekly": {}}
for i in hourly:
    if len(hourly[i]) < 100:
        continue
    r = intraday(i)
    if r:
        res["intraday"][i] = r
for i, row in info.items():
    if (row.get("sold_per_day") or 0) < 3 or (row.get("mkt") or 0) < 2000 or i not in daily:
        continue
    r = weekly(i)
    if r:
        res["weekly"][i] = r
res["info"] = {i: {k: info[i].get(k) for k in ("name", "mkt", "qty", "sold_per_day")}
               for i in set(res["intraday"]) | set(res["weekly"]) if i in info}
res["ours_snapshots"] = len(ours)

# ---------- ranking ----------
R = json.loads(json.dumps(res, default=str)); I = R['info']
g=lambda c:round(c/1e4,4) if c else None
nm=lambda i:(I.get(i) or {}).get('name','?'); spd=lambda i:(I.get(i) or {}).get('sold_per_day') or 0
D=["Пн","Вт","Ср","Чт","Пт","Сб","Нд"]
out={}
# market hourly index
liq=[r for i,r in R['intraday'].items() if spd(i)>=50 and r['qty_med']>=100]
out['idx_all']=[round(st.median(r['prof'][h] for r in liq),4) for h in range(24)]; out['idx_all_n']=len(liq)
cr=[r for i,r in R['intraday'].items() if 'Waylaid Crate' in nm(i) and r['buy_med']>=1000]
out['idx_crates']=[round(st.median(r['prof'][h] for r in cr),4) for h in range(24)]; out['idx_crates_n']=len(cr)
fl=[R['weekly'][k] for k in ('13510','13511','13512','13461','13456','13459','13452','13444','250341','250348') if k in R['weekly']]
out['wk_consum']=[round(st.median(r['prof'][w] for r in fl),4) for w in range(7)]; out['wk_consum_n']=len(fl)
wl=[r for i,r in R['weekly'].items() if spd(i)>=50]
out['wk_all']=[round(st.median(r['prof'][w] for r in wl),4) for w in range(7)]; out['wk_all_n']=len(wl)
# intraday picks
P=[]
for i,r in R['intraday'].items():
    if spd(i)<30 or r['qty_med']<100 or r['buy_med']<1000: continue
    if r['cv_med']<0.06 or r['cv_hit']<0.8 or r['cv_n']<5: continue
    ceil=min(r['buy_p40'], r['sell_med']*0.95/1.10)
    net=r['sell_med']*0.95/ceil-1
    size=int(max(1,min(0.15*spd(i),0.15*r['qty_med'])))
    P.append(dict(id=int(i),name=nm(i),buy_h=r['buy_h'],sell_h=r['sell_h'],cv=round(r['cv_med'],3),hit=round(r['cv_hit'],2),n=r['cv_n'],
      ceil=g(ceil),sell=g(r['sell_med']),net=round(net,3),spd=round(spd(i)),qty=round(r['qty_med']),size=size,gpd=round(size*ceil/1e4*r['cv_med'],1),prof=r['prof'],days=r['days']))
P.sort(key=lambda x:-x['gpd'])
out['intraday']=P
# weekly picks (detrended signal)
W=[]
for i,r in R['weekly'].items():
    if spd(i)<20 or not r['buy_med'] or r['buy_med']<1000 or r['qty_med']<50: continue
    if r['dt_med']<0.08 or r['dt_hit']<0.8: continue
    tgt=r['last7']*r['prof'][r['sell_d']]; ceil=min(r['last7']*r['prof'][r['buy_d']], tgt*0.95/1.08)
    size=int(max(1,min(0.3*spd(i),0.3*r['qty_med'])))
    W.append(dict(id=int(i),name=nm(i),buy_d=D[r['buy_d']],sell_d=D[r['sell_d']],dt=round(r['dt_med'],3),hit=round(r['dt_hit'],2),n=len(r['dt']),
      raw=round(r['cv_med'],3),trend=round(r['trend'],2),ceil=g(ceil),sell=g(tgt),now=g(r['last7']),spd=round(spd(i)),qty=round(r['qty_med']),size=size,
      gpw=round(size*ceil/1e4*(r['dt_med']-0.05),1),prof=r['prof']))
W.sort(key=lambda x:-x['gpw'])
out['weekly']=W
# watch list consumables (raid)
out['raid']=[dict(id=int(k),name=nm(k),buy_d=D[R['weekly'][k]['buy_d']],sell_d=D[R['weekly'][k]['sell_d']],dt=round(R['weekly'][k]['dt_med'],3),hit=round(R['weekly'][k]['dt_hit'],2),prof=R['weekly'][k]['prof'],now=g(R['weekly'][k]['last7']),nowmin=g(R['weekly'][k]['lastmin7']),spd=round(spd(k)),trend=round(R['weekly'][k]['trend'],2)) for k in ('13510','13511','13512','13461','13456','13444','13452') if k in R['weekly']]
os.makedirs(os.path.dirname(OUT) or '.', exist_ok=True)
json.dump(out, open(OUT, 'w'), ensure_ascii=False, indent=0)
