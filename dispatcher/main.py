"""Slot dispatcher: the only door callers walk through.

Keeps a registry of bot slots (from slots.json), polls each slot's control
endpoint every POLL_INTERVAL seconds, and leases out slots that are warm and
free. A slot that isn't fully warmed is never handed to a caller — that is
the entire cold-start strategy enforced in ~120 lines.

Endpoints:
    POST /session  -> {"slot": id, "offer_url": ...}   or 503 if pool is dry
    GET  /slots    -> full pool state (for debugging / the demo video)
    GET  /healthz  -> 200

slots.json format (rendered by Terraform):
    [{"id": "vm1-s1", "control_url": "http://10.x.y.z:8201",
      "offer_url": "http://PUBLIC_IP:8101/api/offer"}, ...]
"""

import asyncio
import json
import os
import time

import aiohttp
from fastapi import FastAPI
from fastapi.responses import JSONResponse

SLOTS_FILE = os.environ.get("SLOTS_FILE", "/etc/dispatcher/slots.json")
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "1.0"))
LEASE_TTL = float(os.environ.get("LEASE_TTL", "15.0"))

app = FastAPI()

with open(SLOTS_FILE) as f:
    _slot_list = json.load(f)

SLOTS: dict[str, dict] = {
    s["id"]: {
        **s,
        "ready": False,
        "busy": False,
        "leased_until": 0.0,
        "last_seen": 0.0,
        "calls": 0,
    }
    for s in _slot_list
}

_lock = asyncio.Lock()


async def _poll_forever():
    timeout = aiohttp.ClientTimeout(total=POLL_INTERVAL * 0.8)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            await asyncio.gather(*(_poll_slot(session, s) for s in SLOTS.values()))
            await asyncio.sleep(POLL_INTERVAL)


async def _poll_slot(session: aiohttp.ClientSession, slot: dict):
    try:
        async with session.get(slot["control_url"] + "/status") as resp:
            data = await resp.json()
        slot["ready"] = bool(data.get("ready"))
        slot["busy"] = bool(data.get("busy"))
        slot["calls"] = int(data.get("calls", 0))
        slot["last_seen"] = time.time()
    except Exception:
        # unreachable = restarting/warming: never hand it out
        slot["ready"] = False


@app.on_event("startup")
async def _startup():
    asyncio.get_event_loop().create_task(_poll_forever())


def _available(slot: dict, now: float) -> bool:
    return slot["ready"] and not slot["busy"] and now > slot["leased_until"]


@app.post("/session")
async def create_session():
    now = time.time()
    async with _lock:
        for slot in SLOTS.values():
            if _available(slot, now):
                slot["leased_until"] = now + LEASE_TTL
                return {"slot": slot["id"], "offer_url": slot["offer_url"]}
    warm = sum(1 for s in SLOTS.values() if s["ready"])
    return JSONResponse(
        status_code=503,
        content={
            "error": "no warm slot available",
            "warm_but_leased_or_busy": warm,
            "hint": "pool is dry — this is the design's honest failure mode",
        },
    )


@app.get("/slots")
async def list_slots():
    now = time.time()
    return {
        "slots": [
            {
                "id": s["id"],
                "ready": s["ready"],
                "busy": s["busy"],
                "leased": now <= s["leased_until"],
                "calls": s["calls"],
                "stale_s": round(now - s["last_seen"], 1) if s["last_seen"] else None,
            }
            for s in SLOTS.values()
        ],
        "free_warm": sum(1 for s in SLOTS.values() if _available(s, now)),
        "busy": sum(1 for s in SLOTS.values() if s["busy"]),
    }


@app.get("/healthz")
async def healthz():
    return {"ok": True}
