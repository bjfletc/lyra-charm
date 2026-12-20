"""Render crisp multi-angle shaded & cross-section inspection views of the Constellation Capsule."""

from __future__ import annotations

from pathlib import Path
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import trimesh

from specs import SPECS

OUT_DIR = Path(__file__).resolve().parent / "output" / "constellation_capsule"


def _render_mesh_view(
    ax,
    mesh: trimesh.Trimesh,
    elev: float,
    azim: float,
    title: str,
    base_color=(0.18, 0.19, 0.22),
    decimate_to: int = 8500,
):
    # Subsample faces only if massive so matplotlib renders crisp & fast
    faces = mesh.faces
    verts = mesh.vertices
    if len(faces) > decimate_to:
        # Keep faces cleanly shaded using normals
        idx = np.linspace(0, len(faces) - 1, decimate_to, dtype=int)
        faces = faces[idx]

    tris = verts[faces]
    v0 = tris[:, 1] - tris[:, 0]
    v1 = tris[:, 2] - tris[:, 0]
    normals = np.cross(v0, v1)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(norms, 1e-9)

    # Directional key + fill light
    az = np.radians(azim)
    el = np.radians(elev)
    view_dir = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    light1 = view_dir + np.array([0.35, -0.25, 0.55])
    light1 /= np.linalg.norm(light1)
    light2 = np.array([-0.4, 0.5, -0.3])
    light2 /= np.linalg.norm(light2)

    shade = (
        0.34
        + 0.56 * np.clip(np.abs(normals @ light1), 0.0, 1.0)
        + 0.16 * np.clip(normals @ light2, 0.0, 1.0)
    )
    colors = np.clip(np.outer(shade, np.array(base_color)) + 0.04, 0.0, 1.0)
    rgba = np.column_stack([colors, np.ones(len(colors))])

    poly = Poly3DCollection(tris, facecolors=rgba, edgecolors="none", linewidths=0.0, antialiased=False)
    ax.add_collection3d(poly)

    bounds = mesh.bounds
    center = (bounds[0] + bounds[1]) / 2.0
    span = max(bounds[1] - bounds[0]) * 0.54
    ax.set_xlim(center[0] - span, center[0] + span)
    ax.set_ylim(center[1] - span, center[1] + span)
    ax.set_zlim(center[2] - span, center[2] + span)
    ax.view_init(elev=elev, azim=azim)
    ax.set_box_aspect((1, 1, 1))
    ax.set_axis_off()
    ax.set_facecolor("#0f1117")
    ax.set_title(title, color="#e6edf3", fontsize=11, fontweight="bold", pad=6)


def _render_depth_map(ax, mesh: trimesh.Trimesh, z_start: float, z_dir: float, title: str, flip_x: bool = False):
    """High-resolution orthographic raycast depth shading (super crisp for QR & internal details!)."""
    w_px, h_px = 360, 520
    xs = np.linspace(-33.0, 33.0, w_px)
    ys = np.linspace(-60.0, 36.0, h_px)
    if flip_x:
        xs = xs[::-1]
    gx, gy = np.meshgrid(xs, ys)
    origins = np.column_stack([gx.ravel(), gy.ravel(), np.full(gx.size, z_start)])
    dirs = np.tile(np.array([0.0, 0.0, z_dir]), (gx.size, 1))

    locs, idx_ray, idx_tri = mesh.ray.intersects_location(origins, dirs, multiple_hits=False)
    img = np.full((h_px, w_px, 3), np.array([0.06, 0.07, 0.10]), dtype=float)

    if len(idx_ray) > 0:
        zs = locs[:, 2]
        normals = mesh.face_normals[idx_tri]
        # Compute crisp matte-black shading + depth contrast
        light = np.array([0.28, 0.35, -0.89 * z_dir])
        light /= np.linalg.norm(light)
        ndotl = np.clip(np.abs(normals @ light), 0.15, 1.0)
        z_norm = (zs - zs.min()) / max(zs.max() - zs.min(), 1e-6)
        if z_dir < 0:
            # Viewing from +Z toward -Z: higher Z is closer to camera
            depth_tint = 0.35 + 0.65 * z_norm
        else:
            # Viewing from -Z toward +Z: lower Z is closer to camera
            depth_tint = 0.35 + 0.65 * (1.0 - z_norm)

        val = 0.14 + 0.42 * ndotl * depth_tint
        rows = idx_ray // w_px
        cols = idx_ray % w_px
        img[rows, cols, 0] = np.clip(val * 0.92, 0, 1)
        img[rows, cols, 1] = np.clip(val * 0.95, 0, 1)
        img[rows, cols, 2] = np.clip(val * 1.04, 0, 1)

        # Highlight deep recessed QR modules with subtle cool silver/white contrast on Back exterior view!
        if "Back Exterior" in title:
            qr_mask = (zs < SPECS.total_depth - 0.65) & (zs > SPECS.total_depth - 1.2) & (locs[:, 1] > -12.0)
            qr_rows = rows[qr_mask]
            qr_cols = cols[qr_mask]
            img[qr_rows, qr_cols] = np.array([0.88, 0.91, 0.96])

    ax.imshow(img, origin="lower", extent=[-33, 33, -60, 36], aspect="equal")
    ax.set_facecolor("#0f1117")
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_edgecolor("#262b36")
    ax.set_title(title, color="#e6edf3", fontsize=11, fontweight="bold", pad=8)


