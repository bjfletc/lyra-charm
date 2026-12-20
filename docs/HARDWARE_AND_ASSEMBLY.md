# Hardware, Zero-Soldering BOM & Assembly Guide

Everything needed to build a complete **Lyra Charm** in ~5 minutes with **zero soldering** — plus the critical battery polarity check, button/touch cheat sheet, and custom 3D-printed Constellation Capsule ordering instructions.

---

## 1. Zero-Soldering Bill of Materials (BOM)

Every component plugs straight together using standard **MX1.25 2-pin** connectors and a standard **USB-C data cable** (for charging and firmware flashing):

| Role | Exact Part | Approx. Price | Key Specs | Direct Link |
| :--- | :--- | ---: | :--- | :--- |
| **Core Charm Hardware** | **Waveshare `ESP32-S3-Touch-AMOLED-1.75-B`** *(with protective case & plug-in 8Ω 2W speaker)* | ~$46 | ESP32-S3R8 (16 MB Flash, 8 MB OPI PSRAM), 1.75" 466×466 CO5300 AMOLED, CST9217 touch, ES7210 dual-mic ADC, ES8311 speaker codec, AXP2101 battery PMU, QMI8658 6-axis IMU, USB-C, PWR & BOOT buttons | [Order on Amazon](https://www.amazon.com/dp/B0F8868KK8) |
| **Internal LiPo Battery** | **EEMB `LP402535` 3.7V 320mAh LiPo Battery** | ~$9 | 4 × 25 × 35 mm slim pouch, UL-certified protection circuit, MX1.25 1.25 mm 2-pin plug | [Order on Amazon](https://www.amazon.com/dp/B08215N9R8) |
| **Wearable Lanyard** | **Ringke Shoulder Slim Strap — Color: `Aurora`** | ~$23 | Blue-to-purple Gemini gradient strap with dual charm loops | [Order on Ringke](https://www.ringkestore.com/products/shoulder-slim-strap) |
| **Total** | **Complete Wearable AI Charm** | **~$78** | **Zero soldering required** | — |

> [!TIP]
> **Optional Upgrade — Custom 3D-Printed Constellation Capsule (~$15–$35):** While the Waveshare `-B` kit ships with a basic protective puck cover, our custom **Constellation Capsule** enclosure gives the battery and 2030 speaker dedicated bays, twin flared microphone cones, a 7-slot acoustic speaker grille, tool-free snap-fit closure, and dual shoulder lanyard ears. See [Section 4](#4-custom-3d-printed-constellation-capsule) below.

---

## 2. Critical Safety Step: Battery Polarity Check & Zero-Solder Pin Swap

> [!CAUTION]
> **STOP AND CHECK POLARITY BEFORE PLUGGING IN THE BATTERY!**
> Many off-the-shelf EEMB MX1.25 LiPo batteries ship with **reversed polarity** relative to Waveshare's `BAT` header! Plugging a reversed LiPo into the board can permanently damage the AXP2101 PMU. Always verify visually before connecting!

<p align="center">
  <img src="images/waveshare_bat_pinout_closeup.png" alt="Waveshare ESP32-S3-Touch-AMOLED-1.75-B PCB SPK and BAT MX1.25 Pinout Closeup" width="640" />
</p>

### The 2-Second Visual Rule

Hold the back of the Waveshare PCB upright with the brass mounting post at the top center, **`SPK`** on the left, and **`BAT`** on the right:

- **Waveshare `SPK` socket (left):** **`+` (RED) on the LEFT**, **`−` (BLACK) on the RIGHT**
- **Waveshare `BAT` socket (right):** **`+` (RED) on the LEFT**, **`−` (BLACK) on the RIGHT**

Both plugs MUST match: **RED-left, BLACK-right**!

### How to Swap Reversed MX1.25 Pins in 30 Seconds (Zero Soldering)

If your EEMB battery plug has **BLACK on the left** and **RED on the right** when aligned to the socket:

1. **Unplug the battery completely** from the PCB.
2. Flip the white MX1.25 plastic plug so you can see the **two tiny rectangular white locking tabs** holding the silver metal crimp pins.
3. Using a sewing needle, safety pin, or fine tweezers, gently lift one locking tab by **just ~1 mm** (do not pry it far back) while pulling that wire straight out the rear of the plug. Repeat for the second wire.
   - **Important:** Keep the exposed silver metal ends of the Red and Black wires from touching each other!
4. Slide **RED (`+`) into the LEFT slot** and **BLACK (`−`) into the RIGHT slot** (same flat tab side facing you) until both pins **click** securely into place. Give each wire a gentle tug to verify it is locked.
5. Do one final visual check alongside the `SPK` plug (**RED-left, BLACK-right** on both!), then plug into `BAT`.

> Interactive visual walkthrough: open [`docs/battery_pin_swap_diagram.html`](battery_pin_swap_diagram.html) locally in any web browser for a step-by-step SVG comparison diagram.

---

## 3. Physical Buttons & Touch Controls Guide

Hold your Lyra Charm facing the **FRONT AMOLED screen** with the **USB-C port on your LEFT (9 o'clock)**:

| Control | Location (Front View) | Action | What It Does |
| :--- | :--- | :--- | :--- |
| **`BOOT` Button (Talk)** | Lower-Right (~4 o'clock) | **Hold ≥ 0.3s** | Plays listening chime, shows `LISTENING...` with live `MM:SS` timer — supports **up to 5 minutes (300 seconds)** of continuous push-and-hold voice recording (`16 kHz` mono compressed on the fly with **4-bit IMA-ADPCM** into 8 MB OPI PSRAM); release to send and hear Lyra reply |
| **`BOOT` Button** | Lower-Right (~4 o'clock) | **Quick Tap** | Wakes display from dormant sleep, dismisses an active PiP card early (keeping any active hardware timer ticking in the background), or silences a ringing **`TIMER DONE!`** chime |
| **AMOLED Touchscreen** | Center Face | **Single Tap** | Cycles brain modes (**Local Gemma** → **Gemini AI Pro** → **Antigravity**), wakes from sleep, dismisses an active PiP card, or silences a ringing **`TIMER DONE!`** chime. On a running Timer card, tap **`HIDE`** to minimize to the amber **`TIMER m:ss`** pill on Lyra's avatar screen or **`CANCEL`** to stop the timer immediately; tap the **`TIMER m:ss`** pill anytime to reopen the card and cancel directly on the charm *(in addition to voice cancellation like `"Cancel my timer"`)* |
| **`PWR` Button (Power)** | Upper-Right (~2 o'clock) | **Hold ~2s (when off)** | Powers on from battery |
| **`PWR` Button (Power)** | Upper-Right (~2 o'clock) | **Hold ~6s (when on)** | Full hardware power-off via the AXP2101 PMU *(you can also trigger remote hardware **Shutdown** from the Desktop or Android companion app to save battery overnight!)* |
| **USB-C Port** | Left Edge (9 o'clock) | Plug in cable | Charges the 320mAh LiPo battery, flashes firmware (`/dev/ttyACM0`), and links to **Lyra Charm Manager** |

> Interactive front/back diagram: open [`docs/lyra_button_guide.html`](lyra_button_guide.html) locally in any web browser to toggle between Front (Screen) and Back (Sticker) views.

---

## 4. Custom 3D-Printed Constellation Capsule

<p align="center">
  <img src="images/constellation_capsule_views.png" alt="Lyra Charm Constellation Capsule 8-View CAD Render" width="840" />
</p>

The parametric **Constellation Capsule** (`58.0 × 89.85 × 21.4 mm`) upgrades the stock Waveshare shell into a cohesive, wearable matte-black capsule:

- **Tool-Free 6-Point Hinge + Snap-Fit Closure:** Top hinge tongue + 5 cantilevered snap hooks (zero screws needed, bottom pry notch for easy opening).
- **Dedicated Internal Bays:** Separate flat cradles for the Waveshare puck, EEMB `LP402535` battery, and rear-facing `2030` 8Ω 2W speaker with protected side wire routing corridors so wires never pinch across the LiPo cell.
- **Acoustic & Ergonomic Polish:** Twin flared microphone cones (`MIC1` / `MIC2`), 7-slot rear acoustic speaker grille, scalloped side button finger bay (`PWR` / `TF` / `BOOT`), dual monolithic `Ø 4.6 mm` top shoulder lanyard ears, and a recessed `26 × 26 mm` back QR code (customize with your own URL via `enclosure/specs.py`).

### Ordering Print-Ready Shells

Upload **2 separate files** (`lyra_capsule_front.step` + `lyra_capsule_back.step` from `enclosure/output/constellation_capsule/` — **never** `assembly`) in **millimeters (`mm`)**:

- **[JLC3DP](https://jlc3dp.com/3d-printing-quote)** — Best value & toughest daily-wear nylon (`MJF PA12-HP Nylon Black`, ~$15–$35 for both shells) or crispest jet-black resin (`SLA Imagine Black`).
- **[Craftcloud](https://craftcloud3d.com/en/upload)** — Fastest US domestic turnaround (2–3 business days; `HP MJF PA12 Nylon Black` or `SLA Tough Resin Black`).
- **[PCBWay 3D Printing](https://www.pcbway.com/rapid-prototyping/manufacture/?type=2)** — `MJF HP-PA-12 Dark Black` or `SLA UTR Imagine Black`.

For exact step-by-step quote settings, white paint-pen QR fill instructions, and 60-second snap-fit assembly, see [`enclosure/ORDERING_GUIDE.md`](../enclosure/ORDERING_GUIDE.md) and [`enclosure/README.md`](../enclosure/README.md).
