# Lyra Charm — ESP32-S3 Firmware

C++17 PlatformIO / Arduino firmware for the **Waveshare `ESP32-S3-Touch-AMOLED-1.75-B`**, turning the circular 1.75" AMOLED puck into a standalone wearable AI companion with Hold-to-Talk voice recording, live cloud/local AI cards, hardware AXP2101 shutdown, Direct Gemini Cloud failover, and Pixel 5G ↔ BLE 5.0 Relay.

---

## Hardware Summary & Pinmap

| Subsystem | Component | Pins / I2C Address |
|---|---|---|
| **MCU & Memory** | ESP32-S3R8 Dual-Core LX7 @ 240 MHz | `16 MB` QIO Flash, `8 MB` OPI PSRAM |
| **Display** | 1.75" `466×466` CO5300 QSPI AMOLED | `CS=12`, `SCLK=38`, `D0=4`, `D1=5`, `D2=6`, `D3=7`, `RST=39` |
| **Capacitive Touch** | CST9217 (Shared I2C) | `0x5A`, `INT=11`, `RST=40` |
| **Shared System I2C** | Touch, PMU, IMU, Audio Codecs | `SDA=15`, `SCL=14` @ `400 kHz` |
| **Dual Microphone** | ES7210 Dual-Mic ADC (I2S) | `0x40`, `MCLK=42`, `BCLK=9`, `WS=45`, `DIN=10` (`16 kHz` mono) |
| **Speaker Codec & PA** | ES8311 DAC + NS4150B Power Amp | `0x18`, `DOUT=8`, `PA_EN=46` (active HIGH) |
| **Power Management** | AXP2101 PMU | `0x34` (real LiPo %, mV, charging & hardware power-off) |
| **6-Axis IMU** | QMI8658 | `0x6B` (motion wake threshold `0.35 g`) |
| **Buttons** | `PWR` (PMU) & `BOOT` (Hold-to-Talk) | `BOOT = GPIO 0` |
| **BLE GATT Service** | NimBLE-Arduino (`Lyra-Charm`) | Service `6E400001-B5A3-F393-E0A9-E50E24DCCA9E`, CMD `6E400002`, Telemetry Notify `6E400003`, Audio Stream `6E400004` |

---

## Key Firmware Features

- **5-Minute (`300 s`) 4-bit IMA-ADPCM Voice Recording:** Real-time streaming IMA-ADPCM encoder (`include/lyra_adpcm.hpp`) captures up to 5 minutes of `16 kHz` mono audio in `~2.40 MB` of OPI PSRAM (`8 KB/s`, 4× smaller & faster over Wi-Fi/BLE than raw PCM) while updating the AMOLED subtitle live at 1 Hz (`Recording M:SS / 5:00`).
- **3-Brain Routing + Mode-Aware Cards:** Cycles between **Local Gemma** (Mint-Teal), **Gemini AI Pro** (Sapphire-Violet), and **Antigravity** (Gold-Magenta) on center screen tap or over USB-C / BLE, broadcasting telemetry live across connected clients.
- **Direct Gemini Cloud Fallback (PC Offline):** When Wi-Fi is connected but both your LAN bridge and Tailscale Funnel are unreachable, the ESP32-S3 marks Local Gemma & Antigravity unavailable and talks **directly** to `gemini-4-helium` (with Google Search grounding + automatic fallback) and Gemini TTS (`Ursa` → `Aoede`) so `Gemini AI Pro` keeps working even if your PC is powered off.
- **Pixel 5G ↔ BLE 5.0 Relay:** When away from Wi-Fi, the charm streams recorded IMA-ADPCM voice turns and receives availability snapshots & TTS replies directly over BLE GATT (`6E400004`) through the Android Companion app's 5G connection — no phone hotspot or Bluetooth PAN tethering needed.
- **AXP2101 Hardware Shutdown:** Handles `{"cmd":"shutdown","reason":"user_requested"}` over USB-C or BLE — emitting an `ack` before playing a descending chime, shutting down the AMOLED & speaker PA, and powering off the rail via `pmu.shutdown()` (falling back to `esp_deep_sleep_start()` if USB-C VBUS is plugged in).
- **Chunked Newline-Framed BLE Telemetry:** Splits JSON responses into `<= 180 B` `\n`-terminated chunks for reliable Android/NimBLE reassembly at MTU 247/512.