def _render_side_map(ax, mesh: trimesh.Trimesh, x_start: float, x_dir: float, title: str):
    """High-resolution orthographic side raycast (shows USB-C + MIC1/MIC2 or PWR/TF/BOOT)."""
    w_px, h_px = 260, 520
    zs = np.linspace(-3.0, 25.0, w_px)
    ys = np.linspace(-60.0, 36.0, h_px)
    if x_dir < 0:
        zs = zs[::-1]
    gz, gy = np.meshgrid(zs, ys)
    origins = np.column_stack([np.full(gz.size, x_start), gy.ravel(), gz.ravel()])
    dirs = np.tile(np.array([x_dir, 0.0, 0.0]), (gz.size, 1))

    locs, idx_ray, idx_tri = mesh.ray.intersects_location(origins, dirs, multiple_hits=False)
    img = np.full((h_px, w_px, 3), np.array([0.06, 0.07, 0.10]), dtype=float)
    if len(idx_ray) > 0:
        xs = locs[:, 0]
        normals = mesh.face_normals[idx_tri]
        light = np.array([-0.88 * x_dir, 0.30, 0.36])
        light /= np.linalg.norm(light)
        ndotl = np.clip(np.abs(normals @ light), 0.15, 1.0)
        x_norm = (xs - xs.min()) / max(xs.max() - xs.min(), 1e-6)
        depth_tint = (0.35 + 0.65 * x_norm) if x_dir < 0 else (0.35 + 0.65 * (1.0 - x_norm))
        val = 0.14 + 0.44 * ndotl * depth_tint
        rows = idx_ray // w_px
        cols = idx_ray % w_px
        img[rows, cols, 0] = np.clip(val * 0.92, 0, 1)
        img[rows, cols, 1] = np.clip(val * 0.95, 0, 1)
        img[rows, cols, 2] = np.clip(val * 1.04, 0, 1)

    ax.imshow(img, origin="lower", aspect="equal")
    ax.set_facecolor("#0f1117")
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_edgecolor("#262b36")
    ax.set_title(title, color="#e6edf3", fontsize=11, fontweight="bold", pad=8)


