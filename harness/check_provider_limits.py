"""Verify the AI providers will tolerate our test's concurrency BEFORE
building infrastructure on top of them (assignment step-0 risk check).

Opens N concurrent connections per provider and holds them briefly:
  - Deepgram: N streaming STT websockets
  - Cartesia: N TTS websockets
  - OpenAI:   N parallel chat completions (gpt-4o-mini, tiny)

Usage:  uv run check_provider_limits.py --n 20
Reads keys from ../bot/.env (or the environment).
"""

import argparse
import asyncio
import os
from pathlib import Path

import aiohttp


def load_env():
    env_file = Path(__file__).parent.parent / "bot" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip())


async def hold_ws(session, name, i, url, headers, hold_s, results):
    try:
        ws = await session.ws_connect(url, headers=headers, timeout=10)
        await asyncio.sleep(hold_s)
        await ws.close()
        results.append((i, "ok"))
    except Exception as e:  # noqa: BLE001
        results.append((i, f"{type(e).__name__}: {e}"))


async def openai_completion(session, i, key, results, base_url, model):
    try:
        async with session.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 5,
            },
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            body = await resp.json()
            if resp.status == 200:
                results.append((i, "ok"))
            else:
                results.append((i, f"http {resp.status}: {str(body)[:100]}"))
    except Exception as e:  # noqa: BLE001
        results.append((i, f"{type(e).__name__}: {e}"))


def report(name, results, n):
    ok = sum(1 for _, s in results if s == "ok")
    print(f"\n{name}: {ok}/{n} concurrent connections succeeded")
    for i, s in results:
        if s != "ok":
            print(f"   #{i}: {s}")
    if ok < n:
        print(f"   ⚠ {name} caps below the test's needs — this wall belongs in the README")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--hold", type=float, default=5.0)
    args = ap.parse_args()
    load_env()

    dg_key = os.environ.get("DEEPGRAM_API_KEY", "")
    ca_key = os.environ.get("CARTESIA_API_KEY", "")
    gq_key = os.environ.get("GROQ_API_KEY", "")
    oa_key = os.environ.get("OPENAI_API_KEY", "")
    if gq_key and not gq_key.startswith("PASTE"):
        llm = ("Groq", gq_key, "https://api.groq.com/openai/v1",
               os.environ.get("LLM_MODEL", "llama-3.1-8b-instant"))
    else:
        llm = ("OpenAI", oa_key, "https://api.openai.com/v1", "gpt-4o-mini")

    async with aiohttp.ClientSession() as session:
        if dg_key:
            results = []
            await asyncio.gather(*[
                hold_ws(
                    session, "deepgram", i,
                    "wss://api.deepgram.com/v1/listen?encoding=linear16&sample_rate=16000",
                    {"Authorization": f"Token {dg_key}"},
                    args.hold, results,
                )
                for i in range(args.n)
            ])
            report("Deepgram (streaming STT)", results, args.n)
        else:
            print("Deepgram: no key, skipped")

        if ca_key:
            results = []
            await asyncio.gather(*[
                hold_ws(
                    session, "cartesia", i,
                    f"wss://api.cartesia.ai/tts/websocket?api_key={ca_key}&cartesia_version=2025-04-16",
                    {},
                    args.hold, results,
                )
                for i in range(args.n)
            ])
            report("Cartesia (TTS websocket)", results, args.n)
        else:
            print("Cartesia: no key, skipped")

        llm_name, llm_key, llm_base, llm_model = llm
        if llm_key and not llm_key.startswith("PASTE"):
            results = []
            await asyncio.gather(*[
                openai_completion(session, i, llm_key, results, llm_base, llm_model)
                for i in range(args.n)
            ])
            report(f"{llm_name} (parallel completions, {llm_model})", results, args.n)
        else:
            print(f"{llm_name}: no key, skipped")


if __name__ == "__main__":
    asyncio.run(main())