---

## 1. Prerequisites (Arch Linux / Linux USB-C Setup)

Grant your user access to `/dev/ttyACM0` (USB-C CDC Serial/JTAG):

```bash
# Arch Linux (group is uucp; on Ubuntu/Debian use dialout)
sudo usermod -aG uucp "$USER"
```

Log out and back in (or run `newgrp uucp`) so group membership takes effect.

Create a Python virtual environment for PlatformIO:

```bash
cd firmware
python3 -m venv .venv
.venv/bin/pip install platformio
```

---

## 2. Configure Local Secrets (Git-Ignored)

Copy the example secrets header and fill in your Wi-Fi credentials, LAN bridge IP, optional Tailscale Funnel URL + 256-bit `X-Lyra-Token`, Gemini API key, and home city:

```bash
cp include/lyra_local_secrets.hpp.example include/lyra_local_secrets.hpp
```

Edit `include/lyra_local_secrets.hpp` (strictly ignored by `.gitignore` — never committed):
- `LYRA_DEFAULT_WIFI_SSID` / `LYRA_DEFAULT_WIFI_NETWORKS` — Up to 8 saved Wi-Fi networks
- `LYRA_LAN_BRIDGE_URL` — e.g. `"http://192.168.1.100:8765"`
- `LYRA_TAILSCALE_BRIDGE_URL` — e.g. `"https://your-machine.your-tailnet.ts.net"`
- `LYRA_BRIDGE_AUTH_TOKEN` — Must match `bridge_auth_token` in `~/.config/lyra-charm/config.json`
- `LYRA_GEMINI_API_KEY` — Enables Direct Gemini Cloud failover when your PC is off
- `LYRA_HOME_CITY` — Optional local city context (e.g. `"Austin, TX"`)

---

## 3. Build & Flash to ESP32-S3

> Close the Desktop `Lyra Charm Manager` GUI before flashing so `/dev/ttyACM0` is not held open.

```bash
cd firmware
.venv/bin/pio run -e waveshare_amoled_175
.venv/bin/pio run -e waveshare_amoled_175 -t upload
```

### USB-C CDC Recovery Tip (2-Chunk `esptool.py` Flash)

If your USB-C controller drops the CDC connection partway through a single-shot ~1.7 MB upload, enter ROM download mode (hold **`BOOT`**, tap **`PWR`/Reset**, release **`BOOT`**) and flash `firmware.bin` in two 64 KB-aligned halves using PlatformIO's bundled `esptool.py`:

```bash
# Split firmware.bin at 0xE0000 (917,504 bytes) into two 64 KB-aligned chunks
python3 -c '
data = open(".pio/build/waveshare_amoled_175/firmware.bin", "rb").read()
split = 0xE0000
open("/tmp/fw_part1.bin", "wb").write(data[:split])
open("/tmp/fw_part2.bin", "wb").write(data[split:])
print("Part 1:", len(data[:split]), "Part 2:", len(data[split:]))
'

ESPTOOL=$(find ~/.platformio/packages/tool-esptoolpy -name esptool.py | head -n1)
.venv/bin/python "$ESPTOOL" --chip esp32s3 --port /dev/ttyACM0 --baud 460800 \
  --before default_reset --after no_reset write_flash 0x10000 /tmp/fw_part1.bin
.venv/bin/python "$ESPTOOL" --chip esp32s3 --port /dev/ttyACM0 --baud 460800 \
  --before no_reset --after hard_reset write_flash 0xF0000 /tmp/fw_part2.bin
rm -f /tmp/fw_part1.bin /tmp/fw_part2.bin
```

---

## 4. Run Native C++17 Unit Tests

Pure host-side unit tests verify the JSON protocol framing, battery & power state machines, Wi-Fi store, IMA-ADPCM codec fidelity, BLE telemetry chunking, shutdown ACK ordering, and offline UI state with zero hardware required:

```bash
cd firmware
make clean && make test
```

All **22/22** native C++17 tests compile cleanly with `-Wall -Wextra -Wpedantic` and zero warnings.
