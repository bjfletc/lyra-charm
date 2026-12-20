"""Parametric build123d CAD generator for the Lyra Charm Constellation Capsule (Option 2).

Exports print-ready watertight STL and BREP STEP files for:
  - front_shell (holds Waveshare 1.75-B puck, monolithic dual Ringke lanyard hooks,
    scalloped PWR/TF/BOOT right bay, USB-C + dual flared MIC1/MIC2 left ports)
  - back_shell (tool-free 6-point closure: top hinge tongue + 5 cantilevered snap-fit tabs,
    3-point puck retention pads, EEMB LP402535 battery cradle, rear-facing 8Ω 2W 2030
    speaker acoustic chamber + 7-slot grille, recessed 26 mm QR code for https://github.com/bjfletc)
  - assembly_preview (both shells positioned together for inspection)

Run:
    cd enclosure && .venv/bin/python build_capsule.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from build123d import (
    Align,
    Box,
    BuildLine,
    BuildPart,
    BuildSketch,
    CenterArc,
    Circle,
    Compound,
    Cylinder,
    Line,
    Locations,
    Mode,
    Plane,
    RectangleRounded,
    Sphere,
    ThreePointArc,
    export_step,
    export_stl,
    extrude,
    fillet,
    make_face,
)
from PIL import Image, ImageDraw

from specs import SPECS, CapsuleSpecs, generate_qr_matrix

OUTPUT_DIR = Path(__file__).resolve().parent / "output" / "constellation_capsule"


def _capsule_2d_sketch(r_top: float, bottom_y: float, bottom_r: float, z_offset: float = 0.0) -> BuildSketch:
    """Create the smooth vertical pill/capsule 2D cross-section centered on the AMOLED (0, 0)."""
    with BuildSketch(Plane.XY.offset(z_offset)) as sk:
        with BuildLine():
            ThreePointArc((-r_top, 0.0), (0.0, r_top), (r_top, 0.0))
            Line((r_top, 0.0), (r_top, bottom_y + bottom_r))
            br_cx = r_top - bottom_r
            br_cy = bottom_y + bottom_r
            ThreePointArc(
                (r_top, br_cy),
                (br_cx + bottom_r * math.cos(-math.pi / 4), br_cy + bottom_r * math.sin(-math.pi / 4)),
                (br_cx, bottom_y),
            )
            bl_cx = -r_top + bottom_r
            Line((br_cx, bottom_y), (bl_cx, bottom_y))
            ThreePointArc(
                (bl_cx, bottom_y),
                (bl_cx + bottom_r * math.cos(-3 * math.pi / 4), br_cy + bottom_r * math.sin(-3 * math.pi / 4)),
                (-r_top, br_cy),
            )
            Line((-r_top, br_cy), (-r_top, 0.0))
        make_face()
    return sk


def _arc_sector_sketch(
    r_in: float, r_out: float, angle_start_deg: float, angle_span_deg: float, z_offset: float = 0.0
) -> BuildSketch:
    """Create a clean 2D annular arc sector centered at (0, 0)."""
    a0 = math.radians(angle_start_deg)
    a1 = math.radians(angle_start_deg + angle_span_deg)
    with BuildSketch(Plane.XY.offset(z_offset)) as sk:
        with BuildLine():
            CenterArc((0.0, 0.0), r_in, angle_start_deg, angle_span_deg)
            Line((r_in * math.cos(a1), r_in * math.sin(a1)), (r_out * math.cos(a1), r_out * math.sin(a1)))
            CenterArc((0.0, 0.0), r_out, angle_start_deg + angle_span_deg, -angle_span_deg)
            Line((r_out * math.cos(a0), r_out * math.sin(a0)), (r_in * math.cos(a0), r_in * math.sin(a0)))
        make_face()
    return sk


def build_front_shell(s: CapsuleSpecs = SPECS):
    """Build the monolithic Front Shell with dual top lanyard ears, puck cradle, and side openings."""
    wall = s.outer_radius_top - (s.puck_cavity_d / 2.0)  # 29.0 - 25.8 = 3.2 mm
    inner_r_top = s.puck_cavity_d / 2.0                 # 25.8 mm
    inner_bottom_y = s.bottom_y + wall                  # -53.8 mm
    inner_bottom_r = max(4.0, s.bottom_corner_r - wall) # 8.3 mm

    with BuildPart() as part:
        # 1. Outer capsule solid from Z=0 to parting_z (14.5 mm)
        outer_sk = _capsule_2d_sketch(s.outer_radius_top, s.bottom_y, s.bottom_corner_r)
        extrude(outer_sk.sketch, amount=s.parting_z)

        # 2. Monolithic dual top lanyard shoulder ears on the Front Shell
        #    Centered along Z = 5.0..11.8 mm (6.8 mm thick) so lanyard tension NEVER pulls on the back lid!
        ear_z_center = 8.4
        ear_thickness = 6.8
        ear_outer_r = 6.0
        for sign in (-1.0, 1.0):
            ang = math.radians(90.0 - sign * s.lanyard_angle_deg)
            dist = s.outer_radius_top + 2.0
            ex = dist * math.cos(ang)
            ey = dist * math.sin(ang)
            with Locations((ex, ey, ear_z_center)):
                Cylinder(radius=ear_outer_r, height=ear_thickness, mode=Mode.ADD)
            neck_dist = s.outer_radius_top - 2.2
            nx = neck_dist * math.cos(ang)
            ny = neck_dist * math.sin(ang)
            with Locations(((ex + nx) / 2.0, (ey + ny) / 2.0, ear_z_center)):
                Cylinder(radius=ear_outer_r * 0.92, height=ear_thickness, mode=Mode.ADD)

        # Smooth ergonomic fillet along the outer front perimeter (Z=0 face edges)
        front_edges = part.edges().filter_by(lambda e: abs(e.center().Z) < 0.05)
        if front_edges:
            fillet(front_edges, radius=min(s.outer_fillet_r, 1.5))

        # Punch smooth lanyard holes (Ø4.6 mm > 2x Ringke cord)
        for sign in (-1.0, 1.0):
            ang = math.radians(90.0 - sign * s.lanyard_angle_deg)
            dist = s.outer_radius_top + 2.3
            ex = dist * math.cos(ang)
            ey = dist * math.sin(ang)
            with Locations((ex, ey, ear_z_center)):
                Cylinder(radius=s.lanyard_hole_r, height=ear_thickness + 4.0, mode=Mode.SUBTRACT)

        # 3. Front AMOLED display window (Ø46.8 mm through front wall) + gentle 45° front bezel flare
        with Locations((0.0, 0.0, 0.0)):
            Cylinder(
                radius=s.screen_aperture_d / 2.0,
                height=s.front_wall_t + 2.0,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
                mode=Mode.SUBTRACT,
            )
            with BuildSketch(Plane.XY) as flare_sk:
                Circle(s.screen_aperture_d / 2.0 + 0.8)
            extrude(flare_sk.sketch, amount=0.8, taper=45.0, mode=Mode.SUBTRACT)

        # 4. Precision circular cradle for Waveshare ESP32-S3-Touch-AMOLED-1.75-B (Ø51.6 mm, Z=1.6..14.5)
        with Locations((0.0, 0.0, s.puck_cavity_z0)):
            Cylinder(
                radius=inner_r_top,
                height=s.parting_z - s.puck_cavity_z0 + 0.5,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
                mode=Mode.SUBTRACT,
            )

        # 5. Lower chin internal cavity (Z = 2.0..14.5 mm)
        #    Cuts the full lower interior below Y = -20.5 mm EXCEPT for a 2.0 mm concentric puck
        #    retaining ring (R = 25.8..27.8 mm), leaving open room on both sides for snap tabs AND
        #    full front clearance for the 7 mm thick rear-facing speaker!
        lower_inner_sk = _capsule_2d_sketch(inner_r_top, inner_bottom_y, inner_bottom_r, z_offset=2.0)
        with BuildPart(mode=Mode.PRIVATE) as chin_tool:
            extrude(lower_inner_sk.sketch, amount=s.parting_z - 2.0 + 0.5)
            # Clip to Y <= -20.5 mm
            with Locations((0.0, -20.5, 0.0)):
                Box(100.0, 80.0, 30.0, align=(Align.CENTER, Align.MIN, Align.MIN), mode=Mode.SUBTRACT)
            # Preserve 2.0 mm concentric puck retaining ring (R = 27.8 mm) around the puck
            with Locations((0.0, 0.0, 0.0)):
                Cylinder(
                    radius=inner_r_top + 2.0,
                    height=30.0,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.SUBTRACT,
                )
        part.part -= chin_tool.part

        # Wire pass-through channel through the puck retaining ring at bottom center (X=0, Y=-26.8, Z=10.5..14.5)
        with Locations((0.0, -26.8, 10.5)):
            Box(16.0, 5.5, 4.5, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        # 6. Stepped perimeter alignment rebate along parting face (Z = 13.0..14.5 mm)
        #    Leaves 1.45 mm solid outer rim wall around the entire capsule perimeter.
        rebate_r = s.outer_radius_top - 1.45  # 27.55 mm
        rebate_bot_y = s.bottom_y + 1.45
        rebate_bot_r = s.bottom_corner_r - 1.45
        rebate_sk = _capsule_2d_sketch(rebate_r, rebate_bot_y, rebate_bot_r, z_offset=s.parting_z - 1.5)
        extrude(rebate_sk.sketch, amount=2.0, mode=Mode.SUBTRACT)

        # 7. RIGHT SIDE (+X): Radial scalloped finger bay for PWR (+34°), TF (0°), and BOOT (-34°)
        #    Circular arc cutout from -41° to +44° (R = 24.5..44.0 mm, Z = 3.2..14.5 mm) PLUS an ergonomic
        #    Ø15.2 mm spherical thumb-scoop dish leading directly onto BOOT (-34°, Hold-to-Talk!) so a full
        #    Ø14 mm thumb pad clicks & holds BOOT effortlessly without touching any sharp vertical edge!
        right_bay_sk = _arc_sector_sketch(24.5, 44.0, -41.0, 85.0, z_offset=3.2)
        extrude(right_bay_sk.sketch, amount=s.parting_z - 3.2 + 0.5, mode=Mode.SUBTRACT)

        # Ergonomic Ø15.2 mm thumb-scoop capsule along -34° leading directly onto BOOT (Hold-to-Talk!)
        # Built as a single fused Sphere + radial Cylinder tool so OCCT exports 100% watertight meshes!
        boot_rad = math.radians(-s.btn_angle_deg)
        ux, uy = math.cos(boot_rad), math.sin(boot_rad)
        boot_scoop_r = 7.6
        boot_scoop_pos = ((25.9 + 7.0) * ux, (25.9 + 7.0) * uy, 9.1)
        boot_plane = Plane(origin=boot_scoop_pos, z_dir=(ux, uy, 0.0))
        with BuildPart(boot_plane, mode=Mode.PRIVATE) as thumb_tool:
            Sphere(radius=boot_scoop_r)
            Cylinder(radius=boot_scoop_r, height=16.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
        part.part -= thumb_tool.part

        # 8. LEFT SIDE (-X): Generous U-shaped USB-C port (180°) + Dual Flared MIC1/MIC2 Ports (±36°)
        #    USB-C: 15.2 mm wide (Y = -7.6..+7.6) x 10.0 mm tall (Z = 4.5..14.5 mm) for thick Anker cables!
        with Locations((-18.0, 0.0, 4.5)):
            Box(
                18.0,
                15.2,
                s.parting_z - 4.5 + 0.5,
                align=(Align.MAX, Align.CENTER, Align.MIN),
                mode=Mode.SUBTRACT,
            )

        # Dual flared acoustic funnels for MIC1 (+36°) and MIC2 (-36°) on the left (-X) edge!
        # Center height Z = 8.8 mm (aligned with Waveshare PCB MEMS mic apertures).
        # Uses explicit radial Plane(origin, z_dir) -> ZERO Euler-angle ambiguity!
        for sign in (-1.0, 1.0):
            ang = math.radians(180.0 - sign * s.mic_angle_deg)
            ux, uy = math.cos(ang), math.sin(ang)
            r_outer_surf = s.outer_radius_top if sign > 0 else (s.outer_radius_top / math.cos(math.radians(s.mic_angle_deg)))
            r_mid = (inner_r_top + r_outer_surf) / 2.0
            bore_plane = Plane(origin=(r_mid * ux, r_mid * uy, 8.8), z_dir=(ux, uy, 0.0))
            with BuildPart(bore_plane, mode=Mode.PRIVATE) as bore_tool:
                Cylinder(radius=2.8, height=(r_outer_surf - inner_r_top) + 12.0)  # Ø5.6 mm inner bore
            part.part -= bore_tool.part

            flare_plane = Plane(origin=((r_outer_surf + 0.3) * ux, (r_outer_surf + 0.3) * uy, 8.8), z_dir=(ux, uy, 0.0))
            with BuildPart(flare_plane, mode=Mode.PRIVATE) as flare_tool:
                Cylinder(radius=3.6, height=3.8)  # Ø7.2 mm outer acoustic horn flare
            part.part -= flare_tool.part

        # 9. 6-Point Tool-Free Closure Receivers:
        #    (a) Top-Center Hinge Tongue Slot (12 o'clock, ±13°, R = 26.95..27.70 mm, Z = 11.5..13.1 mm)
        #        Strictly OUTSIDE the Ø51.6 mm puck cavity (R = 25.8 mm), leaving 1.30 mm outer wall!
        top_slot_sk = _arc_sector_sketch(26.95, 27.70, 90.0 - 13.0, 26.0, z_offset=11.5)
        extrude(top_slot_sk.sketch, amount=1.7, mode=Mode.SUBTRACT)
        # Open lead-in ramp from parting rebate down to Z = 11.5 mm along R = 25.85..27.10 mm
        top_lead_sk = _arc_sector_sketch(25.85, 27.10, 90.0 - 13.0, 26.0, z_offset=11.5)
        extrude(top_lead_sk.sketch, amount=3.2, mode=Mode.SUBTRACT)

        #    (b) 4 Side Snap-Fit Catch Pockets (Mid Y=-30.5, Lower Y=-41.5; Z = 9.4..11.4 mm)
        #        Leaves 2.10 mm solid outer side wall (R_outer = 29.0, pocket outer = 26.9 mm)!
        for sx_sgn in (-1.0, 1.0):
            for sy in (-30.5, -41.5):
                with Locations((sx_sgn * (inner_r_top + 0.50), sy, 9.4)):
                    Box(1.20, 6.8, 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        #    (c) Bottom-Center Snap-Fit Catch Pocket (X=0, Y = -54.35 mm; Z = 9.4..11.4 mm)
        #        Leaves 2.05 mm solid outer bottom wall!
        with Locations((0.0, inner_bottom_y - 0.55, 9.4)):
            Box(8.2, 1.20, 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

        # Subtle fingernail pry notch at very bottom parting seam (X=0, Y=-57.0, Z=13.3..14.5)
        with Locations((0.0, s.bottom_y, s.parting_z - 1.2)):
            Box(8.4, 2.2, 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

    return part.part


def build_back_shell(s: CapsuleSpecs = SPECS):
    """Build the tool-free Snap-Fit Back Shell with Battery Tray, Rear Speaker Grille & GitHub QR."""
    wall = s.outer_radius_top - (s.puck_cavity_d / 2.0)  # 3.2 mm
    inner_r_top = s.puck_cavity_d / 2.0                 # 25.8 mm
    inner_bottom_y = s.bottom_y + wall                  # -53.8 mm
    inner_bottom_r = max(4.0, s.bottom_corner_r - wall) # 8.3 mm
    back_depth = s.total_depth - s.parting_z            # 6.9 mm
    inner_back_z = s.total_depth - s.back_wall_t        # 19.3 mm

    with BuildPart() as part:
        # 1. Outer back shell body from Z = parting_z (14.5) to Z = total_depth (21.4 mm)
        outer_sk = _capsule_2d_sketch(s.outer_radius_top, s.bottom_y, s.bottom_corner_r, z_offset=s.parting_z)
        extrude(outer_sk.sketch, amount=back_depth)

        # Smooth ergonomic fillet along the outer back perimeter (Z = total_depth face)
        back_edges = part.edges().filter_by(lambda e: abs(e.center().Z - s.total_depth) < 0.05)
        if back_edges:
            fillet(back_edges, radius=min(s.outer_fillet_r, 1.5))

        # 2. Hollow internal cavity from Z = parting_z (14.5) to Z = inner_back_z (19.3 mm)
        hollow_sk = _capsule_2d_sketch(inner_r_top, inner_bottom_y, inner_bottom_r, z_offset=s.parting_z - 0.5)
        extrude(hollow_sk.sketch, amount=(inner_back_z - s.parting_z) + 0.5, mode=Mode.SUBTRACT)

        # 3. Stepped perimeter alignment collar rising forward into Front Shell's rebate
        #    (Z = 13.2..14.5 mm, R = 25.90..27.30 mm -> 0.25 mm clearance from 27.55 rebate, 0.10 mm clear of puck!)
        collar_outer_r = s.outer_radius_top - 1.45 - s.snap_clearance  # 27.30 mm
        collar_inner_r = inner_r_top + 0.10                            # 25.90 mm
        collar_out_sk = _capsule_2d_sketch(
            collar_outer_r,
            s.bottom_y + (s.outer_radius_top - collar_outer_r),
            s.bottom_corner_r - (s.outer_radius_top - collar_outer_r),
            z_offset=s.parting_z - 1.3,
        )
        collar_in_sk = _capsule_2d_sketch(
            collar_inner_r,
            s.bottom_y + (s.outer_radius_top - collar_inner_r),
            s.bottom_corner_r - (s.outer_radius_top - collar_inner_r),
            z_offset=s.parting_z - 1.4,
        )
        extrude(collar_out_sk.sketch, amount=1.5, mode=Mode.ADD)
        extrude(collar_in_sk.sketch, amount=1.9, mode=Mode.SUBTRACT)

        # Clear collar along right button bay (-42°..+46°) and left USB-C/MIC zone (134°..222°)
        right_clr_sk = _arc_sector_sketch(24.5, 44.0, -42.0, 88.0, z_offset=s.parting_z - 1.8)
        extrude(right_clr_sk.sketch, amount=2.3, mode=Mode.SUBTRACT)
        left_clr_sk = _arc_sector_sketch(24.5, 44.0, 134.0, 88.0, z_offset=s.parting_z - 1.8)
        extrude(left_clr_sk.sketch, amount=2.3, mode=Mode.SUBTRACT)

        # Matching smooth ergonomic thumb-scoop bevel on Back Shell's right rim behind BOOT (-34°)
        boot_rad = math.radians(-s.btn_angle_deg)
        ux, uy = math.cos(boot_rad), math.sin(boot_rad)
        boot_scoop_r = 7.6
        boot_scoop_pos = ((25.9 + 7.0) * ux, (25.9 + 7.0) * uy, 9.1)
        boot_plane = Plane(origin=boot_scoop_pos, z_dir=(ux, uy, 0.0))
        with BuildPart(boot_plane, mode=Mode.PRIVATE) as back_thumb_tool:
            Sphere(radius=boot_scoop_r)
            Cylinder(radius=boot_scoop_r, height=16.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
        part.part -= back_thumb_tool.part

        # 4. 6-Point Tool-Free Closure Hooks:
        #    (a) Top-Center Positive Hinge Tongue (12 o'clock, ±11°, R = 25.95..26.95 mm, Z = 11.7..14.5 mm)
        #        Strictly OUTSIDE the Ø51.6 mm puck (R = 25.8 mm) -> ZERO puck collision!
        top_beam_sk = _arc_sector_sketch(25.95, 26.95, 90.0 - 11.0, 22.0, z_offset=11.7)
        extrude(top_beam_sk.sketch, amount=s.parting_z - 11.7 + 0.3, mode=Mode.ADD)
        # Outward catch lip on top hinge tongue (R = 26.90..27.55 mm, Z = 11.75..12.85 mm)
        top_lip_sk = _arc_sector_sketch(26.90, 27.55, 90.0 - 10.5, 21.0, z_offset=11.75)
        extrude(top_lip_sk.sketch, amount=1.10, mode=Mode.ADD)

        #    (b) 4 Cantilevered Side Snap-Fit Tabs (Mid Y=-30.5, Lower Y=-41.5; Z = 9.5..14.5 mm)
        tab_beam_t = 1.25
        tab_width = 5.8
        tab_z_tip = 9.5
        tab_h = s.parting_z - tab_z_tip  # 5.0 mm flexible cantilever beam
        for sgn in (-1.0, 1.0):
            tx = sgn * (inner_r_top - 0.20 - tab_beam_t / 2.0)  # ±24.975 mm (0.20 mm wall clearance)
            for ty in (-30.5, -41.5):
                # Cantilever beam anchored cleanly to the back shell sidewall at Z=14.5..16.2
                with Locations((tx, ty, tab_z_tip)):
                    Box(tab_beam_t, tab_width, tab_h + 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
                # Anchor gusset connecting beam root into the inner sidewall at Z = 14.5..16.2
                with Locations((sgn * (inner_r_top - 0.1), ty, s.parting_z)):
                    Box(0.8, tab_width, 1.8, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
                # Outward catch hook barb (protrudes +0.65 mm into Front Shell catch pocket at Z = 9.6..11.0)
                with Locations((tx + sgn * (tab_beam_t / 2.0 + 0.32), ty, 9.6)):
                    Box(0.65, tab_width - 0.4, 1.4, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)

        #    (c) Bottom-Center Cantilevered Snap-Fit Tab (X=0, Y = -52.975 mm; Z = 9.5..14.5 mm)
        bot_ty = inner_bottom_y + 0.20 + tab_beam_t / 2.0  # -52.975 mm
        with Locations((0.0, bot_ty, tab_z_tip)):
            Box(7.2, tab_beam_t, tab_h + 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
        with Locations((0.0, inner_bottom_y + 0.1, s.parting_z)):
            Box(7.2, 0.8, 1.8, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
        with Locations((0.0, bot_ty - (tab_beam_t / 2.0 + 0.32), 9.6)):
            Box(6.8, 0.65, 1.4, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)

        # 5. Three-Point Kinematic Puck Retention Standoffs (hold Waveshare puck snug with zero rattle)
        #    Positioned on flat black rim areas clear of battery, 8-pin header, MX1.25 plugs, AND side wire channels!
        standoff_z_tip = s.puck_cavity_z1 + 0.20  # 13.90 mm (0.20 mm gentle clearance behind Z=13.70 puck)
        standoff_h = inner_back_z - standoff_z_tip
        for px, py in ((0.0, -23.0), (-14.5, 17.0), (14.5, 17.0)):
            with Locations((px, py, standoff_z_tip)):
                Cylinder(
                    radius=1.7,
                    height=standoff_h + 0.3,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.ADD,
                )

        # 6. Internal EEMB LP402535 Battery Cradle Rails (38.8 x 26.8 mm centered at Y = -4.0 mm)
        #    Upper corners are kept open above Y = +5.5 mm so the twisted speaker wire routes cleanly
        #    around the battery through a 4.5-5.1 mm wide side corridor without ever crossing the LiPo pouch!
        rail_t = 1.3
        rail_h = 3.2
        bx_half = s.battery_pocket_w / 2.0 + rail_t / 2.0
        by_bot = s.battery_center_y - s.battery_pocket_h / 2.0 - rail_t / 2.0
        by_top = s.battery_center_y + s.battery_pocket_h / 2.0 + rail_t / 2.0
        side_rail_top = s.battery_center_y + s.battery_pocket_h / 2.0 - 4.0  # +5.4 mm (leaves wide upper wire entry!)
        side_rail_bot = by_bot - rail_t / 2.0
        side_rail_h = side_rail_top - side_rail_bot
        side_rail_cy = (side_rail_top + side_rail_bot) / 2.0
        for sgn in (-1.0, 1.0):
            with Locations((sgn * bx_half, side_rail_cy, inner_back_z - rail_h)):
                Box(
                    rail_t,
                    side_rail_h,
                    rail_h + 0.3,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.ADD,
                )
        # Solid bottom isolation wall separating battery from lower speaker bay
        with Locations((0.0, by_bot, inner_back_z - rail_h)):
            Box(
                s.battery_pocket_w + 2 * rail_t,
                rail_t,
                rail_h + 0.3,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
                mode=Mode.ADD,
            )
        # Split top retention lips (leaves 14 mm center gap for battery wire loop to BAT MX1.25 plug
        # AND leaves the outer upper corners open for 4.5+ mm speaker wire routing!)
        for sgn in (-1.0, 1.0):
            with Locations((sgn * 12.0, by_top, inner_back_z - rail_h)):
                Box(
                    10.0,
                    rail_t,
                    rail_h + 0.3,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.ADD,
                )

        # 7. Internal Rear-Facing Speaker Cradle (31.4 x 21.4 mm centered at Y = -39.2 mm)
        #    4.6 mm tall acoustic walls rising from inner_back_z (19.3 -> 14.7 mm, staying strictly inside Back Shell!)
        spk_rail_t = 1.2
        spk_rail_h = 4.6
        sx_half = s.speaker_pocket_w / 2.0 + spk_rail_t / 2.0
        sy_top = s.speaker_center_y + s.speaker_pocket_h / 2.0 + spk_rail_t / 2.0
        sy_bot = s.speaker_center_y - s.speaker_pocket_h / 2.0 - spk_rail_t / 2.0
        for sgn in (-1.0, 1.0):
            with Locations((sgn * sx_half, s.speaker_center_y, inner_back_z - spk_rail_h)):
                Box(
                    spk_rail_t,
                    s.speaker_pocket_h + 2 * spk_rail_t,
                    spk_rail_h + 0.3,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.ADD,
                )
        with Locations((0.0, sy_bot, inner_back_z - spk_rail_h)):
            Box(
                s.speaker_pocket_w + 2 * spk_rail_t,
                spk_rail_t,
                spk_rail_h + 0.3,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
                mode=Mode.ADD,
            )
        # Top speaker wall with center 10 mm wire exit slot up toward SPK plug
        for sgn in (-1.0, 1.0):
            with Locations((sgn * 11.2, sy_top, inner_back_z - spk_rail_h)):
                Box(
                    11.4,
                    spk_rail_t,
                    spk_rail_h + 0.3,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.ADD,
                )

        # 8. REAR-FACING SPEAKER ACOUSTIC GRILLE (through back wall at Y = -39.2 mm)
        #    7 clean parallel acoustic slots (1.8 mm wide, 3.2 mm pitch, rounded ends) -> >45% open area!
        slot_xs = [-9.6, -6.4, -3.2, 0.0, 3.2, 6.4, 9.6]
        slot_lens = [10.0, 13.0, 14.6, 15.4, 14.6, 13.0, 10.0]
        with BuildSketch(Plane.XY.offset(inner_back_z - 0.5)) as grille_sk:
            for gx, glen in zip(slot_xs, slot_lens):
                with Locations((gx, s.speaker_center_y)):
                    RectangleRounded(1.8, glen, radius=0.85)
        extrude(grille_sk.sketch, amount=s.back_wall_t + 1.5, mode=Mode.SUBTRACT)

        # 9. RECESSED BACK QR CODE for https://github.com/bjfletc (Version 2: 25 x 25 modules!)
        #    When looking directly at the BACK face (from +Z toward -Z, upright with +Y up):
        #    Left-to-right on the back is +X -> -X, so col 0 goes at +half_qr and col N-1 goes at -half_qr!
        qr_matrix = generate_qr_matrix(s.qr_url)
        n_mod = len(qr_matrix)
        qr_size = n_mod * s.qr_module_mm
        half_qr = qr_size / 2.0
        mod_cut = s.qr_module_mm + 0.02
        with BuildSketch(Plane.XY.offset(s.total_depth - s.qr_depth_mm)) as qr_sk:
            for r, row in enumerate(qr_matrix):
                for c, is_dark in enumerate(row):
                    if not is_dark:
                        continue
                    mx = half_qr - (c + 0.5) * s.qr_module_mm
                    my = s.qr_center_y + half_qr - (r + 0.5) * s.qr_module_mm
                    with Locations((mx, my)):
                        RectangleRounded(mod_cut, mod_cut, radius=0.05)
        extrude(qr_sk.sketch, amount=s.qr_depth_mm + 0.5, mode=Mode.SUBTRACT)

        # Subtle recessed frame around the QR quiet zone (0.55 mm wide x 0.45 mm deep)
        frame_outer = qr_size + 2 * s.qr_quiet_margin_mm + 1.1
        frame_inner = qr_size + 2 * s.qr_quiet_margin_mm
        with BuildSketch(Plane.XY.offset(s.total_depth - 0.45)) as frame_sk:
            with Locations((0.0, s.qr_center_y)):
                RectangleRounded(frame_outer, frame_outer, radius=2.2)
                RectangleRounded(frame_inner, frame_inner, radius=1.6, mode=Mode.SUBTRACT)
        extrude(frame_sk.sketch, amount=0.8, mode=Mode.SUBTRACT)

    return part.part


def render_qr_verification_png(out_path: Path, url: str = SPECS.qr_url) -> dict:
    """Save crisp PNGs matching the exact 3D QR geometry for instant phone scan testing."""
    matrix = generate_qr_matrix(url)
    n = len(matrix)
    scale = 18
    border = 4
    img_px = (n + 2 * border) * scale

    # White-paint-filled Matte Black preview
    img = Image.new("RGB", (img_px, img_px), color=(24, 24, 28))
    draw = ImageDraw.Draw(img)
    for r, row in enumerate(matrix):
        for c, is_dark in enumerate(row):
            if is_dark:
                x0 = (c + border) * scale
                y0 = (r + border) * scale
                draw.rectangle([x0, y0, x0 + scale - 1, y0 + scale - 1], fill=(245, 245, 250))
    img.save(out_path)

    # Standard dark-on-light QR PNG
    std_img = Image.new("RGB", (img_px, img_px), color=(255, 255, 255))
    sdraw = ImageDraw.Draw(std_img)
    for r, row in enumerate(matrix):
        for c, is_dark in enumerate(row):
            if is_dark:
                x0 = (c + border) * scale
                y0 = (r + border) * scale
                sdraw.rectangle([x0, y0, x0 + scale - 1, y0 + scale - 1], fill=(0, 0, 0))
    std_path = out_path.with_name("qr_bjfletc_standard.png")
    std_img.save(std_path)

    return {
        "url": url,
        "modules": n,
        "module_mm": SPECS.qr_module_mm,
        "qr_size_mm": round(n * SPECS.qr_module_mm, 2),
        "recess_depth_mm": SPECS.qr_depth_mm,
        "white_fill_png": out_path.name,
        "standard_png": std_path.name,
    }


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print("Building Lyra Constellation Capsule (Option 2)...")

    front = build_front_shell(SPECS)
    back = build_back_shell(SPECS)
    assembly = Compound(children=[front, back])

    # Export print-ready STL (fine 0.03 mm linear tolerance for silky curves & crisp QR corners)
    export_stl(front, str(OUTPUT_DIR / "lyra_capsule_front.stl"), tolerance=0.03, angular_tolerance=0.1)
    export_stl(back, str(OUTPUT_DIR / "lyra_capsule_back.stl"), tolerance=0.03, angular_tolerance=0.1)
    export_stl(assembly, str(OUTPUT_DIR / "lyra_capsule_assembly.stl"), tolerance=0.05, angular_tolerance=0.15)

    # Export true BREP STEP files (highest precision for JLC3DP / Craftcloud / PCBWay!)
    export_step(front, str(OUTPUT_DIR / "lyra_capsule_front.step"))
    export_step(back, str(OUTPUT_DIR / "lyra_capsule_back.step"))
    export_step(assembly, str(OUTPUT_DIR / "lyra_capsule_assembly.step"))

    qr_info = render_qr_verification_png(OUTPUT_DIR / "qr_bjfletc_white_fill_preview.png")

    front_bb = front.bounding_box()
    back_bb = back.bounding_box()
    summary = {
        "design": "Option 2 — Constellation Capsule (Tool-Free 6-Point Hinge + Snap-Fit)",
        "recommended_color": "Matte Black (MJF PA12-HP Nylon Black or SLA Imagine Black Resin)",
        "front_shell": {
            "size_mm": [round(front_bb.size.X, 2), round(front_bb.size.Y, 2), round(front_bb.size.Z, 2)],
            "z_range_mm": [round(front_bb.min.Z, 2), round(front_bb.max.Z, 2)],
            "volume_cm3": round(front.volume / 1000.0, 2),
            "is_valid": bool(front.is_valid),
        },
        "back_shell": {
            "size_mm": [round(back_bb.size.X, 2), round(back_bb.size.Y, 2), round(back_bb.size.Z, 2)],
            "z_range_mm": [round(back_bb.min.Z, 2), round(back_bb.max.Z, 2)],
            "volume_cm3": round(back.volume / 1000.0, 2),
            "is_valid": bool(back.is_valid),
        },
        "total_volume_cm3": round((front.volume + back.volume) / 1000.0, 2),
        "qr": qr_info,
    }
    (OUTPUT_DIR / "build_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
