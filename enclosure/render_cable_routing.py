"""Generate high-resolution 3D cable-routing assembly renders + interactive 3D WebGL X-Ray viewer.

Shows exact 3D routing for:
  - Waveshare ESP32-S3-Touch-AMOLED-1.75-B (kept inside factory black bezel)
  - EEMB LP402535 320mAh LiPo battery + BAT MX1.25 wire loop in top header bay
  - Waveshare 8Ω 2W 2030 rear-facing speaker + twisted wire down side corridor + chin slack coil
  - Front Shell (lanyard ears, BOOT thumb scoop) & Back Shell (battery/speaker cradles, 6 snap locks)

Run:
    cd enclosure && .venv/bin/python render_cable_routing.py
"""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np
import trimesh

from specs import SPECS, generate_qr_matrix

OUT_DIR = Path(__file__).resolve().parent / "output" / "constellation_capsule"


def _catmull_rom_chain(pts: list[tuple[float, float, float]], samples_per_seg: int = 16) -> np.ndarray:
    """Smooth 3D spline through control points."""
    p = [np.array(pts[0], dtype=float)] + [np.array(x, dtype=float) for x in pts] + [np.array(pts[-1], dtype=float)]
    out = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for j in range(samples_per_seg):
            t = j / samples_per_seg
            t2, t3 = t * t, t * t * t
            pt = 0.5 * (
                (2 * p1)
                + (-p0 + p2) * t
                + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
                + (-p0 + 3 * p1 - 3 * p2 + p3) * t3
            )
            out.append(pt)
    out.append(np.array(pts[-1], dtype=float))
    return np.array(out)


def _wire_paths() -> dict[str, np.ndarray]:
    """Exact 3D routing coordinates (in capsule mm coords: X=right front, Y=up, Z=0 front -> 21.4 back).

    Verified against Waveshare ESP32-S3-Touch-AMOLED-1.75-B back photo:
      - SPK MX1.25 socket: (+6.5, +19.5, 13.7)  [top-left when viewing back = +X front coords!]
      - BAT MX1.25 socket: (-6.5, +19.5, 13.7)  [top-right when viewing back = -X front coords!]
    """
    # 1. Battery wire: exits top of EEMB battery (Kapton tape edge at Y=+8.8, Z=17.2) ->
    #    passes up through 14 mm center gap -> gentle flat C-loop in 10x38x5.6 mm top header bay ->
    #    plugs into BAT socket at (-6.5, +19.5, 13.7)! ZERO crossing over the LiPo pouch!
    bat_pts = [
        (-2.5, 8.8, 17.2),
        (-3.5, 12.2, 17.2),
        (-10.5, 13.5, 16.8),
        (-11.5, 16.8, 16.2),
        (-7.5, 18.8, 15.6),
        (-6.5, 19.5, 14.0),
    ]

    # 2. Twisted Speaker wire: plugs into SPK socket (+6.5, +19.5, 13.7) ->
    #    curves over to +X right side corridor (above the +14.5/+17.0 standoff & open upper battery corner) ->
    #    runs straight down the 4.5-5.1 mm wide side corridor beside the battery rail (X=+22.4, Z=16.8) ->
    #    passes below battery bottom rail (Y=-18.7) -> drops forward into the HUGE 11.5 cm³ chin slack-wire
    #    chamber in front of the speaker (Z=4.0..10.5) -> makes 2 loose oval loops -> exits up into the
    #    2030 rear-facing speaker at (0, -29.2, 15.2)!
    spk_pts = [
        (6.5, 19.5, 14.0),
        (9.5, 20.6, 15.8),
        (16.5, 19.2, 16.8),
        (21.8, 12.5, 16.8),
        (22.5, 3.0, 16.8),
        (22.5, -9.0, 16.8),
        (22.4, -19.5, 16.8),
        (20.5, -24.5, 14.2),
        (16.5, -30.5, 8.2),
        # Loose slack-wire oval coil #1 in front chin bay (Z = 5.5..8.5, plenty of room in Z=2.0..12.1!)
        (15.0, -44.0, 7.2),
        (0.0, -47.0, 6.8),
        (-15.5, -43.5, 6.8),
        (-16.0, -32.5, 7.2),
        (0.0, -30.2, 7.8),
        # Loose slack-wire oval coil #2
        (12.5, -33.5, 9.2),
        (11.0, -42.5, 9.5),
        (-10.0, -42.5, 9.8),
        (-11.0, -33.5, 10.6),
        (-3.5, -29.5, 12.8),
        (0.0, -29.8, 15.2),  # Enters 2030 speaker body
    ]

    return {
        "battery": _catmull_rom_chain(bat_pts, 14),
        "speaker": _catmull_rom_chain(spk_pts, 14),
    }


def _tube_mesh(path: np.ndarray, radius: float, segs: int = 8) -> tuple[np.ndarray, np.ndarray]:
    """Build triangle vertices and normals for a 3D cylindrical tube along a polyline."""
    verts_list = []
    norms_list = []
    n_pts = len(path)
    rings = []
    ring_norms = []

    prev_n = None
    for i in range(n_pts):
        if i == 0:
            t = path[1] - path[0]
        elif i == n_pts - 1:
            t = path[-1] - path[-2]
        else:
            t = path[i + 1] - path[i - 1]
        t_len = np.linalg.norm(t)
        t = t / max(t_len, 1e-8)

        if prev_n is None:
            ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            n = np.cross(t, ref)
            n /= max(np.linalg.norm(n), 1e-8)
        else:
            n = prev_n - np.dot(prev_n, t) * t
            n_len = np.linalg.norm(n)
            if n_len < 1e-6:
                ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
                n = np.cross(t, ref)
                n /= max(np.linalg.norm(n), 1e-8)
            else:
                n /= n_len
        prev_n = n
        b = np.cross(t, n)

        ring = []
        rn = []
        for k in range(segs):
            ang = 2.0 * math.pi * k / segs
            d = math.cos(ang) * n + math.sin(ang) * b
            ring.append(path[i] + radius * d)
            rn.append(d)
        rings.append(ring)
        ring_norms.append(rn)

    for i in range(n_pts - 1):
        for k in range(segs):
            kn = (k + 1) % segs
            p00, p01 = rings[i][k], rings[i][kn]
            p10, p11 = rings[i + 1][k], rings[i + 1][kn]
            n00, n01 = ring_norms[i][k], ring_norms[i][kn]
            n10, n11 = ring_norms[i + 1][k], ring_norms[i + 1][kn]
            verts_list.extend([p00, p10, p11, p00, p11, p01])
            norms_list.extend([n00, n10, n11, n00, n11, n01])

    return np.array(verts_list, dtype=np.float32), np.array(norms_list, dtype=np.float32)


