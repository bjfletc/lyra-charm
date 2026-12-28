# Lyra Charm — Constellation Capsule (Option 2) 3D Print Ordering & Assembly Guide

Your print-ready CAD files for the **Constellation Capsule (Matte Black, 6-Point Hinge + Snap-Fit)** have been mathematically verified with **11/11 automated 3D B-Rep & mesh tests** (100% watertight, single-body manifold, zero collision across every component, port, button, microphone, MX1.25 connector, and 625/625 bit-for-bit verified QR modules for `https://github.com/bjfletc`).

---

## 1. Exact Files to Upload (2 Parts Total)

Upload **both parts** (quantity **1 each**) from `enclosure/output/constellation_capsule/`:

- **Prefer `.STEP` (highest curve & QR sharpness — accepted by all 3 services):**
  1. `lyra_capsule_front.step` (`58.0 × 89.85 × 14.5 mm`, `14.54 cm³`)
  2. `lyra_capsule_back.step` (`58.0 × 86.0 × 11.9 mm`, `14.16 cm³`)
- **Fallback `.STL` (if a quote portal prefers STL — exported at fine 0.03 mm tolerance):**
  1. `lyra_capsule_front.stl`
  2. `lyra_capsule_back.stl`

> **Do NOT upload `lyra_capsule_assembly.step` / `.stl` for printing** — that file combines both shells snapped shut for 3D previewing only! Always upload `front` and `back` as **2 separate parts**.
>
> **Units:** Millimeters (`mm`).

---

## 2. Recommended Online 3D Printing Services (Verified Live)

### Option A — Best Overall Value & Toughest Matte Black Wearable: **JLC3DP (JLCPCB)**
- **Upload URL:** https://jlc3dp.com/3d-printing-quote
- **Best Material for Daily Wear + Snap-Fits:**
  - **Process:** `MJF` → **Material:** **`PA12-HP Nylon`** → **Color:** **Black** *(slightly matte charcoal-black, ultra-tough flexible nylon ideal for repeated snap-fit opening/closing and drop protection!)*
  - **Alternative (Sleekest True Jet-Black + Razor-Sharp QR):** **Process:** `SLA` → **Material:** **`Imagine Black`** or **`JLC Black Resin`** *(velvety true black finish with super crisp 1.04 mm QR edges; slightly more rigid than Nylon, so flex snap tabs gently when opening)*
- **Estimated Cost:** `~$15–$35` total for both shells + `$6.39` Direct Line (8–10 days) or `~$24` UPS Express (2–4 business days).
- **Important Quote Options:**
  - Units: `mm`
  - Quantity: `1` Front + `1` Back
  - Surface Finish: Default / Bead-blasted Matte Black (do **not** select vapor smoothing if you want crisp QR edges)

### Option B — Fastest US Domestic Delivery (2–3 Business Days): **Craftcloud**
- **Upload URL:** https://craftcloud3d.com/en/upload
- **Best Materials:**
  - **Fastest & Sleekest:** `SLA Standard Resin` — **Black** (`~$34`) or **`SLA Tough Resin` — Black** (`~$68`, stronger snap tabs!)
  - **Toughest Wearable:** **`HP MJF PA12 Nylon` — Black** (`~$65`)
- **Delivery:** Select a **US-based vendor** in the instant quote list for **2–3 day** shipping across the US.

### Option C — Runner-Up Pro Bureau: **PCBWay 3D Printing**
- **Upload URL:** https://www.pcbway.com/rapid-prototyping/manufacture/?type=2
- **Materials:** `MJF` → **`HP-PA-12 Dark Black`** or `SLA` → **`UTR Imagine Black`** (`$25` minimum order value + shipping).

---

## 3. Make the Back GitHub QR Code (`https://github.com/bjfletc`) Pop!

Because the entire case is **Matte Black**, the `26.0 × 26.0 mm` QR code is recessed **`0.85 mm` deep** into the back shell so you get subtle stealth engraving out of the box — **OR** you can make any phone camera scan it instantaneously in 2 minutes:

