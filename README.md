# ✦ Lyra Charm — Open-Source Wearable AI Companion

<p align="center">
  <img src="docs/images/lyra_hero_concept.jpg" alt="Lyra Charm Studio Concept — Gemini AI Pro, Local Gemma, and Antigravity Handoff" width="840" />
</p>

## Why I Built Lyra Charm

I wanted a pocket-sized, voice-first wearable AI companion inspired by the **$299 Meta Muse Charm** — something I could clip to a lanyard, tap the screen to talk to, and get instant spoken answers and crisp visual cards on a round AMOLED display — **without** being locked into a single closed cloud vendor, **without** any soldering, and for **~$78 total in off-the-shelf hardware**.

**Lyra Charm** is the full open-source hardware + software ecosystem I built to make that real:

- **100% buttonless touchscreen voice controls (up to 5 minutes continuous recording):** Designed for the 3D-printed Constellation Capsule — **tap Lyra's avatar / glowing Mic badge** to start speaking continuously for **up to 5 minutes (`5:00`)** (`16 kHz` mono compressed on the fly with **4-bit IMA-ADPCM** into 8 MB OPI PSRAM, live 12-bar audio level meter, and `m:ss / 5:00` timer), tap **`SEND`** (or upper card) to send or **`CANCEL`** to discard, tap the bottom Mode Pill to switch brains, and tap a dark screen to wake from dormant sleep *(physical `BOOT` / `PWR` side buttons still work identically when uncased)*.
- **Fast, private local intelligence at home (`Local Gemma`):** Short everyday questions, voice timers, unit conversions, and private notes run 100% locally on your own desktop via **Ollama + `gemma4:12b`** at zero cloud cost.
- **Full cloud intelligence anywhere (`Gemini AI Pro`):** Complex reasoning, live web search (**Google Search Grounding**), live weather cards, Google Workspace lookups (Calendar, Drive, Tasks, Gmail), and warm conversational speech powered by **`gemini-4-helium`** and Gemini Live's **`Ursa`** voice — with automatic **Direct Cloud fallback** so **Gemini AI Pro keeps working even when your home PC or Tailscale tunnel is offline**, and a **lossless framed Pixel 5G ↔ BLE 5.0 voice relay** (with automatic off-Wi-Fi activation and zero Wi-Fi Hotspot or Bluetooth Tethering needed on the go).
- **Agentic workflow handoffs (`Antigravity`):** Multi-step coding, repository debugging, and research tasks queue safely into a persistent SQLite **Antigravity Harness** and dispatch straight to your desktop agent sidebar.
- **Zero-soldering hardware in a custom 3D-printed capsule:** Built on the **Waveshare `ESP32-S3-Touch-AMOLED-1.75-B`** (466×466 round AMOLED, dual-mic ES7210, ES8311 speaker codec, AXP2101 PMU, 8 MB OPI PSRAM) housed in a custom parametric **Constellation Capsule** with a dual-loop lanyard mount. *(Real-world print note: the recessed `BOOT` / `PWR` side buttons cannot be pressed through the printed shell — which is why Lyra runs 100% via touchscreen tap controls — and assembling the printed shell needed a small trim in the internal plastic for the speaker wires plus a touch of super glue, after which everything worked great!)*

---

## System Architecture

```mermaid
flowchart LR
    Charm["Lyra ESP32-S3 Charm<br/>1.75-inch AMOLED · Dual Mic · Speaker<br/>Buttonless Touch 5-min Voice · BLE 5.0 · Wi-Fi"]

    subgraph Phone["On-the-Go Phone Companion"]
        Pixel["Android Companion App<br/>Lossless Framed BLE 5.0 Relay · Auto On/Off<br/>Cellular-Direct 5G · Zero Hotspot or BT Tethering"]
    end

    subgraph HomePC["Home Linux PC"]
        Bridge["lyra-bridge FastAPI and SQLite<br/>Smart Router · Spend Guard · Per-Mode 6-Turn Memory<br/>Timers · Google OAuth2 Connectors"]
        Ollama["Local Ollama<br/>gemma4:12b"]
        AGY["Antigravity Harness<br/>Desktop Sidebar or CLI"]
        Funnel["Tailscale Funnel HTTPS<br/>256-bit X-Lyra-Token Auth"]
    end

    subgraph Cloud["Google Cloud"]
        Gemini["Gemini 4 Helium<br/>Google Search Grounding<br/>Ursa to Aoede TTS Cascade"]
        Workspace["Google Workspace APIs<br/>All Calendars · Drive · Tasks · Gmail"]
    end

    Charm -->|"Home Wi-Fi LAN HTTP"| Bridge
    Charm -->|"Away Wi-Fi HTTPS + Token"| Funnel
    Funnel --> Bridge
    Charm -->|"On the Go BLE 5.0 Relay"| Pixel
    Pixel -->|"5G HTTPS + Token"| Funnel
    Charm -.->|"Direct Cloud Fallback when PC Offline"| Gemini
    Bridge -->|"Mint-Teal"| Ollama
    Bridge -->|"Sapphire-Violet"| Gemini
    Bridge -->|"OAuth2 Auto-Refresh"| Workspace
    Bridge -->|"Gold-Magenta"| AGY
```

