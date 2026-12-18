#!/usr/bin/env python3
"""Hourly WoW Forever auction house snapshot -> compact per-item price history.

Runs in GitHub Actions (or locally). Standard library only.

Env:
  BLIZZARD_CLIENT_ID, BLIZZARD_CLIENT_SECRET  (from develop.battle.net)
  REGION       default "eu"
  HOUSES       comma list of auction house ids, default "111" (EU Normal Alliance)
               PvP 110/113/116, Normal 111/114/117, Hardcore 112/115/118,
               RP 119/120/121, RP PvP 123/124/125 (Alliance/Horde/Blackwater)
  RULESET      default "2" (the API currently ignores it)
  DATA_DIR     default "data"

Output per run and house:
  data/hourly/<house>/YYYY/MM/DD/HH.csv.gz
    item_id,min,p25,median,qty,auctions        (prices in copper per unit)
  data/items.json   item id -> English name (filled gradually)
  data/runs.csv     one line per run: utc time, house, items, auctions, status
"""
import csv
import gzip
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

REGION = os.environ.get("REGION", "eu")
HOUSES = [h.strip() for h in os.environ.get("HOUSES", "111").split(",") if h.strip()]
RULESET = os.environ.get("RULESET", "2")
DATA_DIR = os.environ.get("DATA_DIR", "data")
API = f"https://{REGION}.api.blizzard.com"
NS_DYN = f"dynamic-forever-{REGION}"
NS_STATIC = f"static-forever-{REGION}"
NAMES_PER_RUN = int(os.environ.get("NAMES_PER_RUN", "40"))


def http_json(url, token=None, data=None, auth=None, timeout=120):
    req = urllib.request.Request(url, data=data)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if auth:
        req.add_header("Authorization", "Basic " + auth)
    req.add_header("Accept-Encoding", "gzip")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (400, 401, 403):
                body = e.read()[:300].decode("utf-8", "replace")
                raise RuntimeError(f"HTTP {e.code} from {url.split('?')[0]}: {body}") from None
            if attempt == 2:
                raise
        except Exception:
            if attempt == 2:
                raise
        time.sleep(5 * (attempt + 1))


def get_token():
    import base64
    cid = os.environ["BLIZZARD_CLIENT_ID"].strip()
    sec = os.environ["BLIZZARD_CLIENT_SECRET"].strip()
    print(f"client id length {len(cid)}, secret length {len(sec)}")
    auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
    try:
        return http_json("https://oauth.battle.net/token", data=body, auth=auth)["access_token"]
    except RuntimeError as e:
        print(f"global token endpoint failed: {e}", file=sys.stderr)
        return http_json(f"https://{REGION}.battle.net/oauth/token", data=body, auth=auth)["access_token"]


def pct(sorted_vals, p):
    """Quantity-weighted percentile over (unit_price, qty) pairs sorted by price."""
    total = sum(q for _, q in sorted_vals)
    target = total * p
    run = 0
    for price, q in sorted_vals:
        run += q
        if run >= target:
            return price
    return sorted_vals[-1][0]


def collect_house(token, house):
    q = f"namespace={NS_DYN}&locale=en_GB"
    per_item = {}
    count = 0
    for path in (f"/data/wow/ruleset/{RULESET}/auctions/{house}",
                 f"/data/wow/ruleset/{RULESET}/auctions/{house}/commodities"):
        js = http_json(f"{API}{path}?{q}", token=token)
        for a in (js or {}).get("auctions") or []:
            qty = int(a.get("quantity") or 1)
            if "unit_price" in a:
                unit = int(a["unit_price"])
            elif a.get("buyout"):
                unit = int(a["buyout"]) // max(qty, 1)
            else:
                continue  # bid-only
            iid = a["item"]["id"]
            per_item.setdefault(iid, []).append((unit, qty))
            count += 1
    rows = []
    for iid, vals in per_item.items():
        vals.sort()
        rows.append((iid, vals[0][0], pct(vals, 0.25), pct(vals, 0.5),
                     sum(q for _, q in vals), len(vals)))
    rows.sort()
    return rows, count


def write_snapshot(house, now, rows):
    d = os.path.join(DATA_DIR, "hourly", str(house), now.strftime("%Y/%m/%d"))
    os.makedirs(d, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["item_id", "min", "p25", "median", "qty", "auctions"])
    w.writerows(rows)
    with gzip.open(os.path.join(d, now.strftime("%H") + ".csv.gz"), "wt", newline="") as f:
        f.write(buf.getvalue())


def fill_names(token, item_ids):
    path = os.path.join(DATA_DIR, "items.json")
    names = {}
    if os.path.exists(path):
        with open(path) as f:
            names = json.load(f)
    # item_ids: list ordered by importance (most auctions first)
    missing = [i for i in item_ids if str(i) not in names][:NAMES_PER_RUN]
    for iid in missing:
        js = http_json(f"{API}/data/wow/item/{iid}?namespace={NS_STATIC}&locale=en_GB", token=token, timeout=30)
        names[str(iid)] = (js or {}).get("name") or ""
    with open(path, "w") as f:
        json.dump(names, f, ensure_ascii=False, indent=0, sort_keys=True)


def log_run(now, house, items, auctions, status):
    path = os.path.join(DATA_DIR, "runs.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["utc", "house", "items", "auctions", "status"])
        w.writerow([now.strftime("%Y-%m-%dT%H:%M:%SZ"), house, items, auctions, status])


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    now = datetime.now(timezone.utc)
    token = get_token()
    t0 = time.time()
    all_ids = {}
    failed = False
    for house in HOUSES:
        try:
            rows, n = collect_house(token, house)
            write_snapshot(house, now, rows)
            for r in rows:
                all_ids[r[0]] = max(all_ids.get(r[0], 0), r[5])
            log_run(now, house, len(rows), n, "ok")
            print(f"house {house}: {len(rows)} items, {n} auctions, {time.time() - t0:.0f}s")
        except Exception as e:  # keep other houses going
            failed = True
            log_run(now, house, 0, 0, f"error: {type(e).__name__}")
            print(f"house {house}: error {e}", file=sys.stderr)
    try:
        t1 = time.time()
        fill_names(token, sorted(all_ids, key=lambda i: -all_ids[i]))
        print(f"names: {time.time() - t1:.0f}s")
    except Exception as e:
        print(f"names: {e}", file=sys.stderr)
    return 1 if failed and not all_ids else 0


if __name__ == "__main__":
    sys.exit(main())
