#!/usr/bin/env python3
"""Flight price agent: Morocco -> Paris, direct only.

Each run:
  1. fetches current offers for every origin x destination x date
  2. sorts them by price
  3. compares with the previous run (docs/data/state.json)
  4. writes the dashboard data (docs/data/latest.json, history.json)
  5. sends push alerts via ntfy.sh (daily summary + every price change)

Standard library only. Providers: "mock" (testing) and "serpapi" (real data,
Google Flights via SerpApi).
"""
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
DATA = ROOT / "docs" / "data"
LATEST = DATA / "latest.json"
HISTORY = DATA / "history.json"
STATE = DATA / "state.json"

MAX_HISTORY_POINTS = 400  # per flight


# --------------------------------------------------------------------------
# Providers
# --------------------------------------------------------------------------
def provider_mock(cfg):
    """Deterministic-ish fake offers; prices drift a little on each run."""
    rng = random.Random()
    offers = []
    d = date.fromisoformat(cfg["date_from"])
    end = date.fromisoformat(cfg["date_to"])
    airlines = [("AT", "Royal Air Maroc"), ("FR", "Ryanair"), ("TO", "Transavia"), ("AF", "Air France")]
    while d <= end:
        for o in cfg["origins"]:
            for dest in cfg["destinations"]:
                for i, (code, name) in enumerate(airlines):
                    seed = f"{o}{dest}{d}{code}"
                    base = 60 + (abs(hash_str(seed)) % 220)
                    drift = rng.choice([0, 0, 0, -12, -5, 7, 15])
                    hour = 6 + (abs(hash_str(seed + "h")) % 15)
                    offers.append({
                        "id": f"{code}-{o}-{dest}-{d}",
                        "origin": o,
                        "destination": dest,
                        "date": d.isoformat(),
                        "depart": f"{hour:02d}:{(i * 15) % 60:02d}",
                        "arrive": f"{(hour + 3) % 24:02d}:{(i * 15) % 60:02d}",
                        "airline": name,
                        "flight_no": f"{code}{100 + abs(hash_str(seed)) % 900}",
                        "price": float(base + drift),
                        "currency": cfg["currency"],
                        "link": google_flights_link(o, dest, d.isoformat()),
                    })
        d += timedelta(days=1)
    return offers, set()


def hash_str(s):
    h = 0
    for ch in s:
        h = (h * 131 + ord(ch)) % 1000003
    return h


def google_flights_link(origin, dest, day):
    q = f"Flights from {origin} to {dest} on {day} nonstop"
    return "https://www.google.com/travel/flights?q=" + urllib.parse.quote(q)


def http_json(url, data=None, headers=None, method=None, timeout=40):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def provider_serpapi(cfg):
    """Real data: Google Flights via SerpApi (free plan = 250 searches/month).

    One search per departure date, with every origin and every Paris airport in
    the same query, so a full run costs (number of dates) searches: 5 for Jan 3-7.
    Returns (offers, failed_dates).
    """
    key = os.environ.get("SERPAPI_KEY", "").strip()
    if not key:
        raise SystemExit("SERPAPI_KEY is not set")
    offers, failed = [], set()
    d = date.fromisoformat(cfg["date_from"])
    end = date.fromisoformat(cfg["date_to"])
    while d <= end:
        day = d.isoformat()
        params = {
            "engine": "google_flights",
            "departure_id": ",".join(cfg["origins"]),
            "arrival_id": ",".join(cfg["destinations"]),
            "outbound_date": day,
            "type": "1" if cfg.get("round_trip_return_date") else "2",
            "currency": cfg["currency"],
            "hl": "en",
            "adults": cfg["adults"],
            "api_key": key,
        }
        if cfg.get("round_trip_return_date"):
            params["return_date"] = cfg["round_trip_return_date"]
        if cfg["direct_only"]:
            params["stops"] = "1"  # SerpApi: 1 = nonstop only
        try:
            res = http_json("https://serpapi.com/search.json?" + urllib.parse.urlencode(params))
            if res.get("error") and not (res.get("best_flights") or res.get("other_flights")):
                raise RuntimeError(res["error"])
        except Exception as e:
            print(f"[warn] {day}: {e}", file=sys.stderr)
            failed.add(day)
            d += timedelta(days=1)
            continue
        for it in (res.get("best_flights") or []) + (res.get("other_flights") or []):
            legs = it.get("flights") or []
            if not legs or it.get("price") is None:
                continue
            if cfg["direct_only"] and (len(legs) != 1 or it.get("layovers")):
                continue
            leg = legs[0]
            o = leg["departure_airport"]["id"]
            dest = leg["arrival_airport"]["id"]
            if o not in cfg["origins"] or dest not in cfg["destinations"]:
                continue
            fno = (leg.get("flight_number") or "").replace(" ", "")
            offers.append({
                "id": f"{fno}-{o}-{dest}-{day}",
                "origin": o,
                "destination": dest,
                "date": day,
                "depart": leg["departure_airport"]["time"][-5:],
                "arrive": leg["arrival_airport"]["time"][-5:],
                "airline": leg.get("airline", "?"),
                "flight_no": fno,
                "price": float(it["price"]),
                "currency": cfg["currency"],
                "link": google_flights_link(o, dest, day),
            })
        time.sleep(1)
        d += timedelta(days=1)
    return offers, failed


