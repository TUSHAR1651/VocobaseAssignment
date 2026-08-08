"""One headless voice session: request a slot, connect WebRTC, stamp the
moment the bot actually speaks.

The measured number is exactly what the assignment demands: time from the
POST that starts the session to the first non-silent audio frame received.
Not container-running, not health-check-green — audio out.
"""

import asyncio
import time
from dataclasses import dataclass, field

import aiohttp
import numpy as np
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioStreamTrack  # base class emits silence


@dataclass
class SessionResult:
    idx: int
    phase: str
    slot: str | None = None
    t_first_audio_s: float | None = None
    error: str | None = None
    events: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.t_first_audio_s is not None


async def _wait_ice_complete(pc: RTCPeerConnection):
    if pc.iceGatheringState == "complete":
        return
    done = asyncio.Event()

    @pc.on("icegatheringstatechange")
    def _on_state_change():
        if pc.iceGatheringState == "complete":
            done.set()

    await done.wait()


async def run_session(
    idx: int,
    phase: str,
    dispatcher_url: str,
    stop: asyncio.Event,
    rms_threshold: float = 300.0,
    first_audio_timeout: float = 150.0,
    direct_offer_url: str | None = None,
) -> SessionResult:
    """Start a session, wait for first audio, then hold until `stop` is set.

    With direct_offer_url the dispatcher is skipped (local smoke testing
    against a single bot); timing then starts at the offer POST.
    """
    result = SessionResult(idx=idx, phase=phase)
    t0 = time.monotonic()
    pc = RTCPeerConnection()
    first_audio = asyncio.Event()

    try:
        # 1. Ask the dispatcher for a warm slot (t0 already stamped).
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=10)
        ) as http:
            if direct_offer_url:
                lease = {"slot": "direct", "offer_url": direct_offer_url}
            else:
                async with http.post(f"{dispatcher_url}/session") as resp:
                    if resp.status != 200:
                        result.error = f"dispatcher {resp.status}: {await resp.text()}"
                        return result
                    lease = await resp.json()
            result.slot = lease["slot"]
            result.events["dispatcher_s"] = round(time.monotonic() - t0, 3)

            # 2. WebRTC: send silence (a quiet caller), listen for bot audio.
            pc.addTrack(AudioStreamTrack())

            @pc.on("track")
            def _on_track(track):
                if track.kind != "audio":
                    return

                async def _listen():
                    while not first_audio.is_set():
                        frame = await track.recv()
                        samples = frame.to_ndarray().astype(np.float32)
                        rms = float(np.sqrt(np.mean(samples**2)))
                        if rms > rms_threshold:
                            result.t_first_audio_s = round(time.monotonic() - t0, 3)
                            first_audio.set()
                    # keep draining so the jitter buffer never backs up
                    while not stop.is_set():
                        await track.recv()

                asyncio.ensure_future(_listen())

            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)
            await _wait_ice_complete(pc)

            async with http.post(
                lease["offer_url"],
                json={"sdp": pc.localDescription.sdp, "type": "offer"},
            ) as resp:
                if resp.status != 200:
                    result.error = f"offer {resp.status}: {await resp.text()}"
                    return result
                answer = await resp.json()
            result.events["answer_s"] = round(time.monotonic() - t0, 3)

        await pc.setRemoteDescription(
            RTCSessionDescription(sdp=answer["sdp"], type=answer["type"])
        )

        # 3. The number that matters.
        try:
            await asyncio.wait_for(first_audio.wait(), timeout=first_audio_timeout)
        except asyncio.TimeoutError:
            result.error = f"no audio within {first_audio_timeout}s"
            return result

        # 4. Stay on the line — the test requires every session kept alive.
        await stop.wait()
        return result

    except Exception as e:  # noqa: BLE001 — harness must report, not crash
        result.error = f"{type(e).__name__}: {e}"
        return result
    finally:
        await pc.close()
