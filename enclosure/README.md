# Lyra Charm — Constellation Capsule 3D Enclosure

Parametric, tool-free, matte-black wearable enclosure engineered in Python with [`build123d`](https://github.com/gumyr/build123d) for the **Waveshare `ESP32-S3-Touch-AMOLED-1.75-B`**, **EEMB `LP402535` 3.7V 320mAh LiPo battery**, **Waveshare `8Ω 2W` 2030 cavity speaker**, and a dual-loop **Ringke Shoulder Slim Strap**.

![Constellation Capsule Engineering Views](output/constellation_capsule/capsule_views.png)

---

## Key Mechanical Highlights

- **Tool-Free 6-Point Lock (Zero Screws):** Top-center hinge tongue + **5 cantilevered snap-fit hooks** around the perimeter, plus a discrete bottom-center pry notch for easy re-opening.
- **Acoustic & Microphone Engineering:**
  - Dual flared acoustic cones aligned with `MIC1` (+36°) and `MIC2` (-36°) flanking the left-edge USB-C cutout.
  - Dedicated lower chin bay (`31.4 × 21.4 × 7.6 mm`) firing out through a **7-slot rear acoustic speaker grille**.
- **Safe Battery & Cable Routing:**
  - Dedicated upper horizontal LiPo bay (`38.8 × 26.8 × 4.8 mm`) with a generous top header bay (`10+ mm` tall) for `BAT`/`SPK` MX1.25 plugs and **4.5–5.1 mm wide side routing corridors** so speaker wires never cross over the LiPo pouch.
- **Monolithic Dual Shoulder Lanyard Ears:** `Ø 4.6 mm` loops molded directly into the Front Shell so hanging weight never pulls on the snap-fit back lid.
- **Side Port Bay:** Right-edge scalloped cutout exposing the Micro SD slot, `PWR` (+34°), and `BOOT` (-34°) — note that the recessed buttons cannot be pressed directly with a finger through the printed wall, so the firmware uses **100% touchscreen tap controls** (`Tap Lyra to Talk` → `SEND` / `CANCEL`).
- **Recessed Rear QR Code:** `26.0 × 26.0 mm` (`0.85 mm` deep, `1.04 mm` module width) engraved into the flat back face — ready for stealth matte-black wear or an optional 2-minute white acrylic paint-pen contrast fill.

> [!NOTE]
> **Real-World Build Notes (Verified on Physical Print):**
> - **Buttonless Operation:** You cannot press `BOOT` or `PWR` through the printed capsule wall — simply **tap the AMOLED touchscreen** for everything (tap Lyra's avatar/Mic badge to record, `SEND` / `CANCEL`, tap bottom `< Mode Pill >` to switch modes, and tap to wake from dormant sleep).
> - **Minor Fit Tweaks:** When assembling the physical print, expect to **trim a small notch in the internal plastic for the speaker wires** and use a **small dab of super glue** to secure the halves neatly. Aside from those two quick tweaks, the display, USB-C port, microphones, battery, speaker, and lanyard loops fit and work great!

---

## Print-Ready Files & Ordering

Ready to print? See the complete step-by-step **[3D Print Ordering & Assembly Guide](ORDERING_GUIDE.md)** with recommended materials and direct upload links for **JLC3DP** (MJF `PA12-HP Nylon` Black / SLA `Imagine Black`), **Craftcloud**, and **PCBWay**.

Upload **only these 2 separate parts** (units: `mm`, quantity: `1` each) from `output/constellation_capsule/`:

| Part | Preferred (`.STEP`) | Fallback (`.STL`) | Dimensions (`mm`) |
|---|---|---|---|
| **Front Shell** | `lyra_capsule_front.step` | `lyra_capsule_front.stl` | `58.0 × 89.85 × 14.5` |
| **Back Shell** | `lyra_capsule_back.step` | `lyra_capsule_back.stl` | `58.0 × 86.0 × 11.9` |

> **Important:** Do **NOT** upload `lyra_capsule_assembly.step` or `lyra_capsule_assembly.stl` for printing — those files combine both halves snapped shut for 3D previewing only.

---

## Customizing the Rear QR Code & Regenerating CAD

By default, the back shell embeds a 25×25 Version-2 QR code pointing to `https://github.com/bjfletc`. You can personalize it to your own GitHub profile, website, or contact URL in seconds:

### 1. Create the Python 3.12+ CAD Environment

```bash
cd enclosure
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Edit Your QR URL in `specs.py`

Open `specs.py` and update `qr_url` inside `CapsuleSpecs`:

```python
qr_url: str = "https://github.com/your-username"
```

*(Keep URLs short — around ≤ 32 characters — so the QR stays Version 2 `25×25` with crisp `1.04 mm` modules that print cleanly on MJF Nylon and SLA Resin.)*

### 3. Rebuild STEP/STL Exports, Renders & Interactive 3D Preview

```bash
.venv/bin/python build_capsule.py
.venv/bin/python render_views.py
.venv/bin/python build_interactive_preview.py
```

### 4. Run Automated 3D B-Rep & Mesh Geometry Verification

```bash
.venv/bin/pytest -v
```

Every build is automatically verified by **11 B-Rep & mesh geometry tests** covering watertight single-body manifold meshes, bounding dimensions, zero front-vs-back shell interference, Waveshare puck / battery / speaker clearance, unobstructed USB-C / mics / buttons / lanyard ears, cable routing corridors, ergonomic thumb reach, and bit-for-bit QR matrix orientation & depth.
