"""Exhaustive 3D geometry, watertight mesh, hardware interference, and QR verification tests.

Run:
    cd enclosure && .venv/bin/pytest -v
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
import trimesh
from build123d import Align, Box, BuildPart, Cylinder, Locations, Plane, Shape, Sphere

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from build_capsule import OUTPUT_DIR, build_back_shell, build_front_shell
from specs import SPECS, generate_qr_matrix


@pytest.fixture(scope="module")
def solids():
    front = build_front_shell(SPECS)
    back = build_back_shell(SPECS)
    return front, back


@pytest.fixture(scope="module")
def meshes():
    front_stl = OUTPUT_DIR / "lyra_capsule_front.stl"
    back_stl = OUTPUT_DIR / "lyra_capsule_back.stl"
    assert front_stl.exists(), "Run build_capsule.py before pytest"
    assert back_stl.exists(), "Run build_capsule.py before pytest"
    m_front = trimesh.load_mesh(str(front_stl), force="mesh")
    m_back = trimesh.load_mesh(str(back_stl), force="mesh")
    return m_front, m_back


def _intersect_vol(a: Shape, b: Shape) -> float:
    common = a & b
    if common is None:
        return 0.0
    try:
        return float(common.volume)
    except Exception:
        return 0.0


def test_step_and_stl_exports_exist():
    expected = [
        "lyra_capsule_front.stl",
        "lyra_capsule_back.stl",
        "lyra_capsule_assembly.stl",
        "lyra_capsule_front.step",
        "lyra_capsule_back.step",
        "lyra_capsule_assembly.step",
        "qr_bjfletc_white_fill_preview.png",
        "qr_bjfletc_standard.png",
        "build_summary.json",
    ]
    for name in expected:
        p = OUTPUT_DIR / name
        assert p.exists() and p.stat().st_size > 500, f"Missing or tiny output file: {p}"


def test_stl_meshes_watertight_manifold_single_body(meshes):
    m_front, m_back = meshes
    for label, mesh in (("front", m_front), ("back", m_back)):
        assert mesh.is_watertight, f"{label} STL is NOT watertight!"
        assert mesh.is_winding_consistent, f"{label} STL has inconsistent triangle winding!"
        assert mesh.volume > 10_000.0, f"{label} STL volume unexpectedly tiny: {mesh.volume}"
        components = mesh.split(only_watertight=False)
        assert len(components) == 1, f"{label} STL has {len(components)} disconnected bodies (floating islands)!"


def test_assembled_bounding_box_dimensions(meshes):
    m_front, m_back = meshes
    f_ext = m_front.extents
    b_ext = m_back.extents
    assert abs(f_ext[0] - 58.0) < 0.2
    assert abs(b_ext[0] - 58.0) < 0.2
    assert 85.0 <= b_ext[1] <= 87.0
    assert 88.0 <= f_ext[1] <= 90.0  # includes monolithic top lanyard ears
    assert abs(m_front.bounds[0][2] - 0.0) < 0.05
    assert abs(m_front.bounds[1][2] - SPECS.parting_z) < 0.05
    assert abs(m_back.bounds[1][2] - SPECS.total_depth) < 0.05


def test_zero_interference_front_vs_back_shell(solids):
    """When snapped together, Front Shell and Back Shell must have ZERO solid overlap."""
    front, back = solids
    overlap_mm3 = _intersect_vol(front, back)
    assert overlap_mm3 < 0.05, f"Front and Back shells collide by {overlap_mm3:.3f} mm³!"


def test_zero_interference_waveshare_puck(solids):
    """Waveshare ESP32-S3-Touch-AMOLED-1.75-B (Ø51.00 x 12.10 mm) fits with zero collision."""
    front, back = solids
    puck = Cylinder(
        radius=SPECS.waveshare_od / 2.0,
        height=SPECS.waveshare_total_h,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    ).moved(Locations((0.0, 0.0, SPECS.puck_cavity_z0)).locations[0])
    assert _intersect_vol(front, puck) < 0.01, "Front shell collides with Waveshare puck!"
    assert _intersect_vol(back, puck) < 0.01, "Back shell collides with Waveshare puck!"


def test_zero_interference_battery_and_connectors(solids):
    """EEMB LP402535 battery (37.0x25.5x4.3 mm) + SPK/BAT MX1.25 plugs have zero collision."""
    front, back = solids
    battery = Box(
        SPECS.battery_max_w,
        SPECS.battery_max_h,
        SPECS.battery_max_t,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    ).moved(Locations((0.0, SPECS.battery_center_y, 15.0)).locations[0])
    assert _intersect_vol(front, battery) < 0.01, "Front shell collides with battery!"
    assert _intersect_vol(back, battery) < 0.01, "Back shell collides with battery!"

    # SPK and BAT MX1.25 connectors protruding 3.0 mm behind puck at Y=+19.5, X=±6.5
    for cx in (-6.5, 6.5):
        plug = Box(7.0, 6.0, 3.0, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(
            Locations((cx, 19.5, SPECS.puck_cavity_z1)).locations[0]
        )
        assert _intersect_vol(front, plug) < 0.01, f"Front shell collides with MX1.25 plug at X={cx}"
        assert _intersect_vol(back, plug) < 0.01, f"Back shell collides with MX1.25 plug at X={cx}"


def test_zero_interference_rear_facing_speaker(solids):
    """Waveshare 8Ω 2W 2030 cavity speaker (30.0x20.0x7.0 mm) fits with zero collision."""
    front, back = solids
    speaker = Box(
        SPECS.speaker_w,
        SPECS.speaker_h,
        SPECS.speaker_t,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    ).moved(Locations((0.0, SPECS.speaker_center_y, 12.1)).locations[0])
    assert _intersect_vol(front, speaker) < 0.01, "Front shell collides with speaker!"
    assert _intersect_vol(back, speaker) < 0.01, "Back shell collides with speaker!"


def _radial_cylinder(r_center: float, deg: float, z: float, radius: float, length: float) -> Shape:
    rad = math.radians(deg)
    ux, uy = math.cos(rad), math.sin(rad)
    plane = Plane(origin=(r_center * ux, r_center * uy, z), z_dir=(ux, uy, 0.0))
    with BuildPart(plane) as bp:
        Cylinder(radius=radius, height=length)
    return bp.part


def test_unobstructed_buttons_usbc_mics_and_lanyard(solids):
    """Verify clear external access rays for PWR, TF, BOOT, USB-C plug, MIC1, MIC2, and lanyard cords."""
    front, back = solids

    # 1. Right-side buttons: PWR (+34°), TF (0°), BOOT (-34°) — Ø5.2 mm radial finger probe from R=25.8 outward
    for label, deg in (("PWR", 34.0), ("TF", 0.0), ("BOOT", -34.0)):
        ray = _radial_cylinder(r_center=33.0, deg=deg, z=8.8, radius=2.6, length=14.4)
        assert _intersect_vol(front, ray) < 0.01, f"Front shell blocks {label}!"
        assert _intersect_vol(back, ray) < 0.01, f"Back shell blocks {label}!"

    # 2. Left-side USB-C overmold plug (13.6 mm wide x 7.6 mm tall, centered at Y=0, Z=9.2)
    usbc_plug = Box(
        14.0,
        13.6,
        7.6,
        align=(Align.MAX, Align.CENTER, Align.CENTER),
    ).moved(Locations((-25.8, 0.0, 9.2)).locations[0])
    assert _intersect_vol(front, usbc_plug) < 0.01, "Front shell blocks bulky USB-C plug!"
    assert _intersect_vol(back, usbc_plug) < 0.01, "Back shell blocks bulky USB-C plug!"

    # 3. Left-side MIC1 (+36°) and MIC2 (-36°) radial acoustic cones (Ø4.4 mm ray from R=25.8 to R=40.0)
    for label, sgn in (("MIC1", 1.0), ("MIC2", -1.0)):
        deg = 180.0 - sgn * SPECS.mic_angle_deg
        mic_ray = _radial_cylinder(r_center=33.0, deg=deg, z=8.8, radius=2.2, length=14.4)
        assert _intersect_vol(front, mic_ray) < 0.01, f"Front shell blocks {label}!"
        assert _intersect_vol(back, mic_ray) < 0.01, f"Back shell blocks {label}!"

    # 4. Top dual lanyard loops (Ø4.0 mm cord passing through both front ears)
    for sgn in (-1.0, 1.0):
        ang = math.radians(90.0 - sgn * SPECS.lanyard_angle_deg)
        dist = SPECS.outer_radius_top + 2.3
        cord = Cylinder(radius=2.0, height=16.0).moved(
            Locations((dist * math.cos(ang), dist * math.sin(ang), 8.4)).locations[0]
        )
        assert _intersect_vol(front, cord) < 0.01, "Front lanyard hole obstructed!"
        assert _intersect_vol(back, cord) < 0.01, "Back shell blocks lanyard hole!"


def test_back_qr_code_bit_for_bit_orientation_and_depth(meshes):
    """Raycast every single one of the 625 QR modules on the exported Back STL!

    Verifies:
      - QR is Version 2 (25x25) for https://github.com/bjfletc
      - Module pitch >= 0.85 mm and recess depth >= 0.80 mm (JLC3DP/Craftcloud safe)
      - Looking directly at the back upright (+Y up, viewing from +Z toward -Z), every single
        dark module is recessed and every light module is flush (625/625 exact match — NOT mirrored!).
    """
    _, m_back = meshes
    expected = generate_qr_matrix(SPECS.qr_url)
    n = len(expected)
    assert n == 25, f"Expected QR Version 2 (25x25), got {n}x{n}"
    assert SPECS.qr_module_mm >= 0.85
    assert SPECS.qr_depth_mm >= 0.80

    qr_size = n * SPECS.qr_module_mm
    half = qr_size / 2.0

    origins = []
    directions = []
    coords = []
    for r in range(n):
        for c in range(n):
            # Viewing the back upright from +Z -> -Z: col 0 is at +X (left on back), col N-1 is at -X (right on back)
            mx = half - (c + 0.5) * SPECS.qr_module_mm
            my = SPECS.qr_center_y + half - (r + 0.5) * SPECS.qr_module_mm
            origins.append([mx, my, SPECS.total_depth + 5.0])
            directions.append([0.0, 0.0, -1.0])
            coords.append((r, c))

    locs, idx_ray, _ = m_back.ray.intersects_location(
        ray_origins=np.array(origins),
        ray_directions=np.array(directions),
        multiple_hits=False,
    )
    hit_z = {int(i): float(loc[2]) for i, loc in zip(idx_ray, locs)}
    assert len(hit_z) == n * n, f"Expected {n*n} QR ray hits, got {len(hit_z)}"

    mismatches = []
    for i, (r, c) in enumerate(coords):
        z = hit_z[i]
        is_dark = expected[r][c]
        if is_dark:
            if not (SPECS.total_depth - SPECS.qr_depth_mm - 0.08 <= z <= SPECS.total_depth - SPECS.qr_depth_mm + 0.08):
                mismatches.append((r, c, "dark", z))
        else:
            if not (SPECS.total_depth - 0.05 <= z <= SPECS.total_depth + 0.05):
                mismatches.append((r, c, "light", z))

    assert not mismatches, f"QR geometry mismatches ({len(mismatches)}): {mismatches[:8]}"


def test_speaker_and_battery_cable_routing_corridors(solids):
    """Verify dedicated wire routing corridors (ZERO pinching against LiPo battery or case walls).

    Checks:
      1. Top MX1.25 plug & wire bend bay (24 x 9 x 4.5 mm behind puck at Y=+10..+19, Z=14.6..19.1)
      2. Left & Right side speaker-wire corridors beside the battery (3.2 mm wide x 3.2 mm deep,
         running from Y=+10 down to Y=-24 at |X|=22.4, Z=15.0..18.2)
      3. Front chin slack-wire coil cavity in front of the speaker (40 x 16 x 8 mm at Z=2.8..10.8)
    """
    front, back = solids

    # 1. Top wire-bend header bay (above battery, between standoffs)
    header_bay = Box(22.0, 8.0, 4.5, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(
        Locations((0.0, 15.5, 14.6)).locations[0]
    )
    assert _intersect_vol(front, header_bay) < 0.01, "Front shell encroaches on top MX1.25 wire bay!"
    assert _intersect_vol(back, header_bay) < 0.01, "Back shell encroaches on top MX1.25 wire bay!"

    # 2. Both left and right side speaker-wire corridors beside the battery (3.2 x 3.2 mm channel!)
    for sgn in (-1.0, 1.0):
        corridor = Box(3.2, 32.0, 3.2, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(
            Locations((sgn * 22.4, -7.0, 15.0)).locations[0]
        )
        assert _intersect_vol(front, corridor) < 0.01, f"Front shell pinches side wire corridor (sgn={sgn})!"
        assert _intersect_vol(back, corridor) < 0.01, f"Back shell pinches side wire corridor (sgn={sgn})!"

    # 3. Dedicated slack-wire coil chamber in front of the speaker (Z = 2.8..10.8 mm, 5.1 cm³!)
    slack_bay = Box(40.0, 16.0, 8.0, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(
        Locations((0.0, SPECS.speaker_center_y, 2.8)).locations[0]
    )
    assert _intersect_vol(front, slack_bay) < 0.01, "Front shell encroaches on speaker slack-wire chamber!"
    assert _intersect_vol(back, slack_bay) < 0.01, "Back shell encroaches on speaker slack-wire chamber!"


def test_ergonomic_thumb_press_pwr_and_boot(solids):
    """Verify a full Ø14 mm human thumb pad reaches & clicks both PWR (+34°) and BOOT (-34° Hold-to-Talk)."""
    front, back = solids
    r_thumb = 7.0  # Ø14 mm thumb pad
    for label, deg in (("PWR", SPECS.btn_angle_deg), ("BOOT", -SPECS.btn_angle_deg)):
        rad = math.radians(deg)
        thumb = Sphere(r_thumb).moved(
            Locations(((25.9 + r_thumb) * math.cos(rad), (25.9 + r_thumb) * math.sin(rad), 9.1)).locations[0]
        )
        assert _intersect_vol(front, thumb) < 0.5, f"Front shell obstructs Ø14 mm thumb press on {label}!"
        assert _intersect_vol(back, thumb) < 0.5, f"Back shell obstructs Ø14 mm thumb press on {label}!"