---

## Voice Controls & Glanceable AMOLED Cards

### 100% Buttonless Touchscreen Controls (Capsule-Ready)

Every interaction works directly on the circular 1.75-inch AMOLED touchscreen — no recessed side buttons needed inside the 3D-printed Constellation Capsule:

- **Tap Lyra's Avatar / Glowing Mic Badge:** Start voice recording (**up to 5 minutes / `5:00`** continuous `16 kHz` mono **4-bit IMA-ADPCM** capture in 8 MB OPI PSRAM) with a live **12-bar audio level meter** and **`m:ss / 5:00`** timer on screen.
- **Tap `SEND` (lower-right) or Upper Listening Card:** Stop recording and send immediately to the active brain (`Local Gemma`, `Gemini 4 Helium`, or `Antigravity`).
- **Tap `CANCEL` (lower-left):** Discard the recording cleanly without sending.
- **Tap Bottom Mode Pill (`< LOCAL GEMMA >` / `< GEMINI AI PRO >` / `< ANTIGRAVITY >`):** Switch cleanly between Lyra's three brain modes.
- **Tap Amber `TIMER m:ss` Pill:** Reopen an active background timer card with on-screen **`HIDE`** and **`CANCEL`** touch buttons.
- **Tap Dark Screen (Dormant Sleep):** Wake the AMOLED display instantly without pressing physical buttons.
- **Physical Buttons & Hardware Power-Off:** Physical **`BOOT`** (hold-to-talk / quick-tap) and **`PWR`** still work identically when uncased. Trigger **`⏻ Shutdown`** in the Desktop/Android companion app (or hold **`PWR`** ~6s when uncased) for full AXP2101 hardware power-off overnight — if powered off inside the capsule, **briefly plugging in USB-C** powers the charm right back on.

### Glanceable Circular AMOLED PiP Cards & Relay

- **Glanceable Circular AMOLED PiP Cards:** Every voice turn returns structured circular-AMOLED card metadata (`X-Lyra-Card-Kind`, `X-Lyra-Card-Title`, `X-Lyra-Card-Value`, `X-Lyra-Card-Sub` over HTTP/HTTPS, and `show_card` over BLE/USB-C) that renders cleanly inside the 466×466 round display while Lyra speaks. Standard answer cards (**Weather**, **Local Gemma**, **Gemini**) remain readable for the full **8-second `card_timeout_sec` *after* Lyra finishes speaking**, then auto-return to her animated avatar (or dismiss immediately on screen tap):
  - **Native On-Device ESP32-S3 Timers & Chime (`kind="timer"`, `X-Lyra-Timer-Sec` / `X-Lyra-Timer-Label`):** Spoken requests like *"Set a 2 minute timer for tea"* work across Home LAN, Tailscale HTTPS, and Android 5G BLE relay (zero cloud cost), starting a **native hardware countdown directly on the ESP32-S3** (also mirrored in `lyra-bridge` / Desktop Dashboard). The charm displays a **live ticking countdown card** with on-screen **`HIDE`** and **`CANCEL`** touch buttons (never auto-dismissing after 8s): tap **`HIDE`** (or ask another question like Local Gemma or Gemini Weather) to keep the timer running in the background with an amber **`TIMER m:ss`** pill on Lyra's avatar screen, and tap that **`TIMER m:ss`** pill anytime to reopen the timer card and tap **`CANCEL`** directly on the charm (or cancel by voice with *"Cancel my timer"*). Active timers prevent dormant sleep, and at **`0:00`** the charm wakes the display with a **`TIMER DONE!`** card and plays a **real melodic chime directly on the ES8311 speaker** — even offline or away from home after setting! Tap anywhere to silence.
  - **Local Gemma Cards (`kind="fact"` / `"gemma"`):** Concise factual replies (e.g., *"How many inches are in a foot?"*) render a crisp Mint-Teal **Local Gemma** highlight card (`12 inches` / `1 foot = 12 inches`).
  - **Gemini AI Pro Weather & Knowledge Cards (`kind="weather"` / `"gemini"`):** Live weather queries (e.g., *"What is the weather tonight?"*) use Google Search Grounding + your configured home city to extract a structured Sapphire-Violet **Weather** card (e.g., `Austin Weather` · `58F - Clear` · `Low 43F - Light south breeze`) right on the charm — working across Home LAN, Tailscale HTTPS, Android BLE 5.0 relay, and Direct Cloud fallback.
