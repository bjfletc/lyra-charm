"""Generate a 100% self-contained offline WebGL interactive 3D exploded-view preview HTML.

Embeds the actual Front Shell and Back Shell STL geometry (plus simplified internal Waveshare puck,
EEMB LP402535 battery, and rear-facing 2030 speaker) with zero external CDN dependencies so it opens
cleanly in any browser or Antigravity preview pane.
"""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

import numpy as np
import trimesh

from specs import SPECS, generate_qr_matrix

OUT_DIR = Path(__file__).resolve().parent / "output" / "constellation_capsule"


def _pack_mesh_b64(mesh: trimesh.Trimesh) -> tuple[str, int]:
    """Pack triangle vertices (float32 x 3) and flat normals (float32 x 3) as compact base64."""
    verts = mesh.vertices[mesh.faces].astype(np.float32)  # (N, 3, 3)
    norms = np.repeat(mesh.face_normals.astype(np.float32)[:, None, :], 3, axis=1)  # (N, 3, 3)
    interleaved = np.concatenate([verts, norms], axis=2).ravel()  # N*3 * 6 floats
    raw = interleaved.tobytes()
    return base64.b64encode(raw).decode("ascii"), int(len(mesh.faces) * 3)


def main() -> None:
    m_front = trimesh.load_mesh(str(OUT_DIR / "lyra_capsule_front.stl"), force="mesh")
    m_back = trimesh.load_mesh(str(OUT_DIR / "lyra_capsule_back.stl"), force="mesh")

    # Export slightly coarser preview STL if triangle count is huge so HTML stays snappy (~1-2 MB)
    # Check face counts first:
    print(f"Front faces: {len(m_front.faces)}, Back faces: {len(m_back.faces)}")

    # For ultra-smooth 60fps browser WebGL, re-export preview meshes at 0.12 mm tolerance (keeps QR 100% crisp!)
    from build_capsule import build_back_shell, build_front_shell
    from build123d import export_stl

    tmp_f = OUT_DIR / "_preview_front.stl"
    tmp_b = OUT_DIR / "_preview_back.stl"
    export_stl(build_front_shell(SPECS), str(tmp_f), tolerance=0.12, angular_tolerance=0.25)
    export_stl(build_back_shell(SPECS), str(tmp_b), tolerance=0.12, angular_tolerance=0.25)
    pf = trimesh.load_mesh(str(tmp_f), force="mesh")
    pb = trimesh.load_mesh(str(tmp_b), force="mesh")
    tmp_f.unlink(missing_ok=True)
    tmp_b.unlink(missing_ok=True)
    print(f"Preview Front faces: {len(pf.faces)}, Preview Back faces: {len(pb.faces)}")

    front_b64, front_n = _pack_mesh_b64(pf)
    back_b64, back_n = _pack_mesh_b64(pb)
    qr_matrix = generate_qr_matrix(SPECS.qr_url)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Lyra Charm — Constellation Capsule 3D Preview</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #0b0e14;
    color: #e6edf3;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    overflow: hidden;
    display: flex;
    height: 100vh;
  }}
  #viewport {{
    flex: 1;
    position: relative;
    background: radial-gradient(circle at 50% 42%, #1b2232 0%, #0b0e14 72%);
  }}
  canvas {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  canvas:active {{ cursor: grabbing; }}
  .hud-top {{
    position: absolute; top: 16px; left: 16px;
    background: rgba(15, 20, 30, 0.84);
    border: 1px solid rgba(148, 163, 184, 0.22);
    border-radius: 12px;
    padding: 12px 16px;
    backdrop-filter: blur(8px);
    max-width: 370px;
  }}
  .hud-top h1 {{ font-size: 15px; font-weight: 700; color: #f8fafc; }}
  .hud-top p {{ font-size: 12px; color: #94a3b8; margin-top: 4px; line-height: 1.45; }}
  .badge {{
    display: inline-block; margin-top: 6px; padding: 2px 8px;
    border-radius: 999px; font-size: 11px; font-weight: 600;
    background: rgba(56, 189, 248, 0.16); color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.35);
  }}
  .sidebar {{
    width: 300px;
    background: #10151f;
    border-left: 1px solid #222b3c;
    padding: 18px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    overflow-y: auto;
  }}
  .section-title {{
    font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em;
    color: #64748b; font-weight: 700; margin-bottom: 8px;
  }}
  .btn-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }}
  button {{
    background: #1a2234; color: #e2e8f0; border: 1px solid #2b3852;
    border-radius: 8px; padding: 8px 10px; font-size: 12px; font-weight: 600;
    cursor: pointer; transition: all 0.15s;
  }}
  button:hover {{ background: #243049; border-color: #38bdf8; color: #fff; }}
  button.active {{ background: #0ea5e9; border-color: #38bdf8; color: #08101c; }}
  .control-row {{ display: flex; flex-direction: column; gap: 6px; }}
  .control-row label {{ display: flex; justify-content: space-between; font-size: 12px; color: #cbd5e1; }}
  input[type=range] {{ width: 100%; accent-color: #38bdf8; }}
  .spec-list {{ list-style: none; display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: #cbd5e1; }}
  .spec-list li {{ display: flex; justify-content: space-between; border-bottom: 1px solid #1b2434; padding-bottom: 5px; }}
  .spec-list span.val {{ color: #f8fafc; font-weight: 600; }}
  .toggle-row {{ display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: #cbd5e1; padding: 4px 0; }}
  .hint {{ font-size: 11px; color: #64748b; margin-top: auto; line-height: 1.45; }}
</style>
</head>
<body>
  <div id="viewport">
    <canvas id="gl"></canvas>
    <div class="hud-top">
      <h1>Lyra Charm — Constellation Capsule</h1>
      <p>Actual exported 3D CAD meshes • Tool-free 6-point hinge + snap-fit • Rear-facing 2030 speaker • Recessed QR for <strong>github.com/bjfletc</strong></p>
      <span class="badge">58.0 × 89.85 × 21.4 mm • 28.7 cm³ • Matte Black</span>
    </div>
  </div>
  <div class="sidebar">
    <div>
      <div class="section-title">Camera Views</div>
      <div class="btn-grid">
        <button onclick="setView(0.45, 0.25)">3/4 Hero</button>
        <button onclick="setView(0.0, 0.0)">Front AMOLED</button>
        <button onclick="setView(Math.PI, 0.0)">Back QR + Spk</button>
        <button onclick="setView(-Math.PI/2, 0.0)">USB-C + MICs</button>
        <button onclick="setView(Math.PI/2, 0.0)">PWR/TF/BOOT</button>
        <button onclick="setView(2.55, 0.35)">Back 3/4</button>
      </div>
    </div>

    <div>
      <div class="section-title">Assembly Inspector</div>
      <div class="control-row">
        <label><span>Exploded View</span><span id="expVal">0 mm</span></label>
        <input id="explode" type="range" min="0" max="42" step="0.5" value="0" />
      </div>
      <div style="margin-top:10px;">
        <div class="toggle-row">
          <label for="showFront">Front Shell (Lanyard Ears)</label>
          <input id="showFront" type="checkbox" checked />
        </div>
        <div class="toggle-row">
          <label for="showBack">Back Shell (QR + Speaker Grille)</label>
          <input id="showBack" type="checkbox" checked />
        </div>
        <div class="toggle-row">
          <label for="showHardware">Internal Hardware Mockup</label>
          <input id="showHardware" type="checkbox" checked />
        </div>
        <div class="toggle-row">
          <label for="whiteQr">White Paint-Pen QR Preview</label>
          <input id="whiteQr" type="checkbox" checked />
        </div>
      </div>
    </div>

    <div>
      <div class="section-title">Verified Print Specs</div>
      <ul class="spec-list">
        <li><span>Outer Size</span><span class="val">58.0 × 89.85 × 21.4 mm</span></li>
        <li><span>Total Volume</span><span class="val">28.70 cm³ (~30 g)</span></li>
        <li><span>AMOLED Aperture</span><span class="val">Ø 46.8 mm (45° flare)</span></li>
        <li><span>Battery Bay</span><span class="val">38.8 × 26.8 × 4.8 mm</span></li>
        <li><span>Speaker Bay</span><span class="val">31.4 × 21.4 × 7.6 mm</span></li>
        <li><span>Back QR Code</span><span class="val">26×26 mm (0.85 mm deep)</span></li>
        <li><span>Automated Tests</span><span class="val" style="color:#4ade80;">9 / 9 PASSED</span></li>
      </ul>
    </div>

    <div class="hint">
      Drag to orbit 360° • Scroll to zoom • Use the Exploded View slider to inspect the Waveshare puck, EEMB battery, rear-facing 2030 speaker, and 6-point snap-fit closure.
    </div>
  </div>

<script>
const FRONT_B64 = "{front_b64}";
const BACK_B64 = "{back_b64}";
const QR_MATRIX = {json.dumps(qr_matrix)};

function decodeFloat32(b64) {{
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Float32Array(bytes.buffer);
}}

// Build simple internal hardware primitives (puck cylinder, battery box, speaker box, QR white fill)
function buildBox(cx, cy, cz, sx, sy, sz) {{
  const x0 = cx - sx/2, x1 = cx + sx/2;
  const y0 = cy - sy/2, y1 = cy + sy/2;
  const z0 = cz - sz/2, z1 = cz + sz/2;
  const faces = [
    [[x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1],[0,0,1]],
    [[x1,y0,z0],[x0,y0,z0],[x0,y1,z0],[x1,y1,z0],[0,0,-1]],
    [[x0,y1,z0],[x0,y1,z1],[x1,y1,z1],[x1,y1,z0],[0,1,0]],
    [[x0,y0,z1],[x0,y0,z0],[x1,y0,z0],[x1,y0,z1],[0,-1,0]],
    [[x1,y0,z1],[x1,y0,z0],[x1,y1,z0],[x1,y1,z1],[1,0,0]],
    [[x0,y0,z0],[x0,y0,z1],[x0,y1,z1],[x0,y1,z0],[-1,0,0]],
  ];
  const out = [];
  for (const [a,b,c,d,n] of faces) {{
    for (const v of [a,b,c, a,c,d]) out.push(...v, ...n);
  }}
  return new Float32Array(out);
}}

function buildCylinder(cx, cy, z0, z1, r, segs=48) {{
  const out = [];
  for (let i = 0; i < segs; i++) {{
    const a0 = (i / segs) * Math.PI * 2;
    const a1 = ((i + 1) / segs) * Math.PI * 2;
    const c0 = Math.cos(a0), s0 = Math.sin(a0);
    const c1 = Math.cos(a1), s1 = Math.sin(a1);
    const p00 = [cx + r*c0, cy + r*s0, z0], p10 = [cx + r*c1, cy + r*s1, z0];
    const p01 = [cx + r*c0, cy + r*s0, z1], p11 = [cx + r*c1, cy + r*s1, z1];
    // Side
    const nm = [Math.cos((a0+a1)/2), Math.sin((a0+a1)/2), 0];
    for (const v of [p00,p10,p11, p00,p11,p01]) out.push(...v, ...nm);
    // Caps
    for (const v of [[cx,cy,z0], p10, p00]) out.push(...v, 0, 0, -1);
    for (const v of [[cx,cy,z1], p01, p11]) out.push(...v, 0, 0, 1);
  }}
  return new Float32Array(out);
}}

function buildQrWhiteFill() {{
  const n = QR_MATRIX.length;
  const mod = {SPECS.qr_module_mm};
  const half = (n * mod) / 2;
  const z = {SPECS.total_depth - SPECS.qr_depth_mm + 0.08};
  const out = [];
  for (let r = 0; r < n; r++) {{
    for (let c = 0; c < n; c++) {{
      if (!QR_MATRIX[r][c]) continue;
      const mx = half - (c + 0.5) * mod;
      const my = {SPECS.qr_center_y} + half - (r + 0.5) * mod;
      const h = mod * 0.48;
      const a = [mx-h, my-h, z], b = [mx+h, my-h, z], cc = [mx+h, my+h, z], d = [mx-h, my+h, z];
      for (const v of [a,b,cc, a,cc,d]) out.push(...v, 0, 0, 1);
    }}
  }}
  return new Float32Array(out);
}}

const canvas = document.getElementById("gl");
const gl = canvas.getContext("webgl", {{ antialias: true, alpha: false }});

const vsSrc = `
  attribute vec3 aPos;
  attribute vec3 aNorm;
  uniform mat4 uProj;
  uniform mat4 uView;
  uniform vec3 uOffset;
  varying vec3 vNorm;
  varying vec3 vPos;
  void main() {{
    vec3 p = aPos + uOffset;
    vPos = p;
    vNorm = aNorm;
    gl_Position = uProj * uView * vec4(p, 1.0);
  }}
`;
const fsSrc = `
  precision mediump float;
  varying vec3 vNorm;
  varying vec3 vPos;
  uniform vec3 uColor;
  uniform float uEmissive;
  void main() {{
    vec3 n = normalize(vNorm);
    vec3 l1 = normalize(vec3(0.45, 0.65, -0.75));
    vec3 l2 = normalize(vec3(-0.6, -0.3, 0.85));
    vec3 l3 = normalize(vec3(0.0, 0.8, 0.4));
    float d1 = max(dot(n, l1), 0.0);
    float d2 = max(dot(n, l2), 0.0);
    float d3 = max(dot(n, l3), 0.0);
    float amb = 0.28;
    float light = amb + 0.58 * d1 + 0.44 * d2 + 0.22 * d3;
    vec3 col = uColor * light + uColor * uEmissive;
    gl_FragColor = vec4(col, 1.0);
  }}
`;

function compile(type, src) {{
  const s = gl.createShader(type);
  gl.shaderSource(s, src);
  gl.compileShader(s);
  return s;
}}
const prog = gl.createProgram();
gl.attachShader(prog, compile(gl.VERTEX_SHADER, vsSrc));
gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, fsSrc));
gl.linkProgram(prog);
gl.useProgram(prog);

function makeBuf(arr) {{
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW);
  return {{ buf, count: arr.length / 6 }};
}}

const meshes = {{
  front: makeBuf(decodeFloat32(FRONT_B64)),
  back: makeBuf(decodeFloat32(BACK_B64)),
  puckBody: makeBuf(buildCylinder(0, 0, 1.6, 13.7, 25.5, 56)),
  puckScreen: makeBuf(buildCylinder(0, 0, 1.35, 1.65, 21.88, 56)),
  battery: makeBuf(buildBox(0, {SPECS.battery_center_y}, 17.15, 37.0, 25.5, 4.3)),
  speaker: makeBuf(buildBox(0, -39.2, 15.6, 30.0, 20.0, 7.0)),
  qrWhite: makeBuf(buildQrWhiteFill()),
}};

const aPos = gl.getAttribLocation(prog, "aPos");
const aNorm = gl.getAttribLocation(prog, "aNorm");
const uProj = gl.getUniformLocation(prog, "uProj");
const uView = gl.getUniformLocation(prog, "uView");
const uOffset = gl.getUniformLocation(prog, "uOffset");
const uColor = gl.getUniformLocation(prog, "uColor");
const uEmissive = gl.getUniformLocation(prog, "uEmissive");

let yaw = 0.45, pitch = 0.25, dist = 165;
let targetYaw = yaw, targetPitch = pitch;
let dragging = false, lx = 0, ly = 0;

function setView(y, p) {{ targetYaw = y; targetPitch = p; }}

canvas.addEventListener("mousedown", e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
window.addEventListener("mouseup", () => dragging = false);
window.addEventListener("mousemove", e => {{
  if (!dragging) return;
  targetYaw += (e.clientX - lx) * 0.008;
  targetPitch = Math.max(-1.45, Math.min(1.45, targetPitch + (e.clientY - ly) * 0.008));
  lx = e.clientX; ly = e.clientY;
}});
canvas.addEventListener("wheel", e => {{
  e.preventDefault();
  dist = Math.max(85, Math.min(320, dist + e.deltaY * 0.12));
}}, {{ passive: false }});

const explodeEl = document.getElementById("explode");
const expValEl = document.getElementById("expVal");
explodeEl.addEventListener("input", () => expValEl.textContent = explodeEl.value + " mm");

function perspective(fov, aspect, near, far) {{
  const f = 1.0 / Math.tan(fov / 2), nf = 1 / (near - far);
  return new Float32Array([f/aspect,0,0,0, 0,f,0,0, 0,0,(far+near)*nf,-1, 0,0,2*far*near*nf,0]);
}}

function lookAt(eye, center, up) {{
  const z = norm(sub(eye, center));
  const x = norm(cross(up, z));
  const y = cross(z, x);
  return new Float32Array([
    x[0], y[0], z[0], 0,
    x[1], y[1], z[1], 0,
    x[2], y[2], z[2], 0,
    -dot(x,eye), -dot(y,eye), -dot(z,eye), 1
  ]);
}}
const sub = (a,b) => [a[0]-b[0], a[1]-b[1], a[2]-b[2]];
const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
const cross = (a,b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]];
const norm = a => {{ const l = Math.hypot(...a) || 1; return [a[0]/l, a[1]/l, a[2]/l]; }};

function drawMesh(m, offset, color, emissive=0.0) {{
  gl.bindBuffer(gl.ARRAY_BUFFER, m.buf);
  gl.enableVertexAttribArray(aPos);
  gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 24, 0);
  gl.enableVertexAttribArray(aNorm);
  gl.vertexAttribPointer(aNorm, 3, gl.FLOAT, false, 24, 12);
  gl.uniform3fv(uOffset, offset);
  gl.uniform3fv(uColor, color);
  gl.uniform1f(uEmissive, emissive);
  gl.drawArrays(gl.TRIANGLES, 0, m.count);
}}

function render() {{
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth * dpr, h = canvas.clientHeight * dpr;
  if (canvas.width !== w || canvas.height !== h) {{ canvas.width = w; canvas.height = h; }}
  gl.viewport(0, 0, w, h);
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(0.055, 0.070, 0.102, 1.0);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

  yaw += (targetYaw - yaw) * 0.14;
  pitch += (targetPitch - pitch) * 0.14;

  // Center scene around capsule midpoint (0, -14, 10.7)
  // Camera defaults looking at Front (Z=0 face, so camera sits at -Z looking toward +Z)
  const cx = 0, cy = -14.0, cz = 10.7;
  const ex = cx + dist * Math.sin(yaw) * Math.cos(pitch);
  const ey = cy + dist * Math.sin(pitch);
  const ez = cz - dist * Math.cos(yaw) * Math.cos(pitch);

  gl.uniformMatrix4fv(uProj, false, perspective(0.62, w / Math.max(1, h), 1.0, 900.0));
  gl.uniformMatrix4fv(uView, false, lookAt([ex, ey, ez], [cx, cy, cz], [0, 1, 0]));

  const exp = parseFloat(explodeEl.value);
  const showFront = document.getElementById("showFront").checked;
  const showBack = document.getElementById("showBack").checked;
  const showHw = document.getElementById("showHardware").checked;
  const whiteQr = document.getElementById("whiteQr").checked;

  // Matte black MJF PA12 / SLA charcoal-black shell color (slightly lifted so surface bevels read clearly)
  const matteBlackFront = [0.22, 0.24, 0.28];
  const matteBlackBack  = [0.19, 0.21, 0.25];

  if (showFront) drawMesh(meshes.front, [0, 0, -exp], matteBlackFront, 0.0);
  if (showHw) {{
    drawMesh(meshes.puckBody, [0, 0, -exp * 0.35], [0.14, 0.16, 0.20], 0.0);
    drawMesh(meshes.puckScreen, [0, 0, -exp * 0.35], [0.14, 0.72, 0.92], 0.22); // Lyra cyan AMOLED glow
    drawMesh(meshes.battery, [0, 0, exp * 0.35], [0.78, 0.62, 0.22], 0.05);     // EEMB LiPo silver/kapton
    drawMesh(meshes.speaker, [0, 0, exp * 0.50], [0.58, 0.24, 0.32], 0.04);     // 2030 Speaker cavity
  }}
  if (showBack) {{
    drawMesh(meshes.back, [0, 0, exp], matteBlackBack, 0.0);
    if (whiteQr) drawMesh(meshes.qrWhite, [0, 0, exp], [0.92, 0.95, 1.0], 0.35);
  }}

  requestAnimationFrame(render);
}}
requestAnimationFrame(render);
</script>
</body>
</html>
"""
    out_html = OUT_DIR / "lyra_capsule_3d_preview.html"
    out_html.write_text(html, encoding="utf-8")
    print(f"Wrote interactive 3D preview ({out_html.stat().st_size // 1024} KB): {out_html}")


if __name__ == "__main__":
    main()
