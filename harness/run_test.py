"""Section-5 burst test, exactly as the assignment specifies.

Phase A: start --steady sessions and keep them alive (system at capacity).
Phase B: start --burst sessions back-to-back, as fast as tasks can be
         created, keeping every one alive as it connects.
Measure: per burst session, POST-that-starts-it -> first non-silent audio.
Report:  all values, median, p95. Pass: p95 < 5s.

Usage:
    uv run run_test.py --dispatcher http://<ip>:8000
    uv run run_test.py --dispatcher http://<ip>:8000 --steady 1 --burst 0  # smoke
"""

import argparse
import asyncio
import csv
import json
import statistics
import time
from pathlib import Path

import aiohttp

from session import run_session


async def dump_slots(dispatcher_url: str, label: str):
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5)
        ) as http:
            async with http.get(f"{dispatcher_url}/slots") as resp:
                data = await resp.json()
        print(f"[pool @ {label}] free_warm={data['free_warm']} busy={data['busy']}")
    except Exception as e:  # noqa: BLE001
        print(f"[pool @ {label}] unavailable: {e}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dispatcher", required=True)
    ap.add_argument("--steady", type=int, default=10)
    ap.add_argument("--burst", type=int, default=10)
    ap.add_argument("--settle", type=float, default=5.0, help="pause between phases")
    ap.add_argument("--hold", type=float, default=15.0, help="keep-alive after last first-audio")
    ap.add_argument("--rms-threshold", type=float, default=300.0)
    ap.add_argument("--out", default="../results")
    args = ap.parse_args()

    stop = asyncio.Event()
    t_test_start = time.strftime("%Y%m%d-%H%M%S")

    await dump_slots(args.dispatcher, "start")

    # ---- Phase A: fill to capacity -------------------------------------
    steady_tasks = []
    for i in range(args.steady):
        steady_tasks.append(
            asyncio.create_task(
                run_session(i + 1, "steady", args.dispatcher, stop, args.rms_threshold)
            )
        )
        await asyncio.sleep(0.5)  # gentle ramp; steady phase is setup, not the measurement

    # wait until every steady session is actually talking
    while True:
        talking = sum(1 for t in steady_tasks if not t.done())  # still alive
        # sessions signal readiness via their result only at stop; poll pool instead
        await asyncio.sleep(1.0)
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5)
        ) as http:
            async with http.get(f"{args.dispatcher}/slots") as resp:
                pool = await resp.json()
        if pool["busy"] >= args.steady or talking == 0:
            break
    print(f"steady phase up: {pool['busy']} busy slots — at capacity")
    await dump_slots(args.dispatcher, "pre-burst")
    await asyncio.sleep(args.settle)

    # ---- Phase B: the burst — back to back, no waiting -----------------
    print(f"BURST: launching {args.burst} sessions back-to-back")
    burst_tasks = [
        asyncio.create_task(
            run_session(args.steady + j + 1, "burst", args.dispatcher, stop, args.rms_threshold)
        )
        for j in range(args.burst)
    ]

    # wait for all burst sessions to reach first audio (or fail), while alive
    async def _first_audio_or_error(task):
        return await task

    # sessions only return at stop; give them time to all reach first audio
    # by watching the pool, then release everyone after --hold seconds.
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        await asyncio.sleep(2.0)
        await dump_slots(args.dispatcher, "during-burst")
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5)
        ) as http:
            async with http.get(f"{args.dispatcher}/slots") as resp:
                pool = await resp.json()
        if pool["busy"] >= args.steady + args.burst:
            break
    print(f"all sessions connected (busy={pool['busy']}); holding {args.hold}s")
    await asyncio.sleep(args.hold)
    stop.set()

    results = await asyncio.gather(*steady_tasks, *burst_tasks)

    # ---- Report --------------------------------------------------------
    burst_results = [r for r in results if r.phase == "burst"]
    ok = [r for r in burst_results if r.ok]
    times = sorted(r.t_first_audio_s for r in ok)

    print("\n=== ALL SESSIONS ===")
    for r in results:
        status = f"{r.t_first_audio_s}s" if r.ok else f"FAILED: {r.error}"
        print(f"  #{r.idx:>2} {r.phase:<7} slot={r.slot or '-':<8} first_audio={status}")

    print("\n=== BURST RESULTS (the measurement) ===")
    for r in burst_results:
        print(f"  session {r.idx}: {r.t_first_audio_s if r.ok else 'FAIL — ' + str(r.error)}")

    verdict = {}
    if times:
        median = statistics.median(times)
        p95 = (
            statistics.quantiles(times, n=100, method="inclusive")[94]
            if len(times) >= 2
            else times[0]
        )
        verdict = {"median_s": round(median, 3), "p95_s": round(p95, 3)}
        print(f"\n  n={len(times)}  median={median:.3f}s  p95={p95:.3f}s")
        print(f"  PASS (p95 < 5s): {'YES' if p95 < 5.0 else 'NO'}")
    if len(ok) < len(burst_results):
        print(f"  WARNING: {len(burst_results) - len(ok)} burst sessions failed — reported honestly above")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"burst-{t_test_start}.csv"
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["idx", "phase", "slot", "t_first_audio_s", "error", "events"])
        for r in results:
            w.writerow([r.idx, r.phase, r.slot, r.t_first_audio_s, r.error, json.dumps(r.events)])
    (out_dir / f"burst-{t_test_start}.json").write_text(
        json.dumps(
            {
                "burst": [r.__dict__ for r in burst_results],
                "verdict": verdict,
            },
            indent=2,
            default=str,
        )
    )
    print(f"\nresults written to {csv_path}")


if __name__ == "__main__":
    asyncio.run(main())
