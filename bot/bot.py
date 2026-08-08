#
# Copyright (c) 2024-2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Warm-slot variant of the Pipecat quickstart bot (Vocobase assignment).

Changes vs. bot_original.py:

1. Staged, timestamped warmup — every expensive step (pipecat imports, VAD
   model load, provider TLS pre-warm) happens at process start and is timed,
   so the startup breakdown is measurable, not guessed.
2. A tiny sidecar control server (stdlib, port CONTROL_PORT, default 7861):
     GET /ready   -> 200 only when this slot could speak within ~2s, else 503
     GET /status  -> JSON {ready, busy, calls, phase, timings}
   The dispatcher only ever routes calls to slots whose /ready is 200.
3. One-container-one-conversation lifecycle: after its single call ends the
   process exits (EXIT_AFTER_CALL=1, the default); docker's restart policy
   brings it back and it re-warms off the caller's path.

Run locally (multi-call dev mode)::

    EXIT_AFTER_CALL=0 uv run bot.py
"""

import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --- timing bookkeeping starts before anything heavy ---------------------
_T: dict = {"py_start": time.time()}
_EXEC_TS = os.environ.get("BOT_EXEC_TS")
if _EXEC_TS:
    _T["exec"] = float(_EXEC_TS)

from dotenv import load_dotenv
from loguru import logger

load_dotenv(override=True)

CONTROL_PORT = int(os.environ.get("CONTROL_PORT", "7861"))
RUNNER_PORT = int(os.environ.get("RUNNER_PORT", "7860"))
EXIT_AFTER_CALL = os.environ.get("EXIT_AFTER_CALL", "1") == "1"

STATE = {
    "ready": False,
    "busy": False,
    "calls": 0,
    "phase": "importing",
    "prewarm": {},
}


def _timings() -> dict:
    """Stage durations in seconds, derived from raw timestamps."""
    out = {}
    if "exec" in _T:
        out["exec_to_interpreter"] = _T["py_start"] - _T["exec"]
    pairs = [
        ("pipecat_core_import", "py_start", "silero_imported"),
        ("pipeline_imports", "silero_imported", "imports_done"),
        ("vad_model_load", "imports_done", "vad_ready"),
        ("provider_tls_prewarm", "vad_ready", "tls_warm"),
        ("runner_http_up", "tls_warm", "runner_up"),
    ]
    for name, a, b in pairs:
        if a in _T and b in _T:
            out[name] = round(_T[b] - _T[a], 3)
    if "runner_up" in _T:
        start = _T.get("exec", _T["py_start"])
        out["total_to_ready"] = round(_T["runner_up"] - start, 3)
    return out


# --- control sidecar (starts immediately, reports warmup progress) -------
class _ControlHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/ready":
            ok = STATE["ready"] and not STATE["busy"]
            body = b"ok" if ok else b"unavailable"
            self.send_response(200 if ok else 503)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/status":
            payload = json.dumps({**STATE, "timings": _timings()}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):  # silence per-request logging
        pass


def _start_control_server():
    server = ThreadingHTTPServer(("0.0.0.0", CONTROL_PORT), _ControlHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    logger.info(f"Control server on :{CONTROL_PORT} (/ready, /status)")


_start_control_server()

# --- the expensive part: import pipecat (measured) -----------------------
logger.info("warmup: importing pipecat core (the slow part)...")
from pipecat.audio.vad.silero import SileroVADAnalyzer

_T["silero_imported"] = time.time()

from pipecat.frames.frames import LLMRunFrame, TTSSpeakFrame

STATE["phase"] = "importing pipeline components"
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.services.groq.llm import GroqLLMService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.daily.transport import DailyParams

_T["imports_done"] = time.time()

# The pipecat dev runner builds its WebRTC handler with no ICE servers, so
# behind 1:1 NAT (GCP VMs) the bot only advertises its internal 10.x address
# and media never flows. Default a STUN server so it also offers its public
# (server-reflexive) candidate.
from aiortc import RTCIceServer as _RTCIceServer
from pipecat.transports.smallwebrtc import request_handler as _srh

_orig_handler_init = _srh.SmallWebRTCRequestHandler.__init__


def _handler_init_with_stun(self, *args, **kwargs):
    kwargs.setdefault("ice_servers", [_RTCIceServer(urls="stun:stun.l.google.com:19302")])
    _orig_handler_init(self, *args, **kwargs)


_srh.SmallWebRTCRequestHandler.__init__ = _handler_init_with_stun

# --- VAD model into memory now, not at call time -------------------------
STATE["phase"] = "loading VAD model"
WARM_VAD = SileroVADAnalyzer()
_VAD_HANDED_OUT = False
_T["vad_ready"] = time.time()


def _take_vad() -> "SileroVADAnalyzer":
    """First call gets the pre-warmed analyzer; later calls (dev mode only,
    EXIT_AFTER_CALL=0) get a fresh one so stream state never leaks."""
    global _VAD_HANDED_OUT
    if not _VAD_HANDED_OUT:
        _VAD_HANDED_OUT = True
        return WARM_VAD
    return SileroVADAnalyzer()


# --- LLM backend: Groq free tier when GROQ_API_KEY is set, else OpenAI ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "llama-3.1-8b-instant")
_SYSTEM_INSTRUCTION = (
    "You are a friendly AI assistant. Respond naturally and keep your answers conversational."
)


def _build_llm():
    if GROQ_API_KEY:
        return GroqLLMService(
            api_key=GROQ_API_KEY,
            model=LLM_MODEL,
            settings=GroqLLMService.Settings(system_instruction=_SYSTEM_INSTRUCTION),
        )
    return OpenAILLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        settings=OpenAILLMService.Settings(system_instruction=_SYSTEM_INSTRUCTION),
    )


# --- provider TLS pre-warm + readiness flip (background) -----------------
_PREWARM_TARGETS = [
    ("deepgram", "https://api.deepgram.com/v1/projects",
     {"Authorization": f"Token {os.getenv('DEEPGRAM_API_KEY', '')}"}),
    ("groq" if GROQ_API_KEY else "openai",
     "https://api.groq.com/openai/v1/models" if GROQ_API_KEY
     else "https://api.openai.com/v1/models",
     {"Authorization": f"Bearer {GROQ_API_KEY or os.getenv('OPENAI_API_KEY', '')}"}),
    ("cartesia", "https://api.cartesia.ai/",
     {"X-API-Key": os.getenv("CARTESIA_API_KEY", "")}),
]


def _prewarm_then_ready():
    STATE["phase"] = "pre-warming provider TLS"
    for name, url, headers in _PREWARM_TARGETS:
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                STATE["prewarm"][name] = {"ms": round((time.time() - t0) * 1000), "http": resp.status}
        except urllib.error.HTTPError as e:
            # 4xx still did DNS + TCP + TLS — that's the warmth we wanted
            STATE["prewarm"][name] = {"ms": round((time.time() - t0) * 1000), "http": e.code}
        except Exception as e:
            STATE["prewarm"][name] = {"ms": round((time.time() - t0) * 1000), "error": str(e)[:80]}
    _T["tls_warm"] = time.time()

    STATE["phase"] = "waiting for runner HTTP"
    while True:
        try:
            with socket.create_connection(("127.0.0.1", RUNNER_PORT), timeout=1):
                break
        except OSError:
            time.sleep(0.2)
    _T["runner_up"] = time.time()
    STATE["phase"] = "ready"
    STATE["ready"] = True
    logger.info(f"WARMUP COMPLETE — slot is hot. breakdown: {json.dumps(_timings())}")
    logger.info(f"prewarm results: {json.dumps(STATE['prewarm'])}")


threading.Thread(target=_prewarm_then_ready, daemon=True).start()


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    logger.info("Starting bot")

    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))

    # TTS: Deepgram Aura by default — Cartesia's free tier caps at 2
    # CONCURRENT syntheses (a limit idle-connection probes don't see), which
    # a 10-session burst slams into. Aura verified at 12/12 simultaneous.
    # TTS_PROVIDER=cartesia restores the quickstart's original voice.
    if os.environ.get("TTS_PROVIDER", "deepgram") == "deepgram":
        tts = DeepgramTTSService(
            api_key=os.getenv("DEEPGRAM_API_KEY"),
            voice="aura-2-thalia-en",
        )
    else:
        tts = CartesiaTTSService(
            api_key=os.getenv("CARTESIA_API_KEY"),
            settings=CartesiaTTSService.Settings(
                voice="71a7ad14-091c-4e8e-a314-022ece01c121",  # British Reading Lady
            ),
        )

    llm = _build_llm()

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=_take_vad()),
    )

    pipeline = Pipeline(
        [
            transport.input(),  # Transport user input
            stt,
            user_aggregator,  # User responses
            llm,  # LLM
            tts,  # TTS
            transport.output(),  # Transport bot output
            assistant_aggregator,  # Assistant spoken responses
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
    )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"Client connected (call #{STATE['calls']})")
        # Kick off the conversation. Default: a canned TTS greeting — the
        # standard voice-product pattern that takes the LLM's variable TTFB
        # (0.2-2.5s on Groq's free tier) off the first-audio path. The LLM
        # handles everything from the first user utterance on.
        # GREETING_MODE=llm restores the quickstart's LLM-generated greeting.
        if os.environ.get("GREETING_MODE", "canned") == "canned":
            await task.queue_frames([
                TTSSpeakFrame("Hello! I'm your assistant. How can I help you today?")
            ])
        else:
            context.add_message(
                {"role": "developer", "content": "Say hello and briefly introduce yourself."}
            )
            await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)

    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Main bot entry point for the bot starter."""
    # This slot is taken the moment the runner hands us a connection.
    STATE["busy"] = True
    STATE["calls"] += 1

    transport_params = {
        "daily": lambda: DailyParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
        ),
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
        ),
    }

    try:
        transport = await create_transport(runner_args, transport_params)
        await run_bot(transport, runner_args)
    finally:
        STATE["busy"] = False
        if EXIT_AFTER_CALL:
            # One container, one conversation: exit and let the platform
            # restart us; we re-warm off the caller's path.
            logger.info("Call ended — exiting so the slot restarts fresh")
            threading.Timer(1.0, os._exit, args=(0,)).start()


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
