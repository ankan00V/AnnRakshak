#!/usr/bin/env python3
# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""A trap counter and a canopy probe, in a script — the device end of
POST /api/device/*.

What it is for. A judge asks "show me a real device". There is no pheromone
trap with a SIM card on the demo table, so this stands in for one: it holds a
device token, it posts over HTTP exactly as firmware would, and the readings it
sends come out of the same rules the real sensor feeds. Nothing about the
server side is special-cased for it — revoke the token and this stops working,
like any other device.

It writes to whichever server you point it at, so it does not belong anywhere
near the main app: it is a client, and the only one in this repository.

    # make a token first, signed in as the farmer or the officer:
    #   POST /api/farms/{id}/devices  {"label": "North trap", "kind": "both"}

    python3 scripts/simulate_device.py --token ark_... --once
    python3 scripts/simulate_device.py --token ark_... --days 7     # backfill a week
    python3 scripts/simulate_device.py --token ark_... --trap cotton_pink_bollworm --count 14
    python3 scripts/simulate_device.py --token ark_... --every 60   # keep posting

A humid night is the interesting one for a demo, so --wet makes every day one:
high humidity, long leaf wetness, rain. --dry does the opposite. Neither
invents a reading the API would refuse; both are plainly synthetic, which is
why this lives in scripts/ and not in the app.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_BASE = "http://127.0.0.1:8000"
IST = ZoneInfo("Asia/Kolkata")
"""The server dates everything by India's clock (app/clock.py). This file is a
device, not part of the app, so it keeps the same clock itself."""


def call(base: str, path: str, token: str, body: dict | None = None) -> dict:
    """One request to the device API, with the token as a bearer header.

    Not in a query string, on purpose: a token there is written into every
    access log and proxy cache between the field and the server."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(  # noqa: S310  http(s) only, and the operator gives the URL
        f"{base.rstrip('/')}{path}",
        data=data,
        method="POST" if data is not None else "GET",
        headers={"Authorization": f"Bearer {token}",
                 **({"Content-Type": "application/json"} if data is not None else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise SystemExit(f"{path} -> HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise SystemExit(f"{path} -> cannot reach {base}: {e.reason}") from e


def a_day(on: date, *, wet: bool | None, rng: random.Random) -> dict:
    """One daily summary, as a weather station on a field would report it.

    Leaf wetness is the reading no forecast carries — it is why a device in the
    canopy is worth having at all — so it is always sent."""
    if wet is True:
        rh, lw, rain = rng.uniform(93, 99), rng.uniform(12, 18), rng.uniform(4, 20)
    elif wet is False:
        rh, lw, rain = rng.uniform(55, 74), rng.uniform(0, 4), 0.0
    else:
        rh, lw, rain = rng.uniform(70, 97), rng.uniform(2, 16), rng.choice([0.0, 0.0, rng.uniform(1, 25)])
    t_min = rng.uniform(21, 25)
    return {
        "on": on.isoformat(),
        "rh_max": round(rh, 1),
        "t_min": round(t_min, 1),
        "t_max": round(t_min + rng.uniform(4, 9), 1),
        "rain_mm": round(rain, 1),
        "leaf_wetness_h": round(lw, 1),
        "soil_moisture_pct": round(rng.uniform(18, 42), 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--token", required=True, help="the device token (ark_...), shown once when the device was made")
    ap.add_argument("--base", default=DEFAULT_BASE, help=f"server base URL (default {DEFAULT_BASE})")
    ap.add_argument("--days", type=int, default=1, help="how many days back to send, ending today")
    ap.add_argument("--wet", action="store_true", help="a humid, wet-leaf spell — the one that fires disease rules")
    ap.add_argument("--dry", action="store_true", help="a dry spell")
    ap.add_argument("--trap", help="also post a trap count for this target id, e.g. cotton_pink_bollworm")
    ap.add_argument("--count", type=int, default=24, help="moths caught, for --trap")
    ap.add_argument("--traps", type=int, default=2, help="how many traps the count covers")
    ap.add_argument("--nights", type=int, default=3, help="how many nights the count covers")
    ap.add_argument("--every", type=int, help="keep going, this many seconds apart (Ctrl-C to stop)")
    ap.add_argument("--once", action="store_true", help="one post and exit (the default)")
    ap.add_argument("--seed", type=int, help="fix the random readings, for a repeatable demo")
    args = ap.parse_args()
    if args.wet and args.dry:
        raise SystemExit("--wet and --dry are opposites; pick one")
    rng = random.Random(args.seed)  # noqa: S311  synthetic readings, not security
    wet = True if args.wet else False if args.dry else None

    hello = call(args.base, "/api/device/hello", args.token)
    farm, device = hello["farm"], hello["device"]
    print(f"{device['label']} ({device['kind']}) on farm {farm['id']}: "
          f"{farm['crop']} in {farm['village'] or farm['district']}; accepts {', '.join(hello['accepts'])}")

    while True:
        if "sensor" in hello["accepts"]:
            today = datetime.now(IST).date()
            readings = [a_day(today - timedelta(days=i), wet=wet, rng=rng)
                        for i in range(max(1, args.days) - 1, -1, -1)]
            out = call(args.base, "/api/device/sensor", args.token, {"readings": readings})
            last = readings[-1]
            print(f"sensor: stored {out['stored']} day(s) — latest {last['on']}: "
                  f"RH {last['rh_max']}%, leaf wet {last['leaf_wetness_h']} h, rain {last['rain_mm']} mm")
        if args.trap and "traps" in hello["accepts"]:
            out = call(args.base, "/api/device/traps", args.token,
                       {"target": args.trap, "count": args.count, "traps": args.traps,
                        "nights": args.nights, "trap_type": "pheromone"})
            rate = args.count / (args.traps * args.nights)
            fired = [f["target"] for f in out["fired"] if f["trigger"] == "trap"]
            print(f"trap: {args.count} moths over {args.nights} night(s) in {args.traps} trap(s) "
                  f"= {rate:.1f}/trap/night — {'action level crossed: ' + ', '.join(fired) if fired else 'below the action level'}")
        if not args.every:
            return
        try:
            time.sleep(args.every)
        except KeyboardInterrupt:
            print("\nstopped", file=sys.stderr)
            return


if __name__ == "__main__":
    main()