PROVIDERS = {"mock": provider_mock, "serpapi": provider_serpapi}


# --------------------------------------------------------------------------
# Notifications (ntfy.sh: free push to phone, no account needed)
# --------------------------------------------------------------------------
def notify(title, message, topic, priority="default", tags="airplane", click=None):
    if not topic:
        print(f"[notify skipped: no NTFY_TOPIC] {title}\n{message}\n")
        return
    # HTTP headers must be ASCII-safe, so the title is stripped to ASCII
    headers = {
        "Title": title.encode("ascii", "ignore").decode() or "Flight alert",
        "Priority": priority,
        "Tags": tags,
    }
    if click:
        headers["Click"] = click
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:
        print(f"[warn] ntfy failed: {e}", file=sys.stderr)


# --------------------------------------------------------------------------
# Core logic
# --------------------------------------------------------------------------
def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def money(v, cur):
    sym = {"EUR": "EUR ", "MAD": "MAD ", "USD": "USD "}.get(cur, cur + " ")
    return f"{sym}{v:.0f}"


def main():
    cfg = load_json(CONFIG, None)
    if cfg is None:
        raise SystemExit("config.json missing or invalid")
    provider = os.environ.get("PROVIDER") or cfg["provider"]
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    dashboard_url = os.environ.get("DASHBOARD_URL", "").strip() or None

    DATA.mkdir(parents=True, exist_ok=True)
    prev_state = load_json(STATE, {})        # id -> last known price
    prev_meta = load_json(STATE.with_name("meta.json"), {})
    history = load_json(HISTORY, {})         # id -> [[iso_ts, price], ...]

    offers, failed_dates = PROVIDERS[provider](cfg)

    # A date whose search failed keeps its previous offers (marked stale) so a
    # network hiccup never looks like "all flights vanished, then reappeared".
    if not offers:
        raise SystemExit("No offers returned (all searches failed or nothing found); keeping previous data.")
    if failed_dates:
        old_latest = load_json(LATEST, {})
        for o in old_latest.get("offers", []):
            if o["date"] in failed_dates:
                o = {k: o[k] for k in ("id", "origin", "destination", "date", "depart", "arrive",
                                       "airline", "flight_no", "price", "currency", "link")}
                o["stale"] = True
                offers.append(o)

    # In mock mode, keep prices stable from run to run except for the random drift,
    # so change detection behaves like the real thing.
    if provider == "mock" and prev_state:
        for o in offers:
            if o["id"] in prev_state and random.random() < 0.8:
                o["price"] = prev_state[o["id"]]

    now = datetime.now(timezone.utc).replace(microsecond=0)
    now_iso = now.isoformat()
    first_run = not prev_state

    # keep only the cheapest offer per flight id
    best = {}
    for o in offers:
        if o["id"] not in best or o["price"] < best[o["id"]]["price"]:
            best[o["id"]] = o
    offers = sorted(best.values(), key=lambda x: (x["price"], x["date"], x["depart"]))

    # Budget cap: keep only flights at or under max_price. Flights we were tracking
    # that moved above the cap are reported once ("over_cap") instead of vanishing silently.
    max_price = cfg.get("max_price")
    over_cap = []
    if max_price is not None:
        over_cap = [o for o in offers if o["price"] > max_price and o["id"] in prev_state]
        offers = [o for o in offers if o["price"] <= max_price]

    thr = cfg["price_change_threshold_eur"]
    changes = []
    for o in offers:
        old = prev_state.get(o["id"])
        o["previous_price"] = old
        o["change"] = None if old is None else round(o["price"] - old, 2)
        if old is not None and abs(o["price"] - old) >= thr:
            changes.append(o)
        h = history.setdefault(o["id"], [])
        if not h or h[-1][1] != o["price"]:
            h.append([now_iso, o["price"]])
        del h[:-MAX_HISTORY_POINTS]

    new_flights = [o for o in offers if o["previous_price"] is None] if not first_run else []
    kept_ids = {o["id"] for o in offers} | {o["id"] for o in over_cap}
    gone = [i for i in prev_state if i not in kept_ids and not any(i.endswith("-" + d) for d in failed_dates)]

    # ---- cheapest ever per flight, for dashboard ----
    for o in offers:
        o["lowest_seen"] = min(p for _, p in history[o["id"]])

    latest = {
        "generated_at": now_iso,
        "provider": provider,
        "config": {k: cfg.get(k) for k in ("origins", "destinations", "date_from", "date_to", "direct_only", "currency", "max_price")},
        "count": len(offers),
        "failed_dates": sorted(failed_dates),
        "offers": offers,
        "changes": [
            {"id": o["id"], "from": o["previous_price"], "to": o["price"], "delta": o["change"]}
            for o in changes
        ],
    }
    (DATA / "latest.json").write_text(json.dumps(latest, indent=1))
    HISTORY.write_text(json.dumps(history))
    STATE.write_text(json.dumps({o["id"]: o["price"] for o in offers}))

    # ---- notifications ----
    cur = cfg["currency"]
    top = offers[: cfg["top_n_in_daily_summary"]]
    lines = [
        f"{o['date'][5:]} {o['origin']}->{o['destination']} {o['depart']} "
        f"{o['airline']} {money(o['price'], cur)}"
        for o in top
    ]
    last_daily = prev_meta.get("last_daily")
    today = date.today().isoformat()
    send_daily = (last_daily != today)
    cap_txt = f" under {money(max_price, cur)}" if max_price is not None else ""
    if send_daily and offers:
        notify(
            f"Daily flights: from {money(offers[0]['price'], cur)}",
            f"Cheapest direct Morocco -> Paris{cap_txt}, Jan 3-7:\n" + "\n".join(lines),
            topic, click=dashboard_url,
        )
    elif send_daily and max_price is not None:
        notify(
            "Daily flights: none in budget",
            f"No direct flights{cap_txt} found today for Jan 3-7.",
            topic, click=dashboard_url,
        )

    if over_cap and not first_run:
        notify(
            f"{len(over_cap)} flight(s) now above {money(max_price, cur)}",
            "\n".join(
                f"{o['date'][5:]} {o['origin']}->{o['destination']} {o['airline']}: "
                f"{money(prev_state[o['id']], cur)} -> {money(o['price'], cur)}"
                for o in over_cap[:10]
            ),
            topic, tags="warning", click=dashboard_url,
        )

    if changes and not first_run:
        changes.sort(key=lambda o: o["change"])
        drops = [o for o in changes if o["change"] < 0]
        msg = "\n".join(
            f"{'DOWN' if o['change'] < 0 else 'UP'} {o['date'][5:]} {o['origin']}->{o['destination']} "
            f"{o['airline']}: {money(o['previous_price'], cur)} -> {money(o['price'], cur)}"
            for o in changes[:15]
        )
        if len(changes) > 15:
            msg += f"\n... and {len(changes) - 15} more"
        notify(
            f"{len(changes)} price change(s)" + (f", {len(drops)} drop(s)" if drops else ""),
            msg, topic,
            priority="high" if drops else "default",
            tags="chart_with_downwards_trend" if drops else "chart_with_upwards_trend",
            click=dashboard_url,
        )
    if new_flights:
        notify(
            f"{len(new_flights)} new direct flight(s) found",
            "\n".join(
                f"{o['date'][5:]} {o['origin']}->{o['destination']} {o['airline']} {money(o['price'], cur)}"
                for o in new_flights[:10]
            ),
            topic, tags="new", click=dashboard_url,
        )

    STATE.with_name("meta.json").write_text(json.dumps({
        "last_daily": today if send_daily else last_daily,
        "last_run": now_iso,
        "gone": gone,
    }))
    print(f"{len(offers)} offers, {len(changes)} price change(s), {len(new_flights)} new, {len(gone)} gone "
          f"[provider={provider}, first_run={first_run}]")


if __name__ == "__main__":
    main()
