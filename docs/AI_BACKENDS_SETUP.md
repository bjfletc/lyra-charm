# AI Backends, Tailscale Funnel & Google Workspace Setup Guide

Step-by-step guide to wiring all five software layers behind **Lyra Charm**: local **Ollama (`gemma4:12b`)**, **Google AI Studio (`gemini-4-helium` + `Ursa` voice + Monthly Spend Guard)**, **Tailscale Funnel HTTPS**, **24/7 Google Workspace OAuth2 Connectors**, and the **Antigravity Harness**.

---

## 1. Local AI: Ollama + `gemma4:12b`

We default to **`gemma4:12b`** for Lyra's **Local Gemma** mode because it strikes the sweet spot between crisp conversational quality, fast single-GPU latency on a home Linux PC, and completely private zero-cost execution for everyday queries, timers, and fallback when cloud quotas are paused.

### Install & Enable Ollama (Arch Linux / Linux)

```bash
# Install Ollama (Arch Linux)
sudo pacman -S --needed ollama
# Or on other Linux distros:
# curl -fsSL https://ollama.com/install.sh | sh

# Start & enable the Ollama background daemon
sudo systemctl enable --now ollama

# Pull Lyra's default local model
ollama pull gemma4:12b

# Verify Ollama responds locally
curl -s http://127.0.0.1:11434/api/tags | head -c 300
```

> [!TIP]
> Any additional Gemma models you pull (e.g., `gemma4:26b`) are automatically discovered by `lyra-bridge` and populated in the **Local Gemma** dropdown inside **Lyra Charm Manager**!

---

## 2. Cloud AI: Google AI Studio, Tier 1 Billing & Monthly Spend Guard

Lyra's **Gemini AI Pro** mode uses **`gemini-4-helium`** with **Google Search Grounding** (`"tools": [{"google_search": {}}]`) for live weather, sports scores, news, and reasoning, paired with a resilient **3-tier TTS voice cascade**:

1. **Gemini 3 TTS (`Ursa` voice):** `gemini-3.8-flash-lite-tts` → `gemini-3.8-flash-tts` → `gemini-3.1-flash-tts-preview`
2. **Gemini 2.5 TTS (`Aoede` voice):** `gemini-2.5-flash-preview-tts` → `gemini-2.5-pro-preview-tts`
3. **Local Neural Fallback (Zero Cloud Cost):** `edge-tts` (`en-US-AvaMultilingualNeural`) decoded via `ffmpeg` to 16 kHz mono PCM16 so Lyra **never** goes silent even if every cloud TTS quota hits HTTP 429!

### Get Your API Key & Configure Spend Limits

