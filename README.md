# Vocobase assignment — cold start on a self-hosted voice bot fleet

Self-hosted deployment of the [pipecat-quickstart](https://github.com/pipecat-ai/pipecat-quickstart)
voice bot that keeps **p95 time-to-first-audio under 5 seconds** through a burst that
exhausts steady-state capacity — without paying for a dedicated cloud task per warm slot.

## The approach (and what was rejected)

**Chosen: a pre-warmed container pool on shared VMs.**
The bot's heavy work (STT/LLM/TTS) happens in Deepgram's, OpenAI's and Cartesia's clouds;
the bot process itself just orchestrates audio and API calls. So a conversation slot does not
need a dedicated machine — it needs a dedicated *container*. We pack 10 fully-warmed
single-conversation containers per small VM. A dispatcher hands callers **only** slots that
are hot (imports done, VAD model in memory, provider TLS pre-warmed). Boot and warmup still
exist — they just run *behind* the pool, never in front of a caller.

**LLM note:** the quickstart ships wired to OpenAI, whose API now requires prepaid billing.
We run the same OpenAI-compatible pipeline against **Groq's free tier**
(`llama-3.1-8b-instant`, `GROQ_API_KEY` set ⇒ pipecat's `GroqLLMService`); set
`OPENAI_API_KEY` and unset `GROQ_API_KEY` to switch back. Groq's faster first-token
latency slightly *helps* time-to-first-audio; nothing in the infrastructure changes.

Considered and rejected:
- **More dedicated-task spares (the status quo):** works, but idle cost scales linearly at
  full-task price; it is exactly the "expensive bet" the brief rejects.
- **Kubernetes with over-provisioned nodes:** same idea as ours with far more moving parts
  than 20 slots justify.
- **Fly.io suspended machines (resume ~1s, near-zero idle cost):** elegant, but leans on one
  vendor's magic and is close to "managed hosting solves it for you."
- **Process pre-fork:** milliseconds to clone a warm process, but sacrifices container
  isolation and complicates operations.

## Where the time actually goes (measured)

Local measurements on the dev machine (Apple M-series; droplet numbers to be added):

| Stage | Cold (first run) | Warm bytecode cache |
|---|---|---|
| pipecat core import | **18.7 s** | 1.2 s |
| remaining pipeline imports | **5.7 s** | 1.1 s |
| Silero VAD model load (bundled onnx, no download) | 0.05–0.1 s | 0.09 s |
| provider TLS pre-warm (3 providers, parallel-ish) | — | ~0.7–5 s (first Deepgram call slow) |
| runner HTTP up | — | <0.01 s |
| **total to ready** | ~25 s | **8.1 s** |

The headline: **the “20 seconds” is Python imports, not model loading.** The Silero
weights ship inside the pipecat package as a small onnx file. Byte-compiling at image build
(`UV_COMPILE_BYTECODE=1`) moves most of the import cost to build time.
None of this matters to a caller, because all of it happens before a slot is marked ready.

Container (image built with precompiled bytecode, laptop, no API keys —
`results/container-startup-local-nokeys.json`):

| Stage | Time |
|---|---|
| `docker run` → interpreter | ~1.7 s (exec) + docker overhead |
| pipecat imports (precompiled) | 4.1 s |
| VAD model load | 0.12 s |
| provider TLS pre-warm | 3.4 s (Deepgram slow-rejects an empty key; real key is faster) |
| **`docker run` → `/ready` (wall clock)** | **14.7 s** |

That 14.7s is the **pool refill time** — always off the caller's path.

<!-- TODO: repeat on the droplet with real keys -->

The layered picture, before vs. after this design:

| | slot creation | on the caller's path? |
|---|---|---|
| VM provision (~90s class) | Terraform `droplet_count` | never — far behind the pool |
| container start → warm (~15s class) | `--restart=always` after each call | never — dispatcher gates on `/ready` |
| session setup (~1-2s class) | WebRTC handshake + LLM + TTS first chunk | yes — the only thing that is |

## Architecture

```
caller/harness ──POST /session──> dispatcher (:8000, vm-1)
                                     │ polls /ready + /status (VPC, 1s)
                                     ▼
             vm-1 (e2-standard-2, GCP)        vm-2 (e2-standard-2, GCP)
             bot-1..bot-10 containers          bot-1..bot-10 containers
             ports 8101-8110 (webrtc)          ports 8101-8110 (webrtc)
                   8201-8210 (control)               8201-8210 (control)
```

- One container = one conversation (the assignment's core property, preserved).
- A container **exits after its call**; `--restart=always` brings it back and it re-warms
  off the caller's path. `/ready` is honest: 200 only when the slot can speak within ~2s.
- Sized for the test: 20 slots ⇒ 10 busy at steady state + 10 free-warm for the burst.

## Repository map

| Path | What it is |
|---|---|
| `bot/bot.py` | warm-slot bot (staged warmup, `/ready`, `/status`, exit-after-call). Diff against `bot/bot_original.py`. |
| `bot/Dockerfile` | python:3.12-slim + uv-locked deps + build-time bytecode compile |
| `dispatcher/` | FastAPI slot leaser — the only door callers walk through |
| `harness/` | headless aiortc client: times POST-> first non-silent audio frame; burst runner |
| `harness/check_provider_limits.py` | step-0 risk check: can the free tiers hold 20 concurrent connections? |
| `infra/` | Terraform (GCP): 2 VMs, startup-script (docker + 10 warm bots each), firewall, dispatcher provisioning |
| `scripts/` | build/push images, local startup measurement, **teardown** |

## Runbook

```bash
# 0. one-time — terraform (brew-core no longer ships it; grab the binary)
curl -sLO "https://releases.hashicorp.com/terraform/1.15.8/terraform_1.15.8_darwin_arm64.zip" \
  && unzip -oq terraform_1.15.8_darwin_arm64.zip terraform && mv terraform ~/.local/bin/
cp bot/env.example bot/.env             # fill the 3 API keys
cd harness && uv run check_provider_limits.py --n 20   # provider concurrency risk check

# 1. measure locally (results/startup-local.jsonl)
./scripts/measure_startup.sh

# 2. images
docker login ghcr.io -u <gh-user>       # PAT with write:packages
./scripts/build_and_push.sh <gh-user>   # then make the two packages public

# 3. infra (GCP free trial; auth once via browser)
gcloud auth application-default login
cd infra && cp terraform.tfvars.example terraform.tfvars  # fill in
terraform init && terraform apply       # outputs dispatcher_url
# wait ~3-4 min for startup-script + warmup, check: curl <dispatcher_url>/slots

# 4. the section-5 test
cd ../harness
uv run run_test.py --dispatcher <dispatcher_url> --steady 1 --burst 0   # smoke
uv run run_test.py --dispatcher <dispatcher_url>                        # the real thing

# 5. BILLING SAFETY — always, immediately after recording results
./scripts/teardown.sh
```

## Test results (section 5)

<!-- TODO: paste the 10 burst values, median, p95, plus the results CSV -->

## Cost

Prices from GCP's public pricing, us-central1 on-demand (verify at apply time; the
free-trial credit makes actual spend $0):

| | steady 10 concurrent | at 100 concurrent |
|---|---|---|
| VMs | 2 × e2-standard-2 ≈ **$0.134/hr** (~$98/mo list) | ~12 × e2-standard-2 ≈ **$0.80/hr** |
| per warm slot | ≈ $0.0067/hr (20 slots share 2 VMs) | same slope |
| idle share (10 spare slots) | ≈ $0.067/hr | policy choice (e.g. 10-15 spares ≈ $0.07-0.10/hr) |

Reference point: a dedicated 1 vCPU / 2 GB Fargate task is ≈ $0.049/hr, so ten dedicated
warm spares alone cost ≈ $0.49/hr — more than five times our entire 20-slot fleet.

<!-- TODO: finalize arithmetic with the actual droplet size chosen after memory measurement -->

## What breaks first

1. **A burst larger than the free-warm pool.** Refill has two speeds: container restart on an
   existing VM (~15-30s, off-path) and adding a VM (~90s+, Terraform `vm_count`). A second
   10-session burst inside that window hits the dispatcher's honest 503. Same cliff as the
   original design — pushed further out and ~10× cheaper to push further still.
2. **Provider free-tier concurrency caps** — the walls belong to Deepgram/Cartesia/OpenAI,
   not our infra; measured by `check_provider_limits.py`.
3. **Dispatcher is a SPOF** (single process, in-memory state). Fine for the assignment;
   production wants leases in Redis and 2 replicas behind a load balancer.
4. **VM blast radius:** one VM dying takes 10 slots at once.

## With more time

- Autoscaling loop that drives `droplet_count` from pool pressure (the current design scales
  by editing a variable).
- Pre-open provider websockets per slot (Deepgram/Cartesia sessions), shaving ~0.5-1s more.
- Slot readiness gated on a real synthetic call, not just TLS pre-warm.
- Dispatcher HA + Redis leases; per-slot metrics scraped to Prometheus.

## Demo video

<!-- TODO: link -->
