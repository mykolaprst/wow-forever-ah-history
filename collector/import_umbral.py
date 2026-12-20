"""One-off backfill of Forever AH price history from Umbral Market.

Source: https://umbralmarket.com/forever (free public API, terms at
https://umbralmarket.com/forever/developers#terms). Data by Umbral Market.

Writes to data/external/umbral/ only; never touches our own data/hourly files.
  houses_eu.json              raw /houses answer (to confirm house ids)
  raw/history_<house>.json.gz raw /history answer (daily, all items, up to 90 days)
  daily_<house>.csv.gz        date,item_id,min,market,median,qty
  hourly_<house>.csv.gz       ts_utc,item_id,min,market,median,qty  (top N items, last 7 days)
"""
import csv, glob, gzip, json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

BASE = "https://umbralmarket.com/api/forever/v1"
REGION = os.environ.get("REGION", "eu")
HOUSE = int(os.environ.get("HOUSE", "111"))
TOP_N = int(os.environ.get("TOP_N", "300"))
OUT = "data/external/umbral"
UA = "wow-forever-ah-history/1.0 (personal price archive)"


def get(path):
    for attempt in range(5):
        req = urllib.request.Request(BASE + path, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < 4:
                time.sleep(int(e.headers.get("Retry-After", "10")))
                continue
            raise


def iso_day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def iso_hour(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_csv_gz(path, header, rows):
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def top_items(n):
    files = sorted(glob.glob(f"data/hourly/{HOUSE}/*/*/*/*.csv.gz"))
    if not files:
        return []
    with gzip.open(files[-1], "rt") as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lambda r: int(r["auctions"]), reverse=True)
    return [int(r["item_id"]) for r in rows[:n]]


def main():
    os.makedirs(f"{OUT}/raw", exist_ok=True)

    houses = get(f"/houses?region={REGION}")
    with open(f"{OUT}/houses_{REGION}.json", "w") as f:
        json.dump(houses, f, indent=1)
    found = [s for s in houses.get("sets", []) if HOUSE in (s.get("houses") or {}).values()]
    print("house", HOUSE, "->", [(s.get("ruleset"), s.get("houses")) for s in found])

    hist = get(f"/history?region={REGION}&house={HOUSE}")
    with gzip.open(f"{OUT}/raw/history_{HOUSE}.json.gz", "wt") as f:
        json.dump(hist, f)
    days = hist["days"]
    fields = hist.get("fields", ["minp", "mkt", "med", "qty"])
    idx = [fields.index(k) for k in ("minp", "mkt", "med", "qty")]
    rows = []
    for item_id, series in hist["items"].items():
        for d, v in zip(days, series):
            if v is None:
                continue
            rows.append([iso_day(d), int(item_id)] + [v[i] for i in idx])
    rows.sort()
    write_csv_gz(f"{OUT}/daily_{HOUSE}.csv.gz", ["date", "item_id", "min", "market", "median", "qty"], rows)
    print(f"daily: {len(hist['items'])} items, {len(days)} days "
          f"({iso_day(days[0])}..{iso_day(days[-1])}), {len(rows)} rows")

    items = top_items(TOP_N)
    hrows, failed = [], 0
    for n, item_id in enumerate(items, 1):
        try:
            h = get(f"/history/{item_id}?region={REGION}&house={HOUSE}&period=7d")
        except Exception as e:
            failed += 1
            print("skip", item_id, e)
            continue
        hf = h.get("fields", ["ts", "minp", "mkt", "med", "qty"])
        hi = [hf.index(k) for k in ("ts", "minp", "mkt", "med", "qty")]
        for p in h.get("points", []):
            hrows.append([iso_hour(p[hi[0]]), item_id] + [p[i] for i in hi[1:]])
        time.sleep(1.0)  # stay far below their 200/min limit
        if n % 50 == 0:
            print(f"hourly: {n}/{len(items)}")
    hrows.sort()
    write_csv_gz(f"{OUT}/hourly_{HOUSE}.csv.gz", ["ts_utc", "item_id", "min", "market", "median", "qty"], hrows)
    print(f"hourly: {len(items)} items requested, {failed} failed, {len(hrows)} rows")


if __name__ == "__main__":
    sys.exit(main())
