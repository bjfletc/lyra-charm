# Lyra Charm — Android Companion App

Native **Kotlin + Jetpack Compose (Material 3)** companion app for managing your physical Lyra Charm over **BLE 5.0 GATT**, relaying voice turns over your phone's **5G / Wi-Fi uplink**, monitoring live 6-tier AI/voice availability, and syncing Wi-Fi credentials — with an adaptive layout built for both standard phones and foldables (**Cover Screen** + **Unfolded Two-Pane NavigationRail**).

---

## Key Features

- **Real BLE 5.0 Transport (`RealLyraBleTransport`):**
  - Coroutine-guarded scanning (`Mutex` + `isScanning` + `150 ms` pre-scan stop + automatic `250 ms` recovery on `SCAN_FAILED_ALREADY_STARTED`).
  - Unfiltered hardware scan with in-callback matching on `6E400001-B5A3-F393-E0A9-E50E24DCCA9E` or `"Lyra"` device name.
  - `MTU 512` negotiation + serialized `GattWriteQueue` (awaiting `onDescriptorWrite` and `onCharacteristicWrite`) + UTF-8-safe multi-chunk NDJSON reassembly (`<= 180 B` frames).
- **Lossless Framed BLE 5.0 Voice & Availability Relay (Zero Hotspot / Zero BT Tethering):**
  - **Why both Bluetooth Tethering and Wi-Fi Hotspot stay OFF:** The ESP32-S3 only supports **BLE 5.0** (not Classic Bluetooth PAN), so Android's system Bluetooth Tethering cannot pass IP packets to it — and keeping a phone Wi-Fi Hotspot on drains battery fast.
  - **Lossless 6-Byte Framed Selective-Repeat Upload & ACKed Download:** When a voice turn starts over BLE (`6E400004`), the app switches the link to **`CONNECTION_PRIORITY_HIGH`** and receives **6-byte little-endian sequence-framed IMA-ADPCM chunks** (`[req_id, seq, len]`, `<= 440 B`) reassembled by `BleFramedAudioReassembler`. Every 6-chunk window (`voice_win`) returns an `audio_ack` (`next_seq` + any `missing` sequence numbers for selective retransmission — guaranteeing **zero dropped audio packets** on 5G upload!). Reply audio streams back to the charm using reliable ACKed **`WRITE_TYPE_DEFAULT`** GATT writes alongside `X-Lyra-Card-*` PiP cards and `X-Lyra-Timer-*` native timer triggers.
  - **Cellular-Direct Tailscale Funnel Routing:** When the phone is on **5G cellular without Wi-Fi**, `BleVoiceRelayClient` and `BridgeStatusClient` automatically skip RFC1918 private LAN IPs (`192.168.*`, `10.*`, `172.16–31.*`, `127.*`) and connect directly to **Tailscale Funnel HTTPS** (`X-Lyra-Token`) with zero wasted LAN timeout delay.
- **Automatic 5G ↔ BLE Relay Toggle:**
  - Enabled by default (**"Auto-enable when Charm has no Wi-Fi"** in the Pixel 5G ↔ BLE Relay card, persisted in `SharedPreferences`).
  - Whenever the connected Charm reports `wifi_connected: false` or `relay_needed: true`, `LyraViewModel` automatically starts the `LyraBridgeService` foreground relay and immediately pushes live availability to the Charm.
  - When the Charm rejoins Wi-Fi (`wifi_connected: true` and `relay_needed: false`), auto-relay debounces **10 seconds** and pauses automatically to save phone battery. Manual ON/OFF overrides are always respected for the current offline session.
- **Direct Gemini Cloud Readiness When Your PC Is Offline:**
  - Polls your LAN bridge first (`http://192.168.1.100:8765/backends`), then automatically fails over to Tailscale Funnel (`https://your-machine.your-tailnet.ts.net/backends`).
  - If **both** LAN and Tailscale are unreachable (e.g. your PC is powered off), the app grays out `Local Gemma`, `Antigravity`, and `Local Neural Voice` as **`Unavailable`** while running a lightweight 0-token probe against `gemini-4-helium` — keeping **`Gemini AI Pro`**, **`Ursa`**, and **`Aoede`** active (`Direct Cloud · Arch PC offline`) whenever your API key & internet are live!