1. Open **[Google AI Studio](https://aistudio.google.com/apikey)** and click **Create API key**.
2. **Free Tier vs. Paid Tier 1:**
   - The **Free Tier** works for light testing, but hits strict per-minute / per-day `429` limits quickly on TTS + grounded search.
   - Linking a Cloud Billing account (**Paid Tier 1**) unlocks generous rate limits and Google Search Grounding. Set a **Google Cloud Billing Budget Alert** (e.g., `$20–$30/mo`) in Google Cloud Console AND set Lyra's built-in **Local Monthly Spend Guard** (`monthly_spend_cap_usd`, default `$20.00`).
3. **Save your key securely (never commit it to git!):**
   - Paste it into **Lyra Charm Manager → Router & Queue → Live AI Backend Settings → Save Settings** (writes `~/.config/lyra-charm/config.json` atomically with `0600` permissions), **OR**
   - Copy [`desktop/config.example.json`](../desktop/config.example.json) to `~/.config/lyra-charm/config.json` (`chmod 600`) and fill in `gemini_api_key`, `home_city` (e.g., `"Austin, TX"`), and `monthly_spend_cap_usd`.

### Automatic Cascade & Spend Protection

- Every Gemini call is logged in a local SQLite spend ledger (`SpendLedger`).
- If `gemini-4-helium` returns **HTTP 429** (15-minute cooldown) **or** estimated monthly spend reaches `monthly_spend_cap_usd`, `lyra-bridge` automatically marks `gemini` as **Unavailable** (visually grayed out in both the Desktop and Android companion apps!) and **cascades queries seamlessly to Local Gemma (`gemma4:12b`)**.
- Conversely, if your **Home PC or Tailscale tunnel is offline**, the ESP32-S3 charm automatically probes Gemini directly over Wi-Fi and keeps **Gemini AI Pro** live via **Direct Cloud mode** (using the key compiled locally from git-ignored `firmware/include/lyra_local_secrets.hpp`).

---

## 3. Remote Access Anywhere: Tailscale + Tailscale Funnel

To reach your home `lyra-bridge` (Ollama, Antigravity Harness, Timers, Google Workspace connectors) securely from your Android companion over 5G — or from your charm on away Wi-Fi — expose port `8765` over HTTPS via **Tailscale Funnel** protected by a **256-bit `X-Lyra-Token`**.

### Step 1: Install & Connect Tailscale

```bash
# Arch Linux
sudo pacman -S --needed tailscale
sudo systemctl enable --now tailscaled
sudo tailscale up
```

### Step 2: Enable MagicDNS, HTTPS Certificates & Funnel ACL

1. Open the **[Tailscale Admin Console](https://login.tailscale.com/admin/dns)** → **DNS**:
   - Enable **MagicDNS**
   - Enable **HTTPS Certificates**
2. In **Access Controls (ACL)**, ensure your Linux host is allowed to use Funnel (`"nodeAttrs": [{"target": ["autogroup:member"], "attr": ["funnel"]}]`).

### Step 3: Generate a 256-Bit `X-Lyra-Token` & Start Funnel

```bash
# 1. Generate a strong 64-char hex bearer token
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

Add the generated token and your Tailnet HTTPS URL (`https://<your-machine>.<your-tailnet>.ts.net`) to:
- `~/.config/lyra-charm/config.json` (`bridge_auth_token` + `tailscale_bridge_url`)
- `firmware/include/lyra_local_secrets.hpp` (`LYRA_BRIDGE_AUTH_TOKEN` + `LYRA_TAILSCALE_BRIDGE_URL`)
- `android/local.properties` (`lyra.bridgeAuthToken` + `lyra.tailscaleBridgeUrl`)

Then enable persistent Tailscale Funnel forwarding to your local `lyra-bridge` daemon:

```bash
sudo tailscale funnel --bg 8765
tailscale funnel status
```

> [!IMPORTANT]
> When `bridge_auth_token` is configured, `lyra-bridge` enforces `X-Lyra-Token` on all non-loopback requests (`/query`, `/voice_turn`, `/voice_turn_adpcm`, `/backends`, `/queue`, `/timers`) while keeping local `127.0.0.1` management seamless.

---

## 4. 24/7 Google Workspace OAuth2 Connectors

`lyra-bridge` includes standalone, auto-refreshing `httpx` OAuth2 connectors (`desktop/lyra_desktop/workspace_connectors.py`) that run 24/7 inside `lyra-bridge.service` with zero external agent shims:

- **Google Calendar (All Accessible Calendars):** Queries every calendar in your `calendarList` concurrently, deduplicates shared events, filters long multi-month background banners, dynamically matches spoken calendar names (e.g., *"What's on my Work calendar?"*), and parses natural dates (*"today"*, *"tomorrow"*, *"next Thursday"*, *"this weekend"*, *"Dec 25"*).
- **Google Drive:** Searches recent and named files (`drive.readonly`).
- **Google Tasks:** Reads open task lists and due items (`tasks`).
- **Gmail:** Summarizes unread inbox messages (`gmail.readonly`).

### One-Time Google Cloud OAuth Setup

1. In **[Google Cloud Console](https://console.cloud.google.com/)**, create (or select) a project and enable:
   - **Google Calendar API**
   - **Google Drive API**
   - **Google Tasks API**
   - **Gmail API**
2. Under **APIs & Services → Credentials**, create an **OAuth client ID** of type **Desktop app** and download the JSON as:
   ```text
   ~/.config/lyra-charm/google_auth/credentials.json
   ```
   *(Or set `LYRA_GOOGLE_AUTH_DIR` to the folder containing your `credentials.json`.)*
3. Authorize tokens locally (stored with strict `0600` permissions):
   ```bash
   cd desktop
   # Authorize Calendar, Drive, Tasks, and Gmail in your browser:
   .venv/bin/python -m lyra_desktop.workspace_connectors --auth-all

   # Or re-authorize Gmail anytime (also wired to the "🔑 Re-Auth Gmail" button in the Desktop GUI!):
   .venv/bin/python -m lyra_desktop.workspace_connectors --auth-gmail
   ```

Check live connector readiness anytime in **Lyra Charm Manager → Router & Queue** (`Connectors: ● Calendar (N) • ● Drive • ● Tasks • ● Gmail`) or via `curl -s http://127.0.0.1:8765/backends | jq .workspace`.

---

## 5. Antigravity Harness / Hermes Sidebar Handoff

When you switch Lyra to **Antigravity** mode (Gold-Magenta) — or ask a coding/repository/multi-step question — `lyra-bridge` enqueues the task into its persistent SQLite queue (`~/.local/share/lyra-charm/antigravity_queue.db`) and dispatches using a clean priority chain:

1. **Priority 0 — Local Hermes / Desktop Sidebar Sidecar** (if your local desktop sidecar heartbeat is active; set `LYRA_HERMES_ROOT` if stored outside `~/Antigravity Projects/gemma_agents`).
2. **Priority 1 — Antigravity Language Server (`ConversationService/CreateConversation`)** when `ANTIGRAVITY_LS_ADDRESS` is configured.
3. **Priority 2 — Standalone `agy` CLI (`agy --print --output-format json`)** when `agy` is installed on `PATH` or `~/.local/bin/agy`.
4. **Priority 3 — Persistent Local SQLite Queue** so tasks are never lost and can be reviewed or dispatched later from **Lyra Charm Manager → Router & Queue**.

See [`desktop/README.md`](../desktop/README.md) for running `lyra-bridge.service` 24/7 via `systemd --user`.
