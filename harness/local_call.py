"""One real call against a locally running bot — no dispatcher needed.

Prints the warm-slot number that matters: offer POST -> first spoken audio.

    cd bot && uv run bot.py            # terminal 1, wait for WARMUP COMPLETE
    cd harness && uv run local_call.py # terminal 2
"""

import argparse
import asyncio

from session import run_session


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offer-url", default="http://127.0.0.1:7860/api/offer")
    ap.add_argument("--listen", type=float, default=8.0, help="seconds to stay on the call")
    args = ap.parse_args()

    stop = asyncio.Event()
    task = asyncio.create_task(
        run_session(
            1, "local", "", stop,
            direct_offer_url=args.offer_url,
            first_audio_timeout=args.listen + 10,
        )
    )
    # let the greeting land, then hang up
    await asyncio.sleep(args.listen)
    stop.set()
    result = await task

    if result.ok:
        print(f"\nFIRST AUDIO in {result.t_first_audio_s}s  (events: {result.events})")
    else:
        print(f"\nFAILED: {result.error}")


if __name__ == "__main__":
    asyncio.run(main())