- **Hardware `Shutdown` & Power Controls:** Dedicated **`Shutdown`** button right next to **`Reboot`** with a confirmation dialog (`"Power off Lyra Charm to save battery overnight? Press the PWR button on the charm to turn it back on."`), sending `{"cmd":"shutdown","reason":"user_requested"}`, awaiting ACK, and disconnecting cleanly without auto-reconnecting.
- **Foldable Adaptive UI:** Single-column `NavigationBar` on folded/phone screens (`< 600 dp`) and a persistent **Two-Pane** layout (`NavigationRail` + Live Hero Card + Workspace Pane) when unfolded (`>= 600 dp`).

---

## 1. Prerequisites

- **JDK 17** (e.g., Eclipse Adoptium OpenJDK 17 — Gradle uses `jvmToolchain(17)`)
- **Android SDK** (`compileSdk = 36`, `minSdk = 31` / Android 12+, `platform-tools` for `adb`)
- Android phone with **USB Debugging** enabled (for sideloading) and **Bluetooth** enabled

---

## 2. Configure `android/local.properties` (Git-Ignored)

Copy the included template to `android/local.properties` (strictly ignored by `android/.gitignore`):

```bash
cd android
cp local.properties.example local.properties
```

Edit `android/local.properties` with your local SDK path and bridge endpoints:

```properties
sdk.dir=/path/to/your/Android/Sdk
lyra.lanBridgeUrl=http://192.168.1.100:8765
lyra.tailscaleBridgeUrl=https://your-machine.your-tailnet.ts.net
lyra.bridgeAuthToken=your-64-char-hex-token
lyra.geminiApiKey=your-gemini-api-key
```

Gradle injects these into `BuildConfig` at compile time (`LYRA_LAN_BRIDGE_URL`, `LYRA_TAILSCALE_BRIDGE_URL`, `LYRA_BRIDGE_AUTH_TOKEN`, `LYRA_GEMINI_API_KEY`) without ever committing secrets to git.

---

## 3. Build & Sideload Debug APK

```bash
cd android
export JAVA_HOME="/path/to/jdk-17"
export PATH="$JAVA_HOME/bin:$PATH"

./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Launch **Lyra Charm Manager** on your phone and grant **Nearby Devices** (`BLUETOOTH_SCAN`, `BLUETOOTH_CONNECT`) and **Notifications** (`POST_NOTIFICATIONS`) when prompted. The app will automatically discover and connect to `Lyra-Charm` over BLE 5.0.

*(You can also grant permissions directly via ADB during development:)*

```bash
adb shell pm grant com.lyracharm.companion android.permission.BLUETOOTH_SCAN
adb shell pm grant com.lyracharm.companion android.permission.BLUETOOTH_CONNECT
adb shell pm grant com.lyracharm.companion android.permission.POST_NOTIFICATIONS
```

---

## 4. Run Unit Tests

```bash
cd android
export JAVA_HOME="/path/to/jdk-17"
export PATH="$JAVA_HOME/bin:$PATH"

./gradlew testDebugUnitTest
```

Runs the full JVM JUnit suite covering:
- `AndroidBleHelpersTest` — Duplicate `connect()` scan guard, `SCAN_FAILED_ALREADY_STARTED` 250 ms single retry, unfiltered device matching, `<= 180 B` multi-chunk NDJSON + UTF-8 reassembly, sequential `GattWriteQueue` ordering, and `BleFramedAudioReassembler` (out-of-order, selective-repeat missing chunks, wrong `req_id`, truncation rejection).
- `BridgeStatusClientTest` — 6-tier `/backends` availability & budget parsing, LAN → Tailscale → Direct Gemini Cloud failover (`READY` / `CREDITS_OR_QUOTA` / `OFFLINE`), cellular-direct Tailscale URL selection (skipping RFC1918 LAN IPs on 5G), and URL normalization.
- `ImaAdpcmCodecTest` — 4-bit IMA-ADPCM PCM16 encode/decode wire parity with ESP32-S3 firmware.
- `LyraProtocolTest` — GATT UUIDs, command encoding (including `shutdown`, `voice_ack`, `audio_ack`, `voice_win`), and telemetry decoding (including `relay_needed`).
- `LyraViewModelTest` & `MockLyraBleTransportTest` — ViewModel state flows, automatic 5G ↔ BLE relay enable / 10s Wi-Fi debounce pause / manual override, Real-BLE defaults, Wi-Fi sync, settings, reboot, and shutdown lifecycle.