def main():
    m_front = trimesh.load_mesh(str(OUT_DIR / "lyra_capsule_front.stl"), force="mesh")
    m_back = trimesh.load_mesh(str(OUT_DIR / "lyra_capsule_back.stl"), force="mesh")
    m_asm = trimesh.util.concatenate([m_front, m_back])

    fig = plt.figure(figsize=(16, 11), facecolor="#0f1117")
    fig.suptitle(
        "Lyra Charm — Constellation Capsule (Option 2) • 58.0 × 89.85 × 21.4 mm • Matte Black Tool-Free Snap-Fit",
        color="#f0f6fc",
        fontsize=14,
        fontweight="bold",
        y=0.97,
    )

    # Row 1: Front Exterior | Back Exterior (QR + Speaker Grille) | Left Edge (USB-C + MIC1/MIC2) | Right Edge (PWR/TF/BOOT)
    ax1 = fig.add_subplot(2, 4, 1)
    _render_depth_map(ax1, m_asm, z_start=-20.0, z_dir=1.0, title="1. Front Exterior\n(Ø46.8 AMOLED + Lanyard Ears)", flip_x=False)

    ax2 = fig.add_subplot(2, 4, 2)
    _render_depth_map(ax2, m_asm, z_start=45.0, z_dir=-1.0, title="2. Back Exterior\n(QR github.com/bjfletc + Speaker)", flip_x=True)

    ax3 = fig.add_subplot(2, 4, 3)
    _render_side_map(ax3, m_asm, x_start=-50.0, x_dir=1.0, title="3. Left Edge (-X)\n(USB-C + MIC1/MIC2 Cones)")

    ax4 = fig.add_subplot(2, 4, 4)
    _render_side_map(ax4, m_asm, x_start=50.0, x_dir=-1.0, title="4. Right Edge (+X)\n(PWR + TF + BOOT Bay)")

    # Row 2: Inside Front Shell | Inside Back Shell (Battery + Speaker + 6 Locks) | Vertical Section (X=0) | Horizontal Section (Y=0)
    ax5 = fig.add_subplot(2, 4, 5)
    _render_depth_map(ax5, m_front, z_start=40.0, z_dir=-1.0, title="5. Inside Front Shell\n(Ø51.6 Puck Cradle + Wire Slot)", flip_x=True)

    ax6 = fig.add_subplot(2, 4, 6)
    _render_depth_map(ax6, m_back, z_start=-20.0, z_dir=1.0, title="6. Inside Back Shell\n(Battery + Speaker + 6 Locks)", flip_x=False)

    # Cross-section slices using trimesh.section()
    ax7 = fig.add_subplot(2, 4, 7)
    ax7.set_facecolor("#0f1117")
    for mesh, col, lbl in ((m_front, "#38bdf8", "Front Shell"), (m_back, "#c084fc", "Back Shell")):
        sec = mesh.section(plane_origin=[0.0, 0.0, 0.0], plane_normal=[1.0, 0.0, 0.0])
        if sec is not None:
            for ent in sec.entities:
                pts = sec.vertices[ent.points]
                ax7.plot(pts[:, 2], pts[:, 1], color=col, linewidth=1.6)
    # Overlay hardware keep-out envelopes!
    ax7.add_patch(plt.Rectangle((1.6, -25.5), 12.1, 51.0, fill=False, ec="#22c55e", ls="--", lw=1.4, label="Waveshare Puck"))
    ax7.add_patch(plt.Rectangle((15.0, SPECS.battery_center_y - SPECS.battery_max_h / 2.0), 4.3, 25.5, fill=False, ec="#f59e0b", ls="--", lw=1.4, label="EEMB Battery"))
    ax7.add_patch(plt.Rectangle((12.1, -49.2), 7.0, 20.0, fill=False, ec="#fb7185", ls="--", lw=1.4, label="2030 Speaker"))
    ax7.set_aspect("equal")
    ax7.set_xlim(-2, 24)
    ax7.set_ylim(-60, 34)
    ax7.set_xlabel("Z depth (mm)", color="#94a3b8", fontsize=9)
    ax7.set_ylabel("Y height (mm)", color="#94a3b8", fontsize=9)
    ax7.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax7.spines.values():
        sp.set_edgecolor("#262b36")
    ax7.legend(loc="lower right", fontsize=7.5, facecolor="#161b22", edgecolor="#30363d", labelcolor="#e6edf3")
    ax7.set_title("7. Center Vertical Cut (X=0)\n(Hardware Stack-Up)", color="#e6edf3", fontsize=11, fontweight="bold", pad=8)

    ax8 = fig.add_subplot(2, 4, 8)
    ax8.set_facecolor("#0f1117")
    for mesh, col in ((m_front, "#38bdf8"), (m_back, "#c084fc")):
        sec = mesh.section(plane_origin=[0.0, -41.0, 0.0], plane_normal=[0.0, 1.0, 0.0])
        if sec is not None:
            for ent in sec.entities:
                pts = sec.vertices[ent.points]
                ax8.plot(pts[:, 0], pts[:, 2], color=col, linewidth=1.6)
    ax8.add_patch(plt.Rectangle((-15.0, 12.1), 30.0, 7.0, fill=False, ec="#fb7185", ls="--", lw=1.4, label="2030 Speaker"))
    ax8.set_aspect("equal")
    ax8.set_xlim(-32, 32)
    ax8.set_ylim(-2, 24)
    ax8.set_xlabel("X width (mm)", color="#94a3b8", fontsize=9)
    ax8.set_ylabel("Z depth (mm)", color="#94a3b8", fontsize=9)
    ax8.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax8.spines.values():
        sp.set_edgecolor("#262b36")
    ax8.legend(loc="lower center", fontsize=7.5, facecolor="#161b22", edgecolor="#30363d", labelcolor="#e6edf3")
    ax8.set_title("8. Snap-Fit Cut (Y=-41.0)\n(Side Hooks + Speaker Bay)", color="#e6edf3", fontsize=11, fontweight="bold", pad=8)

    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out_png = OUT_DIR / "capsule_views.png"
    fig.savefig(out_png, dpi=180, facecolor="#0f1117")
    plt.close(fig)
    print(f"Saved inspection sheet: {out_png}")


if __name__ == "__main__":
    main()