1. Grab a fine-tip **white acrylic paint pen** (e.g., Posca PC-1M White) or white wax/crayon crayon-rub.
2. Dab/wipe paint into the `0.85 mm` deep QR grooves.
3. Immediately wipe the flat top surface clean with a slightly damp microfiber cloth wrapped tightly around a flat credit card — leaving crisp **matte black raised squares** and **bright white recessed squares**!
4. *(Tip: On matte black MJF nylon, a quick light coat of clear matte acrylic spray BEFORE painting prevents pigment wicking into the nylon grain.)*

---

## 4. Assembly Instructions (Zero Screws — With Real-World Print Tips)

> [!NOTE]
> **Real-World Physical Print Notes:**
> - **No Physical Button Presses Needed:** In practice, the recessed `BOOT` and `PWR` buttons on the Waveshare board cannot be pressed through the printed shell walls — the firmware has been updated so you just **tap the touchscreen** for everything (tap Lyra's avatar/Mic badge to record, `SEND` / `CANCEL`, tap the bottom `< Mode Pill >` to switch brains, and tap the screen to wake from dormant sleep).
> - **Speaker Wire Trim & Super Glue:** During assembly of the actual printed shells, we **cut/trimmed a small amount of internal 3D-printed plastic** to give the speaker wires clean routing room and used a **small amount of super glue** to keep the shells securely closed. Everything else fit and worked great!

1. **Connect Wires First:** Plug both the **EEMB `LP402535` battery** (`BAT` port, verified polarity!) and the **Waveshare `8Ω 2W` speaker** (`SPK` port) into the back of your Waveshare `ESP32-S3-Touch-AMOLED-1.75-B` puck.
2. **Seat the Waveshare Puck in the Front Shell:**
   - Place the **Front Shell** face-down on a soft cloth.
   - Drop the Waveshare puck screen-down into the `Ø 51.6 mm` circular cradle with:
     - **`USB-C` + `MIC1` + `MIC2`** aligned to the **left** (`-X`) U-cutout & twin flared mic cones.
     - **`PWR` + `Micro SD` + `BOOT`** aligned to the **right** (`+X`) scalloped finger bay.
     - **`SPK` + `BAT` plugs** at the **top** (12 o'clock).
3. **Route Wires & Seat Battery + Rear-Facing Speaker in the Back Shell:**
   - Lay the **EEMB `LP402535` battery** flat inside the upper horizontal battery cradle (`38.8 × 26.8 mm`), routing its wire loop cleanly up into the open `10 × 38 × 5.6 mm` top header bay above the battery (zero wire crossing over the LiPo pouch!).
   - Lay the **Waveshare `2030` speaker** inside the lower chin cradle (`31.4 × 21.4 mm`) with its **speaker diaphragm/mesh facing the 7-slot rear acoustic grille**.
   - Route the twisted speaker wire from the `SPK` plug straight down through the dedicated **`4.5–5.1 mm` wide × `5.6 mm` deep side corridor** running beside the battery cradle (left or right side — never across the face of the battery!), and neatly coil any extra slack wire in the wide-open **`11.5 cm³` chin cavity** right in front of the speaker (`10 mm` of empty depth in front of the speaker inside the Front Shell)!
4. **Hook Top, Then Snap Bottom Shut:**
   - Tilt the **Back Shell** ~15° and slide the **top-center hinge tongue** into the Front Shell's top 12 o'clock slot.
   - Swing the Back Shell down over the Front Shell and squeeze gently along the lower sides and bottom until all **5 cantilevered snap-fit hooks click flush**!
5. **Attach Your Ringke Dual-Loop Lanyard:**
   - Thread the left and right nylon loops of your **Ringke Shoulder Slim Strap** through the two monolithic `Ø 4.6 mm` top shoulder ears on the Front Shell. Because both ears are solid parts of the Front Shell, hanging weight never pulls on the snap-fit back lid!
6. **Opening Later:** Slip a fingernail or plastic guitar pick into the **bottom-center pry notch** along the parting seam to pop the bottom snap hook open cleanly.