def _twisted_pair_paths(center_path: np.ndarray, twist_pitch_mm: float = 7.5, offset_r: float = 0.55):
    """Split a center curve into two intertwined helical red + black 28AWG strands."""
    red, blk = [], []
    dist = 0.0
    prev_n = None
    for i in range(len(center_path)):
        if i > 0:
            dist += float(np.linalg.norm(center_path[i] - center_path[i - 1]))
        if i == 0:
            t = center_path[1] - center_path[0]
        elif i == len(center_path) - 1:
            t = center_path[-1] - center_path[-2]
        else:
            t = center_path[i + 1] - center_path[i - 1]
        t /= max(np.linalg.norm(t), 1e-8)
        if prev_n is None:
            ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            n = np.cross(t, ref)
            n /= max(np.linalg.norm(n), 1e-8)
        else:
            n = prev_n - np.dot(prev_n, t) * t
            n /= max(np.linalg.norm(n), 1e-8)
        prev_n = n
        b = np.cross(t, n)
        ang = 2.0 * math.pi * (dist / twist_pitch_mm)
        d = math.cos(ang) * n + math.sin(ang) * b
        red.append(center_path[i] + offset_r * d)
        blk.append(center_path[i] - offset_r * d)
    return np.array(red), np.array(blk)


def _parallel_pair_paths(center_path: np.ndarray, offset_r: float = 0.45):
    """Side-by-side red + black battery pair."""
    red, blk = [], []
    for i in range(len(center_path)):
        if i == 0:
            t = center_path[1] - center_path[0]
        elif i == len(center_path) - 1:
            t = center_path[-1] - center_path[-2]
        else:
            t = center_path[i + 1] - center_path[i - 1]
        t /= max(np.linalg.norm(t), 1e-8)
        side = np.cross(t, np.array([0.0, 0.0, 1.0]))
        if np.linalg.norm(side) < 0.2:
            side = np.array([1.0, 0.0, 0.0])
        side /= np.linalg.norm(side)
        red.append(center_path[i] + offset_r * side)
        blk.append(center_path[i] - offset_r * side)
    return np.array(red), np.array(blk)


def _add_box_poly(ax, cx, cy, cz, sx, sy, sz, color, alpha=0.95, edge="#0b0e14", lw=0.4):
    x0, x1 = cx - sx / 2, cx + sx / 2
    y0, y1 = cy - sy / 2, cy + sy / 2
    z0, z1 = cz - sz / 2, cz + sz / 2
    faces = [
        [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0]],
        [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]],
        [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]],
        [[x0, y1, z0], [x1, y1, z0], [x1, y1, z1], [x0, y1, z1]],
        [[x0, y0, z0], [x0, y1, z0], [x0, y1, z1], [x0, y0, z1]],
        [[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]],
    ]
    poly = Poly3DCollection(faces, facecolors=color, edgecolors=edge, linewidths=lw, alpha=alpha)
    ax.add_collection3d(poly)


def _add_cyl_poly(ax, cx, cy, z0, z1, r, color, alpha=0.92, segs=36, edge="none"):
    angs = np.linspace(0, 2 * np.pi, segs, endpoint=False)
    xs, ys = cx + r * np.cos(angs), cy + r * np.sin(angs)
    faces = []
    for i in range(segs):
        j = (i + 1) % segs
        faces.append([[xs[i], ys[i], z0], [xs[j], ys[j], z0], [xs[j], ys[j], z1], [xs[i], ys[i], z1]])
    faces.append([[xs[i], ys[i], z0] for i in range(segs)])
    faces.append([[xs[i], ys[i], z1] for i in range(segs)])
    poly = Poly3DCollection(faces, facecolors=color, edgecolors=edge, linewidths=0.2, alpha=alpha)
    ax.add_collection3d(poly)


def _plot_stl_ghost(ax, mesh: trimesh.Trimesh, z_shift: float, color, alpha: float, max_faces: int = 3800):
    faces = mesh.faces
    if len(faces) > max_faces:
        idx = np.linspace(0, len(faces) - 1, max_faces, dtype=int)
        faces = faces[idx]
    tris = mesh.vertices[faces].copy()
    tris[:, :, 2] += z_shift
    poly = Poly3DCollection(tris, facecolors=color, edgecolors="none", alpha=alpha)
    ax.add_collection3d(poly)


