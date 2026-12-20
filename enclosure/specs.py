"""Verified mechanical specifications for the Lyra Charm Constellation Capsule (Option 2).

All hardware measurements are sourced directly from:
  - Waveshare official ESP32-S3-Touch-AMOLED-1.75-B CAD drawing (Ø51.00 x 12.10 mm, ±34° buttons/mics)
  - EEMB LP402535 3.7V 320mAh datasheet (max 37.0 x 25.5 x 4.3 mm)
  - Waveshare 8Ω 2W 2030 cavity speaker (verified 30.0 x 20.0 x 7.0 mm)
  - Ringke Shoulder Slim Strap dual nylon cord loops (~2.0 mm cord)
  - JLC3DP & Craftcloud MJF PA12 / SLA Resin design rules (min wall >= 1.2 mm, QR detail >= 0.85 mm)
"""

from __future__ import annotations

from dataclasses import dataclass

import qrcode
from qrcode.constants import ERROR_CORRECT_M


@dataclass(frozen=True)
class CapsuleSpecs:
    # --- Verified Hardware Envelopes (mm) ---
    waveshare_od: float = 51.00
    waveshare_active_glass_od: float = 43.76
    waveshare_body_h: float = 11.70
    waveshare_total_h: float = 12.10  # includes 0.40 mm raised front glass bevel
    btn_angle_deg: float = 34.0       # PWR (+34°) and BOOT (-34°) on right edge (+X)
    mic_angle_deg: float = 36.0       # MIC1 (+36°) and MIC2 (-36°) flanking USB-C on left edge (-X)

    battery_max_w: float = 37.0       # EEMB LP402535 max length (placed horizontally along X)
    battery_max_h: float = 25.5       # EEMB LP402535 max width (along Y)
    battery_max_t: float = 4.3        # EEMB LP402535 max thickness (along Z)

    speaker_w: float = 30.0           # Waveshare 8Ω 2W 2030 speaker length (along X)
    speaker_h: float = 20.0           # Waveshare 8Ω 2W 2030 speaker width (along Y)
    speaker_t: float = 7.0            # Waveshare 8Ω 2W 2030 speaker thickness (along Z)

    # --- Print & Assembly Tolerances (mm) ---
    fit_clearance: float = 0.30       # radial slip-fit clearance (safe for MJF PA12 ±0.3 mm & SLA ±0.2 mm)
    snap_clearance: float = 0.25      # lip/snap-fit clearance

    # --- Capsule Outer Dimensions (mm) ---
    # Origin (X=0, Y=0) is the center of the Waveshare AMOLED display.
    # Z=0 is the outer front face; +Z goes backward toward the back cover.
    outer_radius_top: float = 29.0    # Outer width = 58.0 mm (3.2 mm side walls around Ø51.6 cradle)
    bottom_y: float = -57.0           # Total capsule height = 29.0 + 57.0 = 86.0 mm
    bottom_corner_r: float = 11.5     # Sleek rounded pill bottom corners (long straight vertical sides)
    front_wall_t: float = 1.6         # Solid front bezel wall
    screen_aperture_d: float = 46.8   # Clear of Ø43.76 active glass; retains Ø51.00 factory bezel
    parting_z: float = 14.5           # Split plane between Front Shell and Back Shell
    total_depth: float = 21.4         # 1.6 front + 12.1 puck + 0.8 standoff + 4.8 battery + 2.1 back wall
    back_wall_t: float = 2.1          # 0.85 mm QR recess + 1.25 mm solid backing
    outer_fillet_r: float = 1.8       # Smooth ergonomic outer edge fillet

    # --- Internal Pockets (mm) ---
    puck_cavity_d: float = 51.60      # 51.00 + 2 * 0.30 mm radial clearance
    puck_cavity_z0: float = 1.60
    puck_cavity_z1: float = 13.70     # 1.60 + 12.10 mm

    # Battery sits centered horizontally at Y = -4.0 mm (Y span: -17.4 to +9.4 mm),
    # leaving a generous 10+ mm tall header bay (Y = +9.4 to +25.8 mm, 5.6 mm deep) for SPK & BAT
    # MX1.25 plugs & wire loops, PLUS wide 4.5-5.1 mm side routing corridors beside the battery!
    battery_center_y: float = -4.0
    battery_pocket_w: float = 38.8    # 37.0 + 1.8 mm clearance
    battery_pocket_h: float = 26.8    # 25.5 + 1.3 mm clearance
    battery_pocket_t: float = 4.8     # 4.3 + 0.5 mm cushion (Z = 14.5 to 19.3 mm)

    # Rear-facing speaker sits in the lower chin bay below the puck retaining ring
    speaker_center_y: float = -39.2   # Y span: -49.9 to -28.5 mm
    speaker_pocket_w: float = 31.4    # 30.0 + 1.4 mm clearance
    speaker_pocket_h: float = 21.4    # 20.0 + 1.4 mm clearance
    speaker_pocket_t: float = 7.6     # 7.0 + 0.6 mm clearance (Z = 11.7 to 19.3 mm)

    # --- Lanyard Hooks (Monolithic on Front Shell for zero pull on snap-fit lid) ---
    lanyard_angle_deg: float = 30.0   # Symmetrical upper-left and upper-right shoulders (60° from 3 o'clock)
    lanyard_hole_r: float = 2.3       # Ø4.6 mm smooth round loop (>2x Ringke cord diameter)

    # --- GitHub Back QR Code (Version 2: 25x25 modules) ---
    qr_url: str = "https://github.com/bjfletc"
    qr_center_y: float = 4.0          # Upper back flat zone (Y = -9.0 to +17.0 mm)
    qr_module_mm: float = 1.04        # 25 * 1.04 = 26.0 mm (> 0.8 mm JLC3DP/Craftcloud min!)
    qr_depth_mm: float = 0.85         # Deep recess for optional white paint-pen contrast fill
    qr_quiet_margin_mm: float = 1.8   # Smooth quiet border around QR grid


SPECS = CapsuleSpecs()


def generate_qr_matrix(url: str = SPECS.qr_url) -> list[list[bool]]:
    """Return a minimal-version boolean QR matrix (True = dark module) with border=0."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=1,
        border=0,
    )
    qr.add_data(url)
    qr.make(fit=True)
    return [[bool(cell) for cell in row] for row in qr.get_matrix()]
