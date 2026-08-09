# Vocobase assignment — cold start on a self-hosted voice bot fleet

Self-hosted deployment of the [pipecat-quickstart](https://github.com/pipecat-ai/pipecat-quickstart)
voice bot that keeps **p95 time-to-first-audio under 5 seconds** through a burst that
exhausts steady-state capacity — without paying for a dedicated cloud task per warm slot.

## Before → after: what actually changed

| | Vocobase's design (the brief) | This design (as tested) |
|---|---|---|
| a "slot" is | a dedicated Fargate task (own vCPU+RAM, billed 24/7) | one container among 10 on a shared VM |
| cost of a warm spare | $0.049/hr — same as a working bot | $0.007–0.027/hr — a RAM slice (0.4% CPU / 185 MB idle) |
| routing | load balancer distributes blindly; busy bots reject and retry | dispatcher leases only slots that are **warm and free** |
| "ready" means | health check green | *can produce first audio within ~2s* (imports done, VAD in memory, provider TLS warm) |
| where the boot lives | on the caller's path once spares run out (90s of silence) | never on the caller's path — containers re-warm behind the pool (~35s), VMs are added behind it (~3min) |
| app warmup (~20s of Python imports) | paid per cold start, in front of callers | paid at container start + mostly moved to image build (bytecode precompile) |
| burst of 10 at capacity | pool drains → next callers wait ~95s | all 10 land warm → **p95 1.32s** |
| deeper burst protection | linear cost at full-task price | near-free until active-call CPU binds |

The core mechanism is unchanged from the brief — warm spares consumed in front, refilled
behind. What changed is the **unit economics of a spare**: measured idle cost is ~100×
below active cost, so the design separates them (RAM-cheap warm slots, CPU-priced active
calls) instead of renting a full dedicated task for both.

### Before: the design in the brief

```mermaid
flowchart LR
    C[caller] --> LB["load balancer<br/>(blind — doesn't know who's free)"]
    LB -->|"try a task; busy → reject, retry"| POOL

    subgraph POOL["AWS Fargate — one dedicated task per slot"]
        B["10 tasks: on calls"]
        S["2 tasks: warm spares<br/>($0.049/hr each, idle)"]
        BOOT["1 task: booting<br/>~90s"]
    end

    CTRL["controller<br/>desired = busy + spares"] -->|scale up / down| POOL
    POOL -.->|"heartbeats (TTL)"| ST[(state store)]
    ST --> CTRL

    style S fill:#f5e6c8,stroke:#c17110
    style BOOT fill:#dce7f2,stroke:#3d6c9e,stroke-dasharray: 5 5
```

**Its failure mode (what the burst test triggers):** calls 11–12 land on the two spares;
call 13 arrives to an empty pool and waits out detection **plus the full 90s boot — in
silence.** The fix of "more spares" costs $0.049/hr *each*, forever.

### After: this solution

```mermaid
flowchart LR
    C["caller / harness"] -->|"1 · POST /session"| D["dispatcher<br/>leases only warm + free slots<br/>pool dry → honest 503"]
    D -->|"2 · here's your slot"| C
    C ==>|"3 · WebRTC — first audio ≈1.2s"| S4

    subgraph VM1["vm-1 · e2-standard-8 ($0.27/hr)"]
        A1["10 warm bot containers<br/>idle: 0.4% CPU · 185MB each<br/>active: ~0.35 vCPU"]
    end
    subgraph VM2["vm-2 · e2-standard-8 ($0.27/hr)"]
        S4["bot container<br/>(pre-warmed slot)"]
        A2["9 more warm slots"]
    end

    D -.->|"polls /ready + /status every 1s (VPC)"| VM1
    D -.-> VM2

    REFILL["call ends → container exits →<br/>docker restarts it → re-warms ~35s<br/>ALWAYS OFF THE CALLER'S PATH"] -.-> VM2
    GROW["fleet growth: terraform vm_count+1<br/>≈3 min, behind the pool"] -.-> VM1

    style S4 fill:#f5e6c8,stroke:#c17110
    style REFILL fill:#dcefe2,stroke:#2f7d4f
    style GROW fill:#dce7f2,stroke:#3d6c9e,stroke-dasharray: 5 5
```

### The one structural change, side by side

```mermaid
flowchart LR
    subgraph B4["BEFORE — burst has drained the pool"]
        direction LR
        c1["call arrives<br/>t=0"] --> bb["container boot<br/>provision · pull · warm<br/>≈90–115s ON the caller's path"] --> t1["bot speaks<br/>t ≈ 95s ✗"]
    end
    subgraph AF["AFTER — same moment, this design"]
        direction LR
        c2["call arrives<br/>t=0"] --> ws["warm slot<br/>already hot"] --> t2["bot speaks<br/>t ≈ 1.2s ✓"]
        ob["boot + warmup<br/>run behind the pool"] -.->|refills| ws
    end

    style bb fill:#f4dcd6,stroke:#b23f2e
    style ws fill:#f5e6c8,stroke:#c17110
    style t2 fill:#dcefe2,stroke:#2f7d4f
    style t1 fill:#f4dcd6,stroke:#b23f2e
    style ob fill:#dce7f2,stroke:#3d6c9e,stroke-dasharray: 5 5
```

The 90-second boot never got faster — **it got moved**. Every viable answer to this
assignment is some way of making that same move; ours makes the moved-to place
(a standing warm pool) cheap enough to keep deep.

### The cost arithmetic, shown

```text
BEFORE — every warm spare is a dedicated Fargate task (1 vCPU + 2 GB):

  one task-hour        = 1 × $0.04048 (vCPU) + 2 × $0.004445 (GB)  = $0.0494/hr
  10 warm spares       = 10 × $0.0494                              = $0.49/hr  ≈ $356/month
  each additional spare: +$0.0494/hr, around the clock, forever


AFTER — slots share VMs (e2-standard-8: 8 vCPU / 32 GB = $0.268/hr on-demand):

  fleet as tested      = 2 VMs × $0.268                            = $0.536/hr for 20 slots
  cost per slot        = $0.536 ÷ 20                               = $0.027/hr
  idle capacity        = 10 spare slots × $0.027                   = $0.27/hr  ≈ $193/month   (−45%)

  and spares are RAM-bound (185 MB each), so packed as pure standby:
  40 slots per VM      → $0.268 ÷ 40                               = $0.0067/hr per spare     (−86%)


AT 100 CONCURRENT:

  before:  100 busy tasks = 100 × $0.0494                          = $4.94/hr  + spares on top
  after:   active CPU needed = 100 calls × 0.35 vCPU               = 35 vCPU
           provisioned: 10 × e2-standard-8 (80 vCPU, roomy)        = $2.68/hr
           — including 100 warm spares; tighter packing lands under $1.9/hr
```

The shape of the argument, in one sentence: **the old design prices a spare like a
worker; this design prices a spare like what it actually is — 185 MB of sleeping RAM —
and prices the worker (0.35 vCPU per active call) only while it works.**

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

Measured again on the cloud VMs with real keys (`e2-standard-8`, image pre-pulled):
**container start → `/ready` ≈ 6 s** (imports 4.5 s precompiled, VAD 0.14 s, TLS prewarm
0.6 s), and a full 10-container refresh on one VM reaches 20/20 pool-warm in **~15-35 s**.
Per-call runtime cost, measured under load: **~0.35 vCPU per active call**; an idle warm
slot is **0.4% CPU / 185 MB** — that asymmetry is the whole economics of the design.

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

Run from the in-region harness VM (`vocobase-harness`, us-central1 — real deployments
serve callers from nearby ingress; an intercontinental caller adds pure network RTT that
says nothing about the system). Raw data: `results/burst-20260808-205711.csv`.

Setup: 10 steady sessions started and held (system at capacity, all first-audio 0.54-1.63s).
Then 10 burst sessions fired back-to-back, all kept alive:

| burst session | slot | first audio (s) |
|---|---|---|
| 11 | vm2-s1 | 1.295 |
| 12 | vm2-s2 | 1.342 |
| 13 | vm2-s3 | 1.219 |
| 14 | vm2-s4 | 1.028 |
| 15 | vm2-s6 | 1.149 |
| 16 | vm2-s5 | 1.188 |
| 17 | vm2-s7 | 1.117 |
| 18 | vm2-s8 | 0.910 |
| 19 | vm2-s9 | 1.234 |
| 20 | vm2-s10 | 1.224 |

**median = 1.204 s · p95 = 1.321 s · PASS (p95 < 5 s) with ~3.7 s headroom.**
20/20 sessions connected; zero failures; every burst call landed on a pre-warmed slot.

For honesty: the same test measured from a laptop in India adds ~1.5-2 s of
intercontinental RTT per session (single-call sample: 3.5 s) — still passing, but that
number measures the ocean, not the design.

## How we got there (three failed rounds, each worth more than the pass)

1. **Round 0 — silence.** First cloud call connected but produced no audio: pipecat's dev
   runner creates its WebRTC handler with **no STUN server**, so behind GCP's 1:1 NAT the
   bot advertised only its internal `10.x` address. Fix: monkeypatch a STUN server into the
   handler (`bot.py`), so the bot offers its public server-reflexive candidate.
2. **Round 1 — CPU starvation.** On 2-vCPU VMs, latencies climbed 5.9→9.9 s and then calls
   starved entirely. Measured: an **idle warm bot costs 0.4% CPU / 185 MB**, but an **active
   call costs ~0.35 vCPU** (Opus, VAD, resampling). 10 active calls on 2 vCPUs was 2×
   oversubscribed. Fix: `e2-standard-8` hosts. Lesson: *capacity-plan for concurrent active
   calls; warm slots are nearly free.*
3. **Round 2 — provider concurrency wall.** 6/10 burst sessions died with Cartesia's
   *"concurrency limit of 2"*. Our step-0 checker had held 20 idle websockets successfully —
   Cartesia meters **active syntheses**, not connections: a false negative that only a true
   burst exposed. Fix: switch TTS to **Deepgram Aura** (verified **12/12 truly simultaneous
   syntheses**); Cartesia remains available via `TTS_PROVIDER=cartesia`.
4. Also removed from the first-audio path: the LLM. The greeting is a **canned TTS line**
   (the standard voice-product pattern) because Groq's free-tier first-token time swings
   0.2-2.5 s; the LLM serves every turn after the greeting. `GREETING_MODE=llm` restores
   the quickstart behaviour — expect p95 to rise by roughly Groq's TTFB variance.

## Cost

Prices from GCP's public pricing, us-central1 on-demand. Sizing follows the measured
**0.35 vCPU per active call** (not slot count — idle slots are nearly free):

| | steady 10 concurrent (as tested) | at 100 concurrent |
|---|---|---|
| bot hosts | 2 × e2-standard-8 ≈ **$0.54/hr** (~$392/mo list) | ~10 × e2-standard-8 ≈ **$2.68/hr** |
| capacity | 20 slots: 10 busy + 10 warm spares | 200 slots: 100 busy + 100 warm |
| **idle capacity** (the assignment's number) | 10 spare slots ≈ half the fleet ≈ **$0.27/hr** | 100 spares ≈ **$1.34/hr**, or trim spares to ~30 (one burst-window's worth) ≈ $0.40/hr |
| reference: dedicated Fargate task per slot | 10 spares ≈ $0.49/hr idle | 100 busy + spares ≈ $5.4+/hr |

Two honest notes: (1) the e2-standard-8 sizing buys *active-call* headroom — a fleet that
is mostly idle can pack far more warm spares per VM (RAM-bound, ~40/VM) and gate actual
call admission per host, making deep spare pools even cheaper; (2) the test ran ~2 hours of
infra at ≈ $0.67/hr including the harness VM — total spend under $1.5, then torn down.

Reference point: a dedicated 1 vCPU / 2 GB Fargate task is ≈ $0.049/hr, so ten dedicated
warm spares alone cost ≈ $0.49/hr — more than five times our entire 20-slot fleet.

<!-- TODO: finalize arithmetic with the actual droplet size chosen after memory measurement -->

## What breaks first

1. **Provider concurrency caps — and we hit one.** Cartesia's free tier allows 2 concurrent
   syntheses and killed 6/10 burst sessions before we switched TTS to Deepgram Aura. The
   next such wall is whatever Aura's and Groq's real burst ceilings are (verified to 12
   simultaneous; not verified to 100). At scale these are *contractual* limits, not
   engineering ones — and idle-connection probes won't reveal them; only real bursts do.
2. **A burst larger than the free-warm pool.** Refill has two speeds: container restart on
   an existing VM (~15-35s, off-path) and adding a VM (~90s+, Terraform `vm_count`). A
   second 10-session burst inside that window hits the dispatcher's honest 503. Same cliff
   as the original design — pushed further out and far cheaper to push further still.
3. **Dispatcher is a SPOF** (single process, in-memory leases). Fine for the assignment;
   production wants leases in Redis and 2 replicas behind a load balancer.
4. **VM blast radius:** one VM dying takes 10 slots at once.
5. **Security posture is assignment-grade:** WebRTC/dispatcher ports open to the world
   (they are the product surface), SSH is key-only but not IP-restricted
   (`ssh_source_cidr`-style tightening is a one-line change), slot control ports are
   VPC-internal only.

## The autoscaler we'd add (designed to work, deliberately not implemented)

Fleet growth today is `vm_count` in Terraform (manual, ~3 min to serving). The controller
that would automate it is a small loop — it could live inside the dispatcher, which
already knows every slot's state:

```
every 15s:
  free_warm  = slots that are ready ∧ not busy ∧ not leased     # dispatcher already tracks this
  active     = slots currently on calls
  vm_target  = clamp(ceil((active + SPARE_TARGET) / SLOTS_PER_VM), MIN_VMS, MAX_VMS)

  if free_warm <= SPARE_TARGET and vm_target > vm_now:
      add a VM now                    # ~3 min until its 10 slots are warm
  if vm_target < vm_now for 10+ consecutive minutes:
      drain one VM                    # stop leasing its slots → wait for its calls
      delete it when fully idle       # to end → then remove (never drops a live call)
```

with `SPARE_TARGET = 10` (one full burst), `MIN_VMS = 2`, `SLOTS_PER_VM = 10`. Scale-up
actions are just the cloud API call Terraform makes (`instances.insert` with the same
startup script); new slots self-register warmth via `/ready`, so the dispatcher needs no
coordination beyond an updated slot list.

Why each knob sits where it does:

- **Scale up when free-warm slots ≤ 10** (one full burst), *not* at near-exhaustion: a new
  VM has a ~3-minute blind window (boot + pull + warm), and the spares remaining at trigger
  time are the only thing protecting callers during it.
- **Scale down only after utilization stays low for 10+ minutes**, and only by *draining*
  (stop leasing the VM's slots → wait for its calls to end → delete). Anything faster
  either thrashes on oscillating traffic or hangs up live callers.
- **Hard `max_vms` cap and no scaling on correlated failures**: a provider outage marks
  many bots failed at once; a naive "failed = load" trigger would spawn billed VMs forever
  into the same outage (we watched Cartesia fail 6 bots simultaneously — real risk).
- **Minimum 2 VMs** for blast radius, always.

We chose not to implement this for the assignment: a controller holding VM create/delete
credentials is a critical component whose failure modes (leaked VMs, silent
under-provisioning, double-runs) need real soak testing — a half-tested autoscaler is
worse than a documented manual knob. The trade we accepted: ~$0.27/hr of standing spare
capacity instead of an unattended program with billing powers.

## With more time
- Separate *warm-slot density* from *active-call admission*: pack ~40 RAM-cheap warm slots
  per VM, cap active calls per host at CPU capacity — deep spare pools at near-zero cost.
- Slot readiness gated on a periodic synthetic call (true end-to-end), not just TLS pre-warm.
- Dispatcher HA + Redis leases; per-slot metrics to Prometheus; provider-limit canaries
  that do real burst syntheses, not idle connections.
- A regional ingress story (telephony gateway per region) so the in-region measurement is
  the universal caller experience.

## Demo video

<!-- TODO: link -->