def render_static_4panel_guide(m_front: trimesh.Trimesh, m_back: trimesh.Trimesh, wires: dict[str, np.ndarray]):
    """Render a crystal-clear 4-panel Engineering Cable-Routing & Assembly Guide PNG (zero 3D text overlap!)."""
    bat_red, bat_blk = _parallel_pair_paths(wires["battery"])
    spk_red, spk_blk = _twisted_pair_paths(wires["speaker"])

    fig = plt.figure(figsize=(17, 11.5), facecolor="#0b0f17")
    fig.suptitle(
        "Lyra Charm Constellation Capsule — Exact Cable Routing & Tool-Free Assembly Blueprint",
        color="#f8fafc",
        fontsize=16,
        fontweight="bold",
        y=0.97,
    )

    # ---- PANEL 1: Side Elevation Cutaway (X=0) Showing Exact Z-Layers + Plug Clearance + Chin Slack Coil! ----
    ax1 = fig.add_subplot(2, 2, 1, facecolor="#0f1520")
    for mesh, col, lbl in ((m_front, "#38bdf8", "Front Shell"), (m_back, "#c084fc", "Back Shell")):
        sec = mesh.section(plane_origin=[0.0, 0.0, 0.0], plane_normal=[1.0, 0.0, 0.0])
        if sec is not None:
            first = True
            for ent in sec.entities:
                pts = sec.vertices[ent.points]
                ax1.plot(pts[:, 2], pts[:, 1], color=col, linewidth=2.0, label=lbl if first else None)
                first = False

    # Hardware envelopes in exact Z-Y coordinates
    ax1.add_patch(plt.Rectangle((1.6, -25.5), 12.1, 51.0, fc="#1e293b", ec="#22d3ee", lw=1.6, alpha=0.85))
    ax1.add_patch(plt.Rectangle((1.2, -21.9), 0.5, 43.8, fc="#06b6d4", ec="none", alpha=0.95))  # AMOLED glass
    ax1.text(7.6, 0.0, "Waveshare Puck\n(Factory Case ON!)", color="#e0f2fe", fontsize=8.5, fontweight="bold", ha="center", va="center", rotation=90)

    # MX1.25 Plugs at top back (Y=+19.5, Z=13.7..16.2)
    ax1.add_patch(plt.Rectangle((13.7, 17.5), 2.8, 4.0, fc="#f8fafc", ec="#fb923c", lw=1.6))
    # EEMB Battery (Z=15.0..19.3, Y=-16.75..+8.75)
    ax1.add_patch(plt.Rectangle((15.0, -16.75), 4.3, 22.8, fc="#cbd5e1", ec="#f8fafc", lw=1.4, alpha=0.88))
    ax1.add_patch(plt.Rectangle((15.0, 6.05), 4.3, 2.7, fc="#f59e0b", ec="#fde68a", lw=1.2, alpha=0.95))
    ax1.text(17.15, -5.0, "LiPo", color="#0f172a", fontsize=8, fontweight="bold", ha="center", va="center", rotation=90)

    # Rear-facing 2030 Speaker (Z=12.1..19.1, Y=-49.2..-29.2)
    ax1.add_patch(plt.Rectangle((12.1, -49.2), 7.0, 20.0, fc="#e11d48", ec="#fda4af", lw=1.5, alpha=0.88))
    ax1.text(15.6, -39.2, "2030\nSpk", color="#ffffff", fontsize=8, fontweight="bold", ha="center", va="center")

    # Plot projected wire paths in Z-Y plane!
    ax1.plot(bat_red[:, 2], bat_red[:, 1], color="#ef4444", lw=2.8, label="BAT Wire (in 5.6 mm top bay)")
    ax1.plot(spk_red[:, 2], spk_red[:, 1], color="#fb923c", lw=2.5, label="SPK Twisted Wire (side corridor + chin coil)")

    # Crisp non-overlapping callouts
    ax1.annotate("MX1.25 SPK/BAT Plugs\n(5.6 mm open Z depth!)", xy=(16.5, 19.5), xytext=(24.5, 22.0),
                 color="#fde047", fontsize=8.5, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#fde047", lw=1.4))
    ax1.annotate("BAT loop stays ABOVE\nbattery (zero squeeze)", xy=(16.8, 13.5), xytext=(24.5, 8.5),
                 color="#f87171", fontsize=8.5, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#f87171", lw=1.4))
    ax1.annotate("SPK wire drops beside\nbattery (NOT over it!)", xy=(16.8, -5.0), xytext=(24.5, -8.5),
                 color="#fb923c", fontsize=8.5, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#fb923c", lw=1.4))
    ax1.annotate("10.1 mm OPEN CHIN\nCoil extra speaker\nwire loosely here!", xy=(7.5, -39.0), xytext=(-34.0, -42.0),
                 color="#38bdf8", fontsize=8.5, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#38bdf8", lw=1.4))
    ax1.annotate("Rear Grille\n(Speaker faces\nBACK →)", xy=(21.4, -39.2), xytext=(24.5, -45.0),
                 color="#fda4af", fontsize=8.5, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#fda4af", lw=1.4))

    ax1.set_aspect("equal")
    ax1.set_xlim(-37, 50)
    ax1.set_ylim(-61, 33)
    ax1.set_xlabel("Z Depth (mm): 0 = Front AMOLED  →  21.4 = Back QR / Speaker Grille", color="#94a3b8", fontsize=9)
    ax1.set_ylabel("Y Height (mm)", color="#94a3b8", fontsize=9)
    ax1.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax1.spines.values():
        sp.set_edgecolor("#263044")
    ax1.set_title("1. Side Cutaway View (Z-Depth Stack-Up & Slack-Wire Chamber)", color="#e2e8f0", fontsize=11.5, fontweight="bold", pad=8)

    # ---- PANEL 2: Top-Down Map Looking Straight Into the Open Back Shell! ----
    ax2 = fig.add_subplot(2, 2, 2, facecolor="#0f1520")
    w_px, h_px = 380, 520
    xs = np.linspace(-33.0, 33.0, w_px)
    ys = np.linspace(-60.0, 33.0, h_px)
    gx, gy = np.meshgrid(xs, ys)
    origins = np.column_stack([gx.ravel(), gy.ravel(), np.full(gx.size, -20.0)])
    dirs = np.tile(np.array([0.0, 0.0, 1.0]), (gx.size, 1))
    locs, idx_ray, idx_tri = m_back.ray.intersects_location(origins, dirs, multiple_hits=False)
    img = np.full((h_px, w_px, 3), np.array([0.06, 0.08, 0.12]), dtype=float)
    if len(idx_ray) > 0:
        zs = locs[:, 2]
        normals = m_back.face_normals[idx_tri]
        light = np.array([0.25, 0.35, -0.90])
        light /= np.linalg.norm(light)
        ndotl = np.clip(np.abs(normals @ light), 0.2, 1.0)
        zn = 1.0 - (zs - zs.min()) / max(zs.max() - zs.min(), 1e-6)
        val = 0.14 + 0.36 * ndotl * (0.4 + 0.6 * zn)
        rows, cols = idx_ray // w_px, idx_ray % w_px
        img[rows, cols, 0] = np.clip(val * 0.9, 0, 1)
        img[rows, cols, 1] = np.clip(val * 0.95, 0, 1)
        img[rows, cols, 2] = np.clip(val * 1.08, 0, 1)

    ax2.imshow(img, origin="lower", extent=[-33, 33, -60, 33], aspect="equal")

    # Battery + Amber Kapton + Speaker
    ax2.add_patch(plt.Rectangle((-18.5, -16.75), 37.0, 22.8, fc="#94a3b8", ec="#f8fafc", alpha=0.48, lw=1.5))
    ax2.add_patch(plt.Rectangle((-18.5, 6.05), 37.0, 2.7, fc="#f59e0b", ec="#fde68a", alpha=0.88, lw=1.2))
    ax2.text(0, -5.0, "EEMB LP402535\nBattery (Flat)\nKapton Edge UP", color="#ffffff", fontsize=8.5, fontweight="bold", ha="center", va="center")

    ax2.add_patch(plt.Rectangle((-15.0, -49.2), 30.0, 20.0, fc="#e11d48", ec="#fda4af", alpha=0.45, lw=1.5))
    ax2.text(0, -39.2, "2030 Speaker\n(Mesh Facing\nBACK Grille!)", color="#ffffff", fontsize=8.5, fontweight="bold", ha="center", va="center")

    # SPK & BAT plugs
    ax2.add_patch(plt.Rectangle((3.9, 17.4), 5.2, 4.2, fc="#f8fafc", ec="#fb923c", lw=1.6))
    ax2.add_patch(plt.Rectangle((-9.1, 17.4), 5.2, 4.2, fc="#f8fafc", ec="#ef4444", lw=1.6))
    ax2.annotate("BAT Plug\n(USB-C side)", xy=(-6.5, 21.6), xytext=(-31.0, 25.5), color="#f87171", fontsize=8.5, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#f87171", lw=1.3))
    ax2.annotate("SPK Plug\n(PWR side)", xy=(6.5, 21.6), xytext=(18.5, 25.5), color="#fb923c", fontsize=8.5, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color="#fb923c", lw=1.3))

    ax2.plot(bat_red[:, 0], bat_red[:, 1], color="#ef4444", lw=2.8)
    ax2.plot(bat_blk[:, 0], bat_blk[:, 1], color="#38bdf8", lw=2.0, ls="--")
    ax2.plot(spk_red[:, 0], spk_red[:, 1], color="#fb923c", lw=2.6)
    ax2.plot(spk_blk[:, 0], spk_blk[:, 1], color="#e2e8f0", lw=1.6, ls=":")

    ax2.annotate("4.5–5.1 mm Side\nCorridor (NEVER\nover battery!)", xy=(22.4, -2.0), xytext=(28.5, 4.0),
                 color="#fde047", fontsize=8.2, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#fde047", lw=1.4))
    ax2.annotate("Coil extra wire\nin open front chin\n(above speaker)", xy=(-15.0, -38.0), xytext=(-47.5, -28.0),
                 color="#38bdf8", fontsize=8.2, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#38bdf8", lw=1.4))
    ax2.annotate("Keep wires INSIDE\nof snap tabs!", xy=(24.8, -30.5), xytext=(28.5, -45.0),
                 color="#c084fc", fontsize=8.2, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#c084fc", lw=1.4))

    ax2.set_xlim(-49, 49)
    ax2.set_ylim(-60, 33)
    ax2.set_xticks([])
    ax2.set_yticks([])
    for sp in ax2.spines.values():
        sp.set_edgecolor("#263044")
    ax2.set_title("2. Open Back Shell Map (Front-Facing View: USB-C Left, PWR/BOOT Right)", color="#e2e8f0", fontsize=11.5, fontweight="bold", pad=8)

    # ---- PANEL 3: Horizontal Cross-Section Cut Through Battery & Side Corridors (Y = -4.0 mm)! ----
    ax3 = fig.add_subplot(2, 2, 3, facecolor="#0f1520")
    for mesh, col in ((m_front, "#38bdf8"), (m_back, "#c084fc")):
        sec = mesh.section(plane_origin=[0.0, -4.0, 0.0], plane_normal=[0.0, 1.0, 0.0])
        if sec is not None:
            for ent in sec.entities:
                pts = sec.vertices[ent.points]
                ax3.plot(pts[:, 0], pts[:, 2], color=col, linewidth=2.0)

    # Hardware slices at Y = -4.0 mm
    puck_half_x = math.sqrt(25.5**2 - 4.0**2)
    ax3.add_patch(plt.Rectangle((-puck_half_x, 1.6), 2 * puck_half_x, 12.1, fc="#1e293b", ec="#22d3ee", lw=1.6, alpha=0.85))
    ax3.text(0, 7.6, "Waveshare Puck (Ø51 mm Factory Case)", color="#e0f2fe", fontsize=8.5, fontweight="bold", ha="center", va="center")

    ax3.add_patch(plt.Rectangle((-18.5, 15.0), 37.0, 4.3, fc="#cbd5e1", ec="#f8fafc", lw=1.5, alpha=0.90))
    ax3.text(0, 17.15, "EEMB LP402535 Battery (37 × 4.3 mm)", color="#0f172a", fontsize=8.2, fontweight="bold", ha="center", va="center")

    # Show the twisted speaker pair sitting cleanly in the RIGHT side corridor (X=+22.5, Z=16.8)!
    ax3.add_patch(plt.Circle((22.0, 16.8), 0.7, fc="#fb923c", ec="#fff", lw=0.8))
    ax3.add_patch(plt.Circle((23.1, 16.8), 0.7, fc="#334155", ec="#e2e8f0", lw=0.8))

    # Highlight left & right corridors
    ax3.add_patch(plt.Rectangle((20.8, 14.8), 4.8, 4.3, fc="none", ec="#fde047", ls="--", lw=1.5))
    ax3.add_patch(plt.Rectangle((-25.6, 14.8), 4.8, 4.3, fc="none", ec="#94a3b8", ls=":", lw=1.2))

    ax3.annotate("SPK Twisted Pair\n5.1 × 5.6 mm Corridor\n(Zero battery contact!)", xy=(22.5, 16.8), xytext=(11.0, 23.2),
                 color="#fde047", fontsize=8.5, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#fde047", lw=1.4))
    ax3.annotate("USB-C Side\n(Backup corridor)", xy=(-23.2, 16.8), xytext=(-31.0, 23.2),
                 color="#94a3b8", fontsize=8.2, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#94a3b8", lw=1.2))
    ax3.annotate("1.3 mm Air Gap\n(Puck never crushes LiPo)", xy=(0.0, 14.35), xytext=(-14.0, -3.8),
                 color="#4ade80", fontsize=8.2, fontweight="bold", arrowprops=dict(arrowstyle="->", color="#4ade80", lw=1.3))

    ax3.set_aspect("equal")
    ax3.set_xlim(-33, 33)
    ax3.set_ylim(-6, 28)
    ax3.set_xlabel("X Width (mm): -29 = Left (USB-C)  ↔  +29 = Right (PWR/BOOT)", color="#94a3b8", fontsize=9)
    ax3.set_ylabel("Z Depth (mm)", color="#94a3b8", fontsize=9)
    ax3.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax3.spines.values():
        sp.set_edgecolor("#263044")
    ax3.set_title("3. Horizontal Cut Across Battery (Y = -4 mm) — Dedicated Side Wire Channel", color="#e2e8f0", fontsize=11.5, fontweight="bold", pad=8)

    # ---- PANEL 4: Clean Step-by-Step Assembly & Glue Safety Card ----
    ax4 = fig.add_subplot(2, 2, 4, facecolor="#111827")
    ax4.set_xticks([])
    ax4.set_yticks([])
    for sp in ax4.spines.values():
        sp.set_edgecolor("#334155")
        sp.set_linewidth(1.5)

    steps_text = [
        ("STEP-BY-STEP ASSEMBLY (60 SECONDS)", "#38bdf8", 12, "bold", 0.92),
        ("1. Plug BAT & SPK into the back of your Waveshare case FIRST.", "#f8fafc", 10, "normal", 0.83),
        ("2. Drop the Waveshare puck (still in its factory black shell) face-down", "#f8fafc", 10, "normal", 0.75),
        ("    into the Front Shell: USB-C left, PWR/BOOT right, plugs at top.", "#cbd5e1", 9.5, "normal", 0.70),
        ("3. Lay the EEMB battery flat in the Back Shell cradle (gold Kapton UP),", "#f8fafc", 10, "normal", 0.62),
        ("    tucking its short loop flat in the 5.6 mm deep top header bay.", "#cbd5e1", 9.5, "normal", 0.57),
        ("4. Seat the 2030 speaker in the bottom cradle (mesh facing BACK grille).", "#f8fafc", 10, "normal", 0.49),
        ("5. Guide the twisted speaker wire down the side corridor (BESIDE the", "#f8fafc", 10, "normal", 0.41),
        ("    battery — never across it!), coiling excess wire in the open front chin.", "#cbd5e1", 9.5, "normal", 0.36),
        ("6. Hook the TOP 12 o'clock hinge tongue first, then press the lower", "#f8fafc", 10, "normal", 0.28),
        ("    sides & bottom until all 5 snap-fit hooks click flush!", "#cbd5e1", 9.5, "normal", 0.23),
        ("HOLD OFF ON SUPER GLUE (IMPORTANT!)", "#fb7185", 11.5, "bold", 0.14),
        ("• Do NOT super-glue the shell or LiPo battery — CA fumes fog AMOLED", "#fecdd3", 9.3, "normal", 0.08),
        ("  glass & white-frost black nylon. Use tiny double-sided tape if needed!", "#fecdd3", 9.3, "normal", 0.03),
    ]
    for txt, col, fs, wt, y in steps_text:
        ax4.text(0.04, y, txt, color=col, fontsize=fs, fontweight=wt, transform=ax4.transAxes, va="center")
    ax4.set_title("4. Quick Assembly Order & Adhesive Safety", color="#e2e8f0", fontsize=11.5, fontweight="bold", pad=8)

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out_png = OUT_DIR / "cable_routing_3d_guide.png"
    fig.savefig(out_png, dpi=185, facecolor="#0b0f17")
    plt.close(fig)
    print(f"Saved 4-panel 3D cable routing guide: {out_png}")


def _pack_mesh_b64(mesh: trimesh.Trimesh) -> str:
    verts = mesh.vertices[mesh.faces].astype(np.float32)
    norms = np.repeat(mesh.face_normals.astype(np.float32)[:, None, :], 3, axis=1)
    return base64.b64encode(np.concatenate([verts, norms], axis=2).ravel().tobytes()).decode("ascii")


def _pack_tube_b64(verts: np.ndarray, norms: np.ndarray) -> str:
    return base64.b64encode(np.concatenate([verts, norms], axis=1).astype(np.float32).ravel().tobytes()).decode("ascii")


def build_interactive_cable_viewer(wires: dict[str, np.ndarray]):
    """Build an offline 3D WebGL Exploded + X-Ray Cable Routing Viewer HTML."""
    from build_capsule import build_back_shell, build_front_shell
    from build123d import export_stl

    tmp_f = OUT_DIR / "_rt_front.stl"
    tmp_b = OUT_DIR / "_rt_back.stl"
    export_stl(build_front_shell(SPECS), str(tmp_f), tolerance=0.14, angular_tolerance=0.28)
    export_stl(build_back_shell(SPECS), str(tmp_b), tolerance=0.14, angular_tolerance=0.28)
    pf = trimesh.load_mesh(str(tmp_f), force="mesh")
    pb = trimesh.load_mesh(str(tmp_b), force="mesh")
    tmp_f.unlink(missing_ok=True)
    tmp_b.unlink(missing_ok=True)

    bat_r, bat_b = _parallel_pair_paths(wires["battery"])
    spk_r, spk_b = _twisted_pair_paths(wires["speaker"])

    front_b64 = _pack_mesh_b64(pf)
    back_b64 = _pack_mesh_b64(pb)
    bat_r_b64 = _pack_tube_b64(*_tube_mesh(bat_r, 0.55, 8))
    bat_b_b64 = _pack_tube_b64(*_tube_mesh(bat_b, 0.55, 8))
    spk_r_b64 = _pack_tube_b64(*_tube_mesh(spk_r, 0.62, 8))
    spk_b_b64 = _pack_tube_b64(*_tube_mesh(spk_b, 0.62, 8))
    qr_matrix = generate_qr_matrix(SPECS.qr_url)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Lyra Charm — Interactive 3D Cable Routing & Assembly Guide</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #0b0e14; color: #e6edf3;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    overflow: hidden; display: flex; height: 100vh;
  }}
  #viewport {{ flex: 1; position: relative; background: radial-gradient(circle at 50% 44%, #1a2335 0%, #090d14 74%); }}
  canvas {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  canvas:active {{ cursor: grabbing; }}
  .hud {{
    position: absolute; top: 16px; left: 16px;
    background: rgba(13, 18, 28, 0.88); border: 1px solid rgba(148, 163, 184, 0.24);
    border-radius: 12px; padding: 12px 16px; max-width: 390px; backdrop-filter: blur(8px);
  }}
  .hud h1 {{ font-size: 15px; font-weight: 700; color: #f8fafc; }}
  .hud p {{ font-size: 12px; color: #94a3b8; margin-top: 4px; line-height: 1.45; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 8px; font-size: 11px; }}
  .dot {{ display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 4px; vertical-align: middle; }}
  .sidebar {{
    width: 315px; background: #10151f; border-left: 1px solid #222b3c;
    padding: 18px; display: flex; flex-direction: column; gap: 15px; overflow-y: auto;
  }}
  .title {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: #64748b; font-weight: 700; margin-bottom: 8px; }}
  .btn-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }}
  button {{
    background: #1a2234; color: #e2e8f0; border: 1px solid #2b3852;
    border-radius: 8px; padding: 8px 10px; font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  button:hover {{ background: #243049; border-color: #38bdf8; color: #fff; }}
  .row {{ display: flex; flex-direction: column; gap: 6px; }}
  .row label, .toggle {{ display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: #cbd5e1; }}
  .toggle {{ padding: 4px 0; }}
  input[type=range] {{ width: 100%; accent-color: #38bdf8; }}
  .tip {{
    background: rgba(251, 113, 133, 0.12); border: 1px solid rgba(251, 113, 133, 0.35);
    border-radius: 10px; padding: 10px 12px; font-size: 11.5px; color: #fecdd3; line-height: 1.45;
  }}
  .tip strong {{ color: #fb7185; }}
</style>
</head>
<body>
  <div id="viewport">
    <canvas id="gl"></canvas>
    <div class="hud">
      <h1>Lyra Charm — 3D Cable Routing & Assembly</h1>
      <p>Orbit 360° with X-Ray shells enabled to inspect the exact side-corridor speaker route, front-chin slack coil, and top BAT wire loop.</p>
      <div class="legend">
        <span><i class="dot" style="background:#ef4444"></i>BAT Wire Loop</span>
        <span><i class="dot" style="background:#f97316"></i>SPK Twisted Pair</span>
        <span><i class="dot" style="background:#fbbf24"></i>EEMB Battery</span>
        <span><i class="dot" style="background:#e11d48"></i>2030 Speaker</span>
      </div>
    </div>
  </div>
  <div class="sidebar">
    <div>
      <div class="title">Camera Presets</div>
      <div class="btn-grid">
        <button onclick="setView(2.55, 0.32)">Back Inside 3/4</button>
        <button onclick="setView(Math.PI, 0.0)">Straight Back</button>
        <button onclick="setView(0.55, 0.25)">Front 3/4</button>
        <button onclick="setView(1.57, 0.05)">Side Corridor</button>
        <button onclick="setView(-1.57, 0.05)">USB-C / BAT Side</button>
        <button onclick="setView(2.1, -0.45)">Chin Slack Coil</button>
      </div>
    </div>
    <div>
      <div class="title">Assembly Controls</div>
      <div class="row">
        <label><span>Explode Separation</span><span id="expTxt">18 mm</span></label>
        <input id="explode" type="range" min="0" max="50" step="0.5" value="18" />
      </div>
      <div style="margin-top:8px;">
        <div class="toggle"><label for="xray">X-Ray Transparent Shells</label><input id="xray" type="checkbox" checked /></div>
        <div class="toggle"><label for="showFront">Show Front Shell</label><input id="showFront" type="checkbox" checked /></div>
        <div class="toggle"><label for="showBack">Show Back Shell</label><input id="showBack" type="checkbox" checked /></div>
        <div class="toggle"><label for="showPuck">Show Waveshare Puck</label><input id="showPuck" type="checkbox" checked /></div>
        <div class="toggle"><label for="showCables">Show 3D Cables</label><input id="showCables" type="checkbox" checked /></div>
      </div>
    </div>
    <div class="tip">
      <strong>Skip Super Glue!</strong><br/>
      The shell locks with 6 snap-fit tabs (hook top 12 o'clock tongue first, then press lower 5 tabs shut). Super glue outgasses white fog onto the AMOLED glass and matte black nylon, and should never touch a LiPo pouch. Use tiny squares of <strong>double-sided foam/VHB tape</strong> if you want extra hold on the battery or speaker.
    </div>
  </div>
<script>
const FRONT_B64 = "{front_b64}";
const BACK_B64 = "{back_b64}";
const BAT_R_B64 = "{bat_r_b64}";
const BAT_B_B64 = "{bat_b_b64}";
const SPK_R_B64 = "{spk_r_b64}";
const SPK_B_B64 = "{spk_b_b64}";
const QR_MATRIX = {json.dumps(qr_matrix)};

function decodeF32(b64) {{
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Float32Array(bytes.buffer);
}}

function buildBox(cx, cy, cz, sx, sy, sz) {{
  const x0=cx-sx/2, x1=cx+sx/2, y0=cy-sy/2, y1=cy+sy/2, z0=cz-sz/2, z1=cz+sz/2;
  const faces = [
    [[x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1],[0,0,1]],
    [[x1,y0,z0],[x0,y0,z0],[x0,y1,z0],[x1,y1,z0],[0,0,-1]],
    [[x0,y1,z0],[x0,y1,z1],[x1,y1,z1],[x1,y1,z0],[0,1,0]],
    [[x0,y0,z1],[x0,y0,z0],[x1,y0,z0],[x1,y0,z1],[0,-1,0]],
    [[x1,y0,z1],[x1,y0,z0],[x1,y1,z0],[x1,y1,z1],[1,0,0]],
    [[x0,y0,z0],[x0,y0,z1],[x0,y1,z1],[x0,y1,z0],[-1,0,0]],
  ];
  const out = [];
  for (const [a,b,c,d,n] of faces) for (const v of [a,b,c,a,c,d]) out.push(...v,...n);
  return new Float32Array(out);
}}

function buildCylinder(cx, cy, z0, z1, r, segs=48) {{
  const out = [];
  for (let i=0;i<segs;i++) {{
    const a0=(i/segs)*Math.PI*2, a1=((i+1)/segs)*Math.PI*2;
    const c0=Math.cos(a0), s0=Math.sin(a0), c1=Math.cos(a1), s1=Math.sin(a1);
    const p00=[cx+r*c0,cy+r*s0,z0], p10=[cx+r*c1,cy+r*s1,z0], p01=[cx+r*c0,cy+r*s0,z1], p11=[cx+r*c1,cy+r*s1,z1];
    const nm=[Math.cos((a0+a1)/2), Math.sin((a0+a1)/2), 0];
    for (const v of [p00,p10,p11,p00,p11,p01]) out.push(...v,...nm);
    for (const v of [[cx,cy,z0],p10,p00]) out.push(...v,0,0,-1);
    for (const v of [[cx,cy,z1],p01,p11]) out.push(...v,0,0,1);
  }}
  return new Float32Array(out);
}}

const canvas = document.getElementById("gl");
const gl = canvas.getContext("webgl", {{ antialias: true, alpha: false }});
const vs = `attribute vec3 aPos; attribute vec3 aNorm; uniform mat4 uProj, uView; uniform vec3 uOff; varying vec3 vN;
void main() {{ vN = aNorm; gl_Position = uProj * uView * vec4(aPos + uOff, 1.0); }}`;
const fs = `precision mediump float; varying vec3 vN; uniform vec4 uCol; uniform float uEm;
void main() {{
  vec3 n = normalize(vN);
  float l = 0.30 + 0.55*max(dot(n, normalize(vec3(0.45,0.65,-0.75))),0.0) + 0.45*max(dot(n, normalize(vec3(-0.6,-0.3,0.85))),0.0);
  gl_FragColor = vec4(uCol.rgb * l + uCol.rgb * uEm, uCol.a);
}}`;
function sh(t, s) {{ const o=gl.createShader(t); gl.shaderSource(o,s); gl.compileShader(o); return o; }}
const prog = gl.createProgram();
gl.attachShader(prog, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, fs));
gl.linkProgram(prog); gl.useProgram(prog);

function mk(arr) {{ const b=gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW); return {{b, n: arr.length/6}}; }}
const M = {{
  front: mk(decodeF32(FRONT_B64)),
  back: mk(decodeF32(BACK_B64)),
  batR: mk(decodeF32(BAT_R_B64)),
  batB: mk(decodeF32(BAT_B_B64)),
  spkR: mk(decodeF32(SPK_R_B64)),
  spkB: mk(decodeF32(SPK_B_B64)),
  puck: mk(buildCylinder(0, 0, 1.6, 13.7, 25.5, 56)),
  screen: mk(buildCylinder(0, 0, 1.35, 1.65, 21.88, 56)),
  spkPlug: mk(buildBox(6.5, 19.5, 14.3, 5.2, 4.2, 2.2)),
  batPlug: mk(buildBox(-6.5, 19.5, 14.3, 5.2, 4.2, 2.2)),
  batBody: mk(buildBox(0, -4.8, 17.15, 37.0, 22.8, 4.3)),
  batKapton: mk(buildBox(0, 7.6, 17.15, 37.0, 2.8, 4.35)),
  speaker: mk(buildBox(0, -39.2, 15.6, 30.0, 20.0, 7.0)),
}};

const aPos=gl.getAttribLocation(prog,"aPos"), aNorm=gl.getAttribLocation(prog,"aNorm");
const uProj=gl.getUniformLocation(prog,"uProj"), uView=gl.getUniformLocation(prog,"uView");
const uOff=gl.getUniformLocation(prog,"uOff"), uCol=gl.getUniformLocation(prog,"uCol"), uEm=gl.getUniformLocation(prog,"uEm");

let yaw=2.55, pitch=0.32, dist=175, tYaw=yaw, tPitch=pitch, drag=false, lx=0, ly=0;
function setView(y,p) {{ tYaw=y; tPitch=p; }}
canvas.addEventListener("mousedown", e => {{ drag=true; lx=e.clientX; ly=e.clientY; }});
window.addEventListener("mouseup", () => drag=false);
window.addEventListener("mousemove", e => {{
  if(!drag) return;
  tYaw += (e.clientX-lx)*0.008; tPitch = Math.max(-1.45, Math.min(1.45, tPitch+(e.clientY-ly)*0.008));
  lx=e.clientX; ly=e.clientY;
}});
canvas.addEventListener("wheel", e => {{ e.preventDefault(); dist=Math.max(85, Math.min(340, dist+e.deltaY*0.12)); }}, {{passive:false}});

const expEl = document.getElementById("explode"), expTxt = document.getElementById("expTxt");
expEl.addEventListener("input", () => expTxt.textContent = expEl.value + " mm");

const sub=(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]], dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
const norm=a=>{{const l=Math.hypot(...a)||1; return [a[0]/l,a[1]/l,a[2]/l];}};
function persp(fov,asp,n,f) {{ const t=1/Math.tan(fov/2), nf=1/(n-f); return new Float32Array([t/asp,0,0,0,0,t,0,0,0,0,(f+n)*nf,-1,0,0,2*f*n*nf,0]); }}
function look(e,c,u) {{ const z=norm(sub(e,c)), x=norm(cross(u,z)), y=cross(z,x); return new Float32Array([x[0],y[0],z[0],0,x[1],y[1],z[1],0,x[2],y[2],z[2],0,-dot(x,e),-dot(y,e),-dot(z,e),1]); }}

function draw(m, off, col, em=0.0) {{
  gl.bindBuffer(gl.ARRAY_BUFFER, m.b);
  gl.enableVertexAttribArray(aPos); gl.vertexAttribPointer(aPos,3,gl.FLOAT,false,24,0);
  gl.enableVertexAttribArray(aNorm); gl.vertexAttribPointer(aNorm,3,gl.FLOAT,false,24,12);
  gl.uniform3fv(uOff, off); gl.uniform4fv(uCol, col); gl.uniform1f(uEm, em);
  gl.drawArrays(gl.TRIANGLES, 0, m.n);
}}

function frame() {{
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth*dpr, h = canvas.clientHeight*dpr;
  if (canvas.width!==w || canvas.height!==h) {{ canvas.width=w; canvas.height=h; }}
  gl.viewport(0,0,w,h); gl.enable(gl.DEPTH_TEST); gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.clearColor(0.045, 0.060, 0.095, 1.0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

  yaw += (tYaw-yaw)*0.14; pitch += (tPitch-pitch)*0.14;
  const cx=0, cy=-14, cz=10.7;
  const ex = cx + dist*Math.sin(yaw)*Math.cos(pitch), ey = cy + dist*Math.sin(pitch), ez = cz - dist*Math.cos(yaw)*Math.cos(pitch);
  gl.uniformMatrix4fv(uProj, false, persp(0.60, w/Math.max(1,h), 1, 900));
  gl.uniformMatrix4fv(uView, false, look([ex,ey,ez], [cx,cy,cz], [0,1,0]));

  const exp = parseFloat(expEl.value);
  const xray = document.getElementById("xray").checked;
  const showFront = document.getElementById("showFront").checked;
  const showBack = document.getElementById("showBack").checked;
  const showPuck = document.getElementById("showPuck").checked;
  const showCables = document.getElementById("showCables").checked;

  // Opaque internals first
  gl.depthMask(true);
  if (showPuck) {{
    draw(M.puck, [0,0,-exp*0.45], [0.16,0.19,0.25,1.0], 0.02);
    draw(M.screen, [0,0,-exp*0.45], [0.12,0.75,0.94,1.0], 0.25);
    draw(M.spkPlug, [0,0,-exp*0.45], [0.96,0.96,0.98,1.0], 0.15);
    draw(M.batPlug, [0,0,-exp*0.45], [0.96,0.96,0.98,1.0], 0.15);
  }}
  draw(M.batBody, [0,0,exp*0.25], [0.76,0.80,0.86,1.0], 0.05);
  draw(M.batKapton, [0,0,exp*0.25], [0.95,0.62,0.08,1.0], 0.12);
  draw(M.speaker, [0,0,exp*0.30], [0.82,0.14,0.32,1.0], 0.08);
  if (showCables) {{
    draw(M.batR, [0,0,exp*0.12], [0.95,0.22,0.22,1.0], 0.20);
    draw(M.batB, [0,0,exp*0.12], [0.22,0.74,0.96,1.0], 0.16);
    draw(M.spkR, [0,0,exp*0.12], [0.98,0.48,0.12,1.0], 0.22);
    draw(M.spkB, [0,0,exp*0.12], [0.24,0.28,0.34,1.0], 0.06);
  }}

  // Shells (solid or X-Ray translucent)
  const alpha = xray ? 0.24 : 1.0;
  if (xray) gl.depthMask(false);
  if (showFront) draw(M.front, [0,0,-exp], [0.26,0.34,0.46,alpha], 0.02);
  if (showBack) draw(M.back, [0,0,exp], [0.34,0.28,0.46,alpha], 0.02);
  gl.depthMask(true);

  requestAnimationFrame(frame);
}}
requestAnimationFrame(frame);
</script>
</body>
</html>"""
    out_html = OUT_DIR / "lyra_cable_routing_3d.html"
    out_html.write_text(html, encoding="utf-8")
    print(f"Wrote interactive 3D cable-routing viewer ({out_html.stat().st_size // 1024} KB): {out_html}")


def main() -> None:
    m_front = trimesh.load_mesh(str(OUT_DIR / "lyra_capsule_front.stl"), force="mesh")
    m_back = trimesh.load_mesh(str(OUT_DIR / "lyra_capsule_back.stl"), force="mesh")
    wires = _wire_paths()
    render_static_4panel_guide(m_front, m_back, wires)
    build_interactive_cable_viewer(wires)


if __name__ == "__main__":
    main()