- **Lossless Framed BLE 5.0 Relay, Locked-Screen Background Service & Auto-Relay on 5G:** Process-wide `LyraBridgeService` (`FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE`) owns the shared BLE 5.0 GATT connection and availability poller, so locking your phone or switching apps never drops the charm (showing a silent **Standby** notification on home Wi-Fi and flipping automatically to **5G ↔ BLE Relay Active** when the charm loses Wi-Fi / `relay_needed: true`, then auto-pausing 10s after rejoining Wi-Fi). During active voice turns (~5–15s), a bounded partial `WakeLock` keeps the CPU awake through **6-byte sequence-framed IMA-ADPCM** upload (`CONNECTION_PRIORITY_HIGH` + windowed selective-repeat ACKs for zero dropped audio packets), cellular-direct **Tailscale Funnel HTTPS** routing (skipping RFC1918 LAN IPs on 5G), and reliable ACKed **`WRITE_TYPE_DEFAULT`** reply streaming — releasing immediately afterward. Tap the one-tap **Background · Unrestricted / Tap to Exempt Doze** pill in the Android app to set *Unrestricted* battery usage so Android Doze never throttles background 5G relay while locked in your pocket.
- **Per-Mode Conversation Memory:** `lyra-bridge` maintains separate 6-turn short-term memory buffers per brain mode (`Local Gemma`, `Gemini AI Pro`, and `Antigravity`) so follow-up questions remember context within a mode without bleeding history when switching models.

---

## Three Brain Modes

Tap the bottom Mode Pill (`< LOCAL GEMMA >` / `< GEMINI AI PRO >` / `< ANTIGRAVITY >`) on the round AMOLED display — or switch from the Desktop or Android companion app — to move seamlessly between Lyra's three brains:

| Mode | AMOLED Aura & Theme | Backend & Model | Best For | Offline / Cascade Behavior |
| :--- | :--- | :--- | :--- | :--- |
| **🌿 Local Gemma** | Mint Emerald → Seafoam Teal (`#10B981` → `#2DD4BF`) | Local **Ollama `gemma4:12b`** on Home LAN / Tailscale | Quick Q&A, math, conversions, private notes, voice timers | Marked `PC / TAILSCALE OFF` when home PC is unreachable; acts as automatic fallback when Gemini hits 429 or monthly spend cap |
| **✨ Gemini AI Pro** | Electric Sapphire → Amethyst Violet (`#4285F4` → `#A855F7`) | **`gemini-4-helium`** + Google Search Grounding + **`Ursa`** → **`Aoede`** → local `edge-tts` voice cascade | Live weather/news/sports, Google Calendar/Drive/Tasks/Gmail, complex multimodal Q&A | **Stays available when Home PC is offline** via Direct ESP32-S3 → Gemini Cloud mode; cascades to Local Gemma on HTTP 429 or Spend Cap |
| **🚀 Antigravity** | Sunset Gold → Cosmic Magenta (`#F59E0B` → `#EC4899`) | Persistent SQLite Queue → **Antigravity Harness** (Desktop Sidebar / CLI) | Multi-step coding, repo refactors, running test suites, background agent work | Queues persistently in SQLite; marked `PC / TAILSCALE OFF` when home PC is unreachable |

---

## Companion Apps & 3D-Printed Enclosure

<table>
  <tr>
    <td width="52%" align="center">
      <img src="docs/images/desktop_dashboard.png" alt="Lyra Charm Manager Desktop App" />
      <br /><sub><strong>Lyra Charm Manager (Linux PySide6)</strong> — USB-C telemetry, 6-tier availability, active timers, Spend Guard &amp; hardware Shutdown</sub>
    </td>
    <td width="48%" align="center">
      <img src="docs/images/constellation_capsule_views.png" alt="Constellation Capsule 3D Printed Enclosure" />
      <br /><sub><strong>Constellation Capsule (Parametric CAD)</strong> — Tool-free 6-point snap-fit shell, dual mic cones, 7-slot speaker grille &amp; recessed QR</sub>
    </td>
  </tr>
</table>

---

## Repository Structure

