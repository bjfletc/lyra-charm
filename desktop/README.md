# Lyra Charm — Desktop Manager & 24/7 AI Bridge

Cross-platform Linux **PySide6** companion app (**Lyra Charm Manager**) + standalone **FastAPI** voice/AI bridge (`lyra-bridge.service`) powering Local Gemma 4 (`12b`), Gemini 4 Helium + Google Search grounding, real `Ursa` → `Aoede` → local neural TTS cascade, Antigravity Desktop handoffs, and 24/7 Google Workspace OAuth2 connectors (Calendar, Drive, Tasks, Gmail).

---

## Features

- **Real USB-C Hardware Companion (`Lyra Charm Manager`):** Live battery/voltage telemetry, 3-brain switcher, AMOLED Quick Cards, Wi-Fi credential sync (up to 8 networks), font/color/sleep customization, firmware flasher, and **`⏻ Shutdown`** (AXP2101 hardware power-off with confirmation dialog) next to **`↻ Reboot Device`**.
- **6-Tier Live Model & Voice Availability:** Displays live status pills for `Gemini 4 Helium`, `Local Gemma 4 (12b)`, `Antigravity`, `Ursa Voice (Gem 3)`, `Aoede Voice (Gem 2.5)`, and `Local Neural Voice` — automatically graying out and labeling any rate-limited, spend-capped, or offline tier as **`Unavailable`**.
- **Monthly Spend Guard & Home City Context:** SQLite-backed monthly estimated Gemini spend tracker with an editable cap (`$20` / `$50` / `$100` / custom) that automatically cascades to Local Gemma 4 if hit, plus optional **Home City** injection (e.g. `Austin, TX`) for local weather & time-aware answers.
- **5-Minute Voice Pipeline:** Decodes `audio/x-ima-adpcm` (as well as `audio/L16` and `audio/wav`), compresses clips `> 15 s` to compact 32 kbps mono MP3 via `ffmpeg` for Gemini STT, maintains a 6-turn (5-min TTL) conversation memory, and executes spoken timers locally at zero cloud cost (pushing `TIMER DONE` PiP cards to the charm when fired).
- **24/7 Standalone Google Workspace OAuth2 Connectors:** Queries all accessible Google Calendars with natural-language dates (`"What's on my calendar next Thursday?"`), Google Drive, Google Tasks, and Gmail — with a 1-click **`🔑 Re-Auth Gmail`** button right inside the Router view.

---

## 1. Python 3.12 Setup

```bash
cd desktop
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

*(Optional but recommended for long voice clips & local neural TTS fallback: ensure `ffmpeg` and `uvx` / `edge-tts` are installed on your `PATH`, and `ollama` is running with `ollama pull gemma4:12b`.)*

---

## 2. Configure `~/.config/lyra-charm/config.json`

Create the local config directory with `0600` file permissions from the included template (`desktop/config.example.json`):

```bash
mkdir -p ~/.config/lyra-charm
cp config.example.json ~/.config/lyra-charm/config.json
chmod 600 ~/.config/lyra-charm/config.json
```

Edit `~/.config/lyra-charm/config.json`:
- `gemini_api_key` — Your Google AI Studio API key (also editable in the GUI Router tab; never logged)
- `ollama_model` — Default `"gemma4:12b"`
- `gemini_model` — Default `"gemini-4-helium"`
- `home_city` — Optional local city, e.g. `"Austin, TX"`
- `monthly_spend_cap_usd` — Default `20.0`
- `bridge_auth_token` — Generate a 256-bit hex secret (`openssl rand -hex 32`) required on public Tailscale Funnel requests via `X-Lyra-Token`
- `tailscale_bridge_url` — Optional Tailscale Funnel HTTPS URL, e.g. `"https://your-machine.your-tailnet.ts.net"`

### Re-Authorizing Gmail OAuth2

You can authorize or refresh standalone Gmail read-only access either by clicking **`🔑 Re-Auth Gmail`** in the Desktop GUI Router tab, or from the terminal:

```bash
.venv/bin/python -m lyra_desktop.workspace_connectors --auth-gmail
```

Tokens are saved outside the repository under `~/.config/lyra-charm/` with `0600` permissions.

---

## 3. Launch `Lyra Charm Manager` GUI

```bash
cd desktop
./run_desktop.sh
```

*(Plug your Waveshare ESP32-S3 charm into USB-C so `/dev/ttyACM0` connects automatically; if you also run `lyra-bridge.service` on port `8765`, the GUI automatically reuses the external daemon without port conflicts.)*

### Optional: Install GNOME / Linux Desktop Launcher

```bash
mkdir -p ~/.local/share/applications
cat <<EOF > ~/.local/share/applications/lyra-charm-manager.desktop
[Desktop Entry]
Name=Lyra Charm Manager
Comment=Manage your Waveshare ESP32-S3 Lyra Charm & AI Bridge
Exec=$HOME/lyra-charm/desktop/run_desktop.sh
Icon=$HOME/lyra-charm/shared/assets/lyra_app_icon.png
Terminal=false
Type=Application
Categories=Utility;Development;
EOF
update-desktop-database ~/.local/share/applications 2>/dev/null || true
```

*(Adjust `$HOME/lyra-charm` if you cloned the repository into another folder.)*

---

## 4. Enable 24/7 `lyra-bridge.service` (`systemd --user`)

Run the AI voice bridge headless 24/7 on `0.0.0.0:8765` (so your charm and Android app stay connected even when the GUI window is closed):

```bash
mkdir -p ~/.config/systemd/user
cp lyra-bridge.service.example ~/.config/systemd/user/lyra-bridge.service
# Edit WorkingDirectory / ExecStart if your repo path differs from %h/lyra-charm/desktop
systemctl --user daemon-reload
systemctl --user enable --now lyra-bridge.service

# Keep the user service running even after logout / reboot
sudo loginctl enable-linger "$USER"
```

Verify the bridge is healthy:

```bash
systemctl --user status lyra-bridge.service
curl -s http://127.0.0.1:8765/backends | python3 -m json.tool
```

*(For remote 5G access over HTTPS, see `../docs/AI_BACKENDS_SETUP.md` to expose port `8765` through `tailscale funnel --bg 8765` protected by your 256-bit `X-Lyra-Token`.)*

---

## 5. Run Automated Tests

```bash
cd desktop
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v
```

Covers protocol framing, serial/mock transports, Gemini grounding & multi-model cascade, 6-turn memory, IMA-ADPCM + MP3 STT compression, local voice timers, Google Workspace OAuth2 connectors, Spend Guard, grayed-out `"Unavailable"` Qt UI, `🔑 Re-Auth Gmail`, and hardware `⏻ Shutdown`.
