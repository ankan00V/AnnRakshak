# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""One farmer's journey through a running server, as CI runs it against the image.

The unit tests drive the app in-process from a checkout. This drives the built
image over HTTP, so it catches what only packaging can break: a knowledge-base
file or a font left out by .dockerignore, an upload folder the app's user
cannot write, an image library the slim base lacks. CI starts the container
with ANNRAKSHAK_AUTH=off (the older flows, no sign-in) and pipes this in:

    docker exec -i api python - < scripts/image_smoke.py

A farm is made, a leaf photographed, the advice read back in another language,
the photograph fetched, and the district office's summary opened. Every step
must answer; the photo model is the labelled stub (no weights are mounted in
CI), and the answer has to say so.
"""

import io
import os
import sys

import httpx
from PIL import Image

BASE = os.environ.get("SMOKE_URL", "http://127.0.0.1:8010")


def step(what: str, ok: bool, detail: object = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {what}{f'  {detail}' if detail and not ok else ''}")
    if not ok:
        sys.exit(1)


def leaf() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (60, 140, 50)).save(buf, "JPEG")
    return buf.getvalue()


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=60) as c:
        r = c.post("/api/farms", json={"farmer_name": "Smoke Test", "crop": "rice", "sowing_date": "2026-07-01",
                                       "district": "Bhandara", "lat": 21.17, "lon": 79.65, "area_acres": 2})
        step("a farm is made", r.status_code == 201, r.text[:300])
        farm = r.json()["id"]

        r = c.post(f"/api/farms/{farm}/diagnose", files={"image": ("leaf.jpg", leaf(), "image/jpeg")},
                   data={"lang": "hi", "demo_scenario": "clear"})
        step("a photograph is diagnosed", r.status_code == 200, r.text[:300])
        d = r.json()
        step("the stub says it is the stub", d.get("is_stub") is True, d.get("model_version"))
        step("the gate decided", d.get("gate", {}).get("outcome") in ("advise", "clarify", "escalate", "retake"),
             d.get("gate"))

        r = c.get(f"/api/problems/{d['problem_id']}/result", params={"lang": "mr"})
        step("the result reopens in Marathi", r.status_code == 200, r.text[:300])

        # Required, not looked for: a diagnosis that stopped naming its
        # photograph would otherwise skip this step and still pass.
        image = d.get("image_url")
        step("the diagnosis names its photograph", bool(image), sorted(d))
        r = c.get(image)
        step("the photograph is served back", r.status_code == 200 and r.content[:2] == b"\xff\xd8",
             r.status_code)

        r = c.get("/api/officials/summary")
        step("the district office's summary opens", r.status_code == 200, r.text[:300])


if __name__ == "__main__":
    main()