| Directory / Guide | What's Inside |
| :--- | :--- |
| [`docs/HARDWARE_AND_ASSEMBLY.md`](docs/HARDWARE_AND_ASSEMBLY.md) | Zero-soldering ~$78 BOM with purchase links, **critical battery polarity pin-swap safety guide**, button/touch controls, and 3D-printed enclosure assembly |
| [`docs/AI_BACKENDS_SETUP.md`](docs/AI_BACKENDS_SETUP.md) | Step-by-step setup for **Ollama `gemma4:12b`**, **Google AI Studio & Spend Cap**, **Tailscale Funnel + `X-Lyra-Token`**, **24/7 Google Workspace OAuth2**, and **Antigravity Harness** |
| [`firmware/README.md`](firmware/README.md) | ESP32-S3 C++17 firmware (LVGL 9, 5-min IMA-ADPCM voice capture, BLE 5.0 relay, Direct Gemini fallback, AXP2101 hardware `shutdown`, PlatformIO + native C++17 tests) |
| [`desktop/README.md`](desktop/README.md) | Native Linux **PySide6** Companion App + 24/7 `lyra-bridge` FastAPI daemon (`systemd --user`), 6-tier availability, Spend Guard, `🔑 Re-Auth Gmail`, and `pytest` suite |
| [`android/README.md`](android/README.md) | Kotlin + Jetpack Compose + Material 3 Companion App (foldable-adaptive UI, BLE 5.0 5G voice relay with zero hotspot/tethering, Direct Cloud status, hardware `Shutdown`, JUnit tests) |
| [`enclosure/README.md`](enclosure/README.md) | Parametric **Build123d** CAD generator for the Constellation Capsule, print-ready `.STEP`/`.STL` exports, [`ORDERING_GUIDE.md`](enclosure/ORDERING_GUIDE.md), and 3D mesh tests |
| `shared/` | Single source of truth for the USB-C & BLE NDJSON protocol (`protocol.json`), Cosmic Lyra color/typography tokens (`theme.json`), and Lyra avatar art (`assets/`) |
| `scripts/check_secrets.py` | Automated secret & PII scanner verifying tracked files and git history stay 100% leak-free |

---

## 5-Step Quick Start

1. **Order & assemble the zero-soldering hardware (~$78):** Follow [`docs/HARDWARE_AND_ASSEMBLY.md`](docs/HARDWARE_AND_ASSEMBLY.md) — **verify the EEMB battery MX1.25 polarity (`RED +` left, `BLACK -` right) before plugging it into the Waveshare `BAT` socket!**
2. **Configure local AI & cloud backends:** Follow [`docs/AI_BACKENDS_SETUP.md`](docs/AI_BACKENDS_SETUP.md) to pull `gemma4:12b` in Ollama, configure your Gemini API key + monthly spend cap in `~/.config/lyra-charm/config.json` (from [`desktop/config.example.json`](desktop/config.example.json)), and optionally enable Tailscale Funnel + Google Workspace OAuth2.
3. **Start `lyra-bridge` & the Desktop Companion:** See [`desktop/README.md`](desktop/README.md) to create `desktop/.venv`, run `python -m lyra_desktop`, or enable the 24/7 `lyra-bridge.service` user unit (from [`desktop/lyra-bridge.service.example`](desktop/lyra-bridge.service.example)).
4. **Flash the ESP32-S3 firmware over USB-C:** Copy [`firmware/include/lyra_local_secrets.hpp.example`](firmware/include/lyra_local_secrets.hpp.example) to git-ignored `firmware/include/lyra_local_secrets.hpp`, add your Wi-Fi/bridge/API values, and flash via PlatformIO — full commands in [`firmware/README.md`](firmware/README.md).
5. **Install the Android Companion (optional on-the-go BLE 5.0 relay):** Copy [`android/local.properties.example`](android/local.properties.example) to git-ignored `android/local.properties`, build with `./gradlew assembleDebug`, and sideload via `adb install -r` — full guide in [`android/README.md`](android/README.md).

---

## Security & Privacy Isolation

All personal secrets, Wi-Fi credentials, API keys, LAN IPs, Tailscale FQDNs, OAuth tokens, and home city settings are strictly isolated in **git-ignored local config files** — never committed to source control:

| Secret / Local File (Git-Ignored) | Tracked Template | Permissions / Notes |
| :--- | :--- | :--- |
| `~/.config/lyra-charm/config.json` | [`desktop/config.example.json`](desktop/config.example.json) | `0600` atomic writes; stores `gemini_api_key`, `bridge_auth_token`, `tailscale_bridge_url`, `home_city`, `monthly_spend_cap_usd` |
| `~/.config/lyra-charm/token_gmail.json` | Generated via `🔑 Re-Auth Gmail` | `0600` standalone OAuth2 refresh token |
| `firmware/include/lyra_local_secrets.hpp` | [`firmware/include/lyra_local_secrets.hpp.example`](firmware/include/lyra_local_secrets.hpp.example) | Compiled into firmware locally; never tracked by git |
| `android/local.properties` | [`android/local.properties.example`](android/local.properties.example) | Injected into `BuildConfig` at build time; never tracked by git |
| `~/.config/systemd/user/lyra-bridge.service` | [`desktop/lyra-bridge.service.example`](desktop/lyra-bridge.service.example) | Uses portable `%h` systemd specifier |

Before pushing any commit, run the built-in leak & PII scanner:

```bash
python3 scripts/check_secrets.py
```
