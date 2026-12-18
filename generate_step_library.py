"""Generate structured 3D STEP (AP214) models & 2D SVG blueprints for all FOOTPRINTS using auto_2d3d.

Run with FreeCAD's bundled Python:
    /Applications/FreeCAD.app/Contents/Resources/bin/python tools/build_footprint_cad_auto2d3d.py
"""
from __future__ import annotations

from html import escape
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Tuple

ICSOCKET_ROOT = Path(__file__).resolve().parents[1]
AUTO2D3D_ROOT = ICSOCKET_ROOT.parent / "auto_2d3d"
FREECAD_LIB = Path(sys.executable).resolve().parent.parent / "lib"

for entry in (str(ICSOCKET_ROOT), str(AUTO2D3D_ROOT), str(FREECAD_LIB)):
    if Path(entry).exists() and entry not in sys.path:
        sys.path.insert(0, entry)

import FreeCAD as App  # type: ignore
import Import  # type: ignore
import Part  # type: ignore

from app.content.footprints import FOOTPRINTS
from socketgen import build as sg_build  # type: ignore
from socketgen import render as sg_render  # type: ignore
from socketgen.spec import Chip, Pogo, qfn as sg_qfn  # type: ignore
import matplotlib.pyplot as plt  # type: ignore

CAD_DIR = ICSOCKET_ROOT / "app" / "static" / "downloads" / "cad"


def _derive_auto2d3d_chip_and_pogo(fp: Dict[str, Any]) -> Tuple[Chip, Pogo, str]:
    """Build a validated auto_2d3d socketgen Chip + Pogo specification for a footprint."""
    slug = fp["slug"]
    bx = float(fp["body_x"])
    by = float(fp["body_y"])
    pins = int(fp["pins"])
    pitch = float(fp["pitch"])
    fam = fp["family"]
    fslug = fp["family_slug"]
    name = slug.upper().replace("-", "_")[:32]

    # auto_2d3d Pogo catalogue covers fine & standard pitches up to 1.27 mm; clamp coarse power pitches to 1.27 mm
    pogo = Pogo.for_pitch(min(max(pitch, 0.35), 1.27))

    if fam == "TO_POWER":
        # Power device terminals: row of leads at -Y edge + drain/collector thermal tab pad at +Y
        lead_count = max(2, pins)
        span = (lead_count - 1) * pitch
        if span > bx - 1.2:
            eff_pitch = (bx - 1.4) / max(1, lead_count - 1)
        else:
            eff_pitch = pitch
        pts = [
            (round((i - (lead_count - 1) / 2.0) * eff_pitch, 4), round(-by / 2.0 + min(1.6, by * 0.22), 4))
            for i in range(lead_count)
        ]
        # Add Kelvin drain/tab contact center
        pts.append((0.0, round(by / 2.0 - min(2.4, by * 0.28), 4)))
        chip = Chip(name, "TO", bx, by, 4.5, min(eff_pitch, pitch), pts)
        return chip, pogo, "power_tabs"

    if fslug in ("soic-sop-tssop-test-sockets", "dfn-son-wson-test-sockets"):
        # Dual-row contacts along West (-X) and East (+X) edges
        per_side = max(2, pins // 2)
        eff_pitch = pitch
        if (per_side - 1) * eff_pitch > by - 0.6:
            eff_pitch = (by - 0.7) / max(1, per_side - 1)
        x_pos = max(0.4, bx / 2.0 - (0.45 if fslug.startswith("dfn") else 0.55))
        pts = []
        for i in range(per_side):
            yy = round((i - (per_side - 1) / 2.0) * eff_pitch, 4)
            pts.append((round(-x_pos, 4), yy))
            pts.append((round(x_pos, 4), yy))
        chip = Chip(name, "DFN" if fslug.startswith("dfn") else "SOIC", bx, by, 1.4, eff_pitch, pts)
        return chip, pogo, "dual_row"

    if fam in ("QFN", "QFP"):
        # 4-sided perimeter contacts (QFN, LFCSP, CLCC, LQFP, TQFP)
        nx = max(2, pins // 4)
        ny = max(2, (pins - 2 * nx) // 2)
        eff_pitch = pitch
        max_side = max(nx, ny)
        min_dim = min(bx, by)
        if (max_side - 1) * eff_pitch > min_dim - 0.8:
            eff_pitch = (min_dim - 0.9) / max(1, max_side - 1)
        inset = 0.38 if fam == "QFN" else 0.55
        chip = sg_qfn(name, bx, by, 0.9 if fam == "QFN" else 1.5, eff_pitch, nx, ny, edge_inset=inset, family=fam)
        return chip, pogo, "perimeter"

    # Ball / land grid array (BGA, FBGA, FCBGA, LGA, WLCSP, SiP)
    side = max(2, int(math.ceil(math.sqrt(pins))))
    cols = side
    rows = max(2, int(math.ceil(pins / cols)))
    eff_px = pitch if (cols - 1) * pitch <= bx - 0.5 else (bx - 0.6) / max(1, cols - 1)
    eff_py = pitch if (rows - 1) * pitch <= by - 0.5 else (by - 0.6) / max(1, rows - 1)
    pts = []
    for r in range(rows):
        for c in range(cols):
            if len(pts) >= pins:
                break
            xx = round((c - (cols - 1) / 2.0) * eff_px, 4)
            yy = round((r - (rows - 1) / 2.0) * eff_py, 4)
            pts.append((xx, yy))
    chip = Chip(name, "WLCSP" if fam == "WLCSP" else ("LGA" if fam == "LGA" else "BGA"), bx, by, 1.2, min(eff_px, eff_py), pts)
    return chip, pogo, "grid"


def build_structured_step_solid(fp: Dict[str, Any]) -> Part.Shape:
    """Build a manifold 3D socket solid via auto_2d3d socketgen.build + FreeCAD Open CASCADE."""
    kx = float(fp["keepout_x"])
    ky = float(fp["keepout_y"])
    bx = float(fp["body_x"])
    by = float(fp["body_y"])
    base_h = float(fp["base_h"])
    lid_h = float(fp["lid_h"])
    act_h = float(fp.get("actuator_h", 0.0) or 0.0)
    top_lid_z = base_h + lid_h
    mx = float(fp["mount_pitch_x"])
    my = float(fp["mount_pitch_y"])
    hole_d = float(fp["mount_hole_d"])

    # 1. Base housing block (0 .. base_h) with NW Pin-1 orientation chamfer
    base = sg_build.box(-kx / 2.0, kx / 2.0, -ky / 2.0, ky / 2.0, 0.0, base_h)
    chamfer_c = min(2.4, max(1.4, min(kx, ky) * 0.08))
    # Cut NW corner (-X, +Y) triangle prism for Pin-1 visual orientation
    nw_pts = [
        App.Vector(-kx / 2.0 - 0.1, ky / 2.0 + 0.1, -0.5),
        App.Vector(-kx / 2.0 + chamfer_c, ky / 2.0 + 0.1, -0.5),
        App.Vector(-kx / 2.0 - 0.1, ky / 2.0 - chamfer_c, -0.5),
        App.Vector(-kx / 2.0 - 0.1, ky / 2.0 + 0.1, -0.5),
    ]
    nw_wire = Part.makePolygon(nw_pts)
    nw_prism = Part.Face(nw_wire).extrude(App.Vector(0, 0, top_lid_z + act_h + 2.0))
    base = sg_build.cut(base, [nw_prism])

    # 2. Stepped upper lid / actuation frame (base_h .. base_h + lid_h), inset so mounting bosses remain accessible
    lid_inset = 0.0
    # Keep outer envelope exact at keepout_x * keepout_y, with a stepped top collar recess so CAD shows base/lid split
    lid_outer_x = max(bx + 5.0, kx - 2.2)
    lid_outer_y = max(by + 5.0, ky - 2.2)
    # Note: to preserve exact Z=top_lid_z and outer X/Y keep-out with visible base-to-lid split, cut a 0.9mm step groove at Z=base_h
    lid = sg_build.box(-lid_outer_x / 2.0, lid_outer_x / 2.0, -lid_outer_y / 2.0, lid_outer_y / 2.0, base_h, top_lid_z)
    lid = sg_build.cut(lid, [nw_prism])

    # Latch boss on South (-Y) face so lid actuation direction is immediately clear in 3D ECAD/MCAD
    latch_w = min(max(5.0, bx * 0.45), kx * 0.36)
    latch = sg_build.box(-latch_w / 2.0, latch_w / 2.0, -ky / 2.0, -lid_outer_y / 2.0 + 0.4, base_h + 0.6, top_lid_z - 0.8)
    hinge = sg_build.box(-latch_w / 2.0, latch_w / 2.0, lid_outer_y / 2.0 - 0.4, ky / 2.0, base_h + 0.4, top_lid_z - 1.2)

    solid = sg_build.fuse(base, [lid, latch, hinge])

    # 3. Optional rotary torque knob (for high-pin FCBGA / LGA sockets with actuator_h > 0)
    if act_h > 0:
        knob_d = min(max(12.0, min(bx, by) * 0.48), min(lid_outer_x, lid_outer_y) * 0.55)
        knob = sg_build.cylz(knob_d, 0.0, 0.0, top_lid_z - 0.2, top_lid_z + act_h)
        solid = sg_build.fuse(solid, [knob])
    else:
        # Top lid thermal / optical relief recess
        win_x = max(2.2, min(bx * 0.72, lid_outer_x - 7.0))
        win_y = max(2.2, min(by * 0.72, lid_outer_y - 7.0))
        top_recess = sg_build.box(-win_x / 2.0, win_x / 2.0, -win_y / 2.0, win_y / 2.0, top_lid_z - 1.4, top_lid_z + 0.5)
        solid = sg_build.cut(solid, [top_recess])

    # 4. Internal CNC IC nest pocket + 4 corner dog-bone relief ears + underside probe-field relief
    pocket_z0 = max(2.2, base_h - 1.6)
    pocket_z1 = base_h + 0.4
    ic_pocket = sg_build.box(-bx / 2.0, bx / 2.0, -by / 2.0, by / 2.0, pocket_z0, pocket_z1)
    ear_d = min(1.6, max(0.75, min(bx, by) * 0.14))
    ears = [
        sg_build.cylz(ear_d, sx * (bx / 2.0 + 0.08), sy * (by / 2.0 + 0.08), pocket_z0, pocket_z1)
        for sx in (-1.0, 1.0)
        for sy in (-1.0, 1.0)
    ]
    btm_win_x = max(1.6, bx - 0.8)
    btm_win_y = max(1.6, by - 0.8)
    btm_relief = sg_build.box(-btm_win_x / 2.0, btm_win_x / 2.0, -btm_win_y / 2.0, btm_win_y / 2.0, -0.2, 0.8)

    cuts = [ic_pocket, btm_relief, *ears]

    # Power socket inter-lead anti-creepage slots on South bottom edge
    if fp["family"] == "TO_POWER" and int(fp["pins"]) >= 3:
        lead_n = min(int(fp["pins"]), 8)
        pitch = float(fp["pitch"])
        span = (lead_n - 1) * pitch
        if span <= bx - 1.0:
            slot_w = min(0.8, max(0.35, pitch * 0.28))
            for i in range(lead_n - 1):
                sx = (i + 0.5 - (lead_n - 1) / 2.0) * pitch
                cuts.append(
                    sg_build.box(
                        sx - slot_w / 2.0,
                        sx + slot_w / 2.0,
                        -by / 2.0 - 1.2,
                        -by / 2.0 + 1.4,
                        0.8,
                        pocket_z0 + 0.8,
                    )
                )

    # 5. 4x PCB mounting screw through-holes through full base/collar
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            hx = sx * mx / 2.0
            hy = sy * my / 2.0
            cuts.append(sg_build.cylz(hole_d, hx, hy, -1.0, top_lid_z + act_h + 1.0))

    solid = sg_build.cut(solid, cuts)
    if solid.isNull() or not solid.isValid() or len(solid.Solids) != 1:
        raise RuntimeError(f"Invalid B-rep solid for {fp['slug']}: valid={solid.isValid()}, solids={len(solid.Solids)}")
    return solid


def export_step(fp: Dict[str, Any], solid: Part.Shape, out_path: Path) -> None:
    doc_name = fp["slug"].replace("-", "_")
    doc = App.newDocument(doc_name)
    try:
        obj = doc.addObject("Part::Feature", "SocketReference")
        obj.Label = f"{fp['short_code']} Socket Reference"
        obj.Shape = solid
        doc.recompute()
        Import.export([obj], str(out_path))
    finally:
        App.closeDocument(doc.Name)


def render_blueprint_svg(fp: Dict[str, Any], chip: Chip, pogo: Pogo, layout_kind: str) -> str:
    """Render a 520x420 top-view CAD keep-out SVG blueprint enriched with auto_2d3d contact geometry."""
    kx = float(fp["keepout_x"])
    ky = float(fp["keepout_y"])
    bx = float(fp["body_x"])
    by = float(fp["body_y"])
    mx = float(fp["mount_pitch_x"])
    my = float(fp["mount_pitch_y"])
    hole_d = float(fp["mount_hole_d"])
    total_h = float(fp["total_height"])

    cx, cy = 200.0, 200.0
    scale = min(220.0 / max(kx, 1.0), 210.0 / max(ky, 1.0))
    kw, kh = kx * scale, ky * scale
    bw, bh = max(16.0, bx * scale), max(16.0, by * scale)
    mw, mh = mx * scale, my * scale
    hr = max(4.0, (hole_d * scale) / 2.0)

    x0, y0 = cx - kw / 2.0, cy - kh / 2.0
    x1, y1 = cx + kw / 2.0, cy + kh / 2.0
    chamfer = min(16.0, max(9.0, min(kw, kh) * 0.08))

    # Contact rendering inside IC pocket (scaled from chip coordinates)
    c_scale_x = bw / max(bx, 0.1)
    c_scale_y = bh / max(by, 0.1)
    contact_elems: List[str] = []
    contacts = chip.contacts
    # Subsample visually only for 600+ ball arrays so SVG stays crisp and compact (<14 KB)
    step = 2 if len(contacts) > 500 else 1
    dot_r = max(0.85, min(2.4, pogo.barrel_d * min(c_scale_x, c_scale_y) * 0.42))
    for idx in range(0, len(contacts), step):
        px, py = contacts[idx]
        sx = cx + px * c_scale_x
        sy = cy - py * c_scale_y  # +Y in CAD is up (-Y in SVG)
        if layout_kind == "power_tabs" and idx == len(contacts) - 1:
            tw = min(bw * 0.56, 26.0)
            th = min(bh * 0.28, 16.0)
            contact_elems.append(
                f'<rect x="{sx - tw / 2:.1f}" y="{sy - th / 2:.1f}" width="{tw:.1f}" height="{th:.1f}" rx="1.5" '
                f'fill="#38bdf8" fill-opacity="0.35" stroke="#7dd3fc" stroke-width="1"/>'
            )
        elif layout_kind in ("dual_row", "perimeter") and fp["family"] == "QFP":
            lw = 3.6 if abs(px) > abs(py) else 1.7
            lh = 1.7 if abs(px) > abs(py) else 3.6
            contact_elems.append(
                f'<rect x="{sx - lw / 2:.1f}" y="{sy - lh / 2:.1f}" width="{lw:.1f}" height="{lh:.1f}" '
                f'fill="#93c5fd" fill-opacity="0.85"/>'
            )
        else:
            contact_elems.append(
                f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{dot_r:.2f}" fill="#93c5fd" fill-opacity="0.82"/>'
            )

    # Center exposed pad cue for QFN / LFCSP / DFN / WSON
    epad_svg = ""
    if fp["family"] == "QFN" and fp["family_slug"] != "plcc-clcc-lcc-test-sockets":
        ew, eh = bw * 0.46, bh * 0.46
        epad_svg = (
            f'<rect x="{cx - ew / 2:.1f}" y="{cy - eh / 2:.1f}" width="{ew:.1f}" height="{eh:.1f}" rx="1.5" '
            f'fill="#0ea5e9" fill-opacity="0.18" stroke="#38bdf8" stroke-width="1" stroke-dasharray="3 2"/>'
        )

    holes_svg = "".join(
        f'<circle cx="{cx + sx * mw / 2:.1f}" cy="{cy + sy * mh / 2:.1f}" r="{hr:.1f}" '
        f'fill="#0f172a" stroke="#38bdf8" stroke-width="1.6"/>'
        f'<line x1="{cx + sx * mw / 2 - hr - 3:.1f}" y1="{cy + sy * mh / 2:.1f}" '
        f'x2="{cx + sx * mw / 2 + hr + 3:.1f}" y2="{cy + sy * mh / 2:.1f}" stroke="#475569" stroke-width="0.8"/>'
        f'<line x1="{cx + sx * mw / 2:.1f}" y1="{cy + sy * mh / 2 - hr - 3:.1f}" '
        f'x2="{cx + sx * mw / 2:.1f}" y2="{cy + sy * mh / 2 + hr + 3:.1f}" stroke="#475569" stroke-width="0.8"/>'
        for sx in (-1.0, 1.0)
        for sy in (-1.0, 1.0)
    )

    lid_pad = min(11.0, kw * 0.06)
    code_esc = escape(fp["code"])
    ic_label = escape(f"{bx:g}x{by:g}")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 520 420" role="img" aria-label="{code_esc} PCB keep-out blueprint">
  <rect width="520" height="420" rx="10" fill="#0f172a"/>
  <defs>
    <pattern id="grid" width="20" height="20" patternUnits="userSpaceOnUse">
      <path d="M 20 0 L 0 0 0 20" fill="none" stroke="#1e293b" stroke-width="1"/>
    </pattern>
  </defs>
  <rect width="520" height="420" rx="10" fill="url(#grid)"/>

  <!-- Header -->
  <text x="20" y="27" fill="#f8fafc" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="12.5" font-weight="700">{code_esc}</text>
  <text x="20" y="45" fill="#94a3b8" font-family="ui-sans-serif, system-ui, sans-serif" font-size="10.5">Structured 3D STEP (AP214) &amp; PCB Keep-Out Blueprint (Top View · mm)</text>

  <!-- Centerlines -->
  <line x1="{x0 - 10:.1f}" y1="{cy:.1f}" x2="{x1 + 10:.1f}" y2="{cy:.1f}" stroke="#1e293b" stroke-width="1" stroke-dasharray="5 3"/>
  <line x1="{cx:.1f}" y1="{y0 - 10:.1f}" x2="{cx:.1f}" y2="{y1 + 10:.1f}" stroke="#1e293b" stroke-width="1" stroke-dasharray="5 3"/>

  <!-- Outer Socket Keep-Out Polygon with Pin-1 Chamfer -->
  <polygon points="{x0 + chamfer:.1f},{y0:.1f} {x1:.1f},{y0:.1f} {x1:.1f},{y1:.1f} {x0:.1f},{y1:.1f} {x0:.1f},{y0 + chamfer:.1f}"
           fill="#1e293b" fill-opacity="0.76" stroke="#22d3ee" stroke-width="2" stroke-dasharray="6 3"/>

  <!-- Stepped Upper Lid / Frame Envelope -->
  <rect x="{x0 + lid_pad:.1f}" y="{y0 + lid_pad:.1f}" width="{kw - 2 * lid_pad:.1f}" height="{kh - 2 * lid_pad:.1f}" rx="3"
        fill="none" stroke="#475569" stroke-width="1.2"/>

  <!-- IC Package Nest Pocket & Contacts -->
  <rect x="{cx - bw / 2:.1f}" y="{cy - bh / 2:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2"
        fill="#1d4ed8" fill-opacity="0.24" stroke="#60a5fa" stroke-width="1.7"/>
  {epad_svg}
  {"".join(contact_elems)}
  <rect x="{cx - 26:.1f}" y="{cy - 8:.1f}" width="52" height="16" rx="3" fill="#0f172a" fill-opacity="0.82"/>
  <text x="{cx:.1f}" y="{cy + 3.5:.1f}" text-anchor="middle" fill="#dbeafe" font-family="ui-monospace, monospace" font-size="9.5" font-weight="600">IC {ic_label}</text>

  <!-- Pin 1 Orientation Marker -->
  <polygon points="{x0 + 4:.1f},{y0 + chamfer + 6:.1f} {x0 + chamfer + 6:.1f},{y0 + 4:.1f} {x0 + 4:.1f},{y0 + 4:.1f}" fill="#f59e0b"/>
  <text x="{x0:.1f}" y="{y0 - 7:.1f}" fill="#fbbf24" font-family="ui-monospace, monospace" font-size="10" font-weight="700">PIN 1 (A1)</text>

  <!-- 4x Mounting Holes -->
  {holes_svg}

  <!-- Dimension Lines: Keep-Out X (bottom) -->
  <line x1="{x0:.1f}" y1="{y1 + 20:.1f}" x2="{x1:.1f}" y2="{y1 + 20:.1f}" stroke="#22d3ee" stroke-width="1.3"/>
  <line x1="{x0:.1f}" y1="{y1 + 4:.1f}" x2="{x0:.1f}" y2="{y1 + 26:.1f}" stroke="#22d3ee" stroke-width="1"/>
  <line x1="{x1:.1f}" y1="{y1 + 4:.1f}" x2="{x1:.1f}" y2="{y1 + 26:.1f}" stroke="#22d3ee" stroke-width="1"/>
  <text x="{cx:.1f}" y="{y1 + 36:.1f}" text-anchor="middle" fill="#22d3ee" font-family="ui-monospace, monospace" font-size="10.5" font-weight="700">Keep-Out X: {kx:g} mm (Holes: {mx:g} mm)</text>

  <!-- Dimension Lines: Keep-Out Y (right) -->
  <line x1="{x1 + 18:.1f}" y1="{y0:.1f}" x2="{x1 + 18:.1f}" y2="{y1:.1f}" stroke="#22d3ee" stroke-width="1.3"/>
  <line x1="{x1 + 4:.1f}" y1="{y0:.1f}" x2="{x1 + 24:.1f}" y2="{y0:.1f}" stroke="#22d3ee" stroke-width="1"/>
  <line x1="{x1 + 4:.1f}" y1="{y1:.1f}" x2="{x1 + 24:.1f}" y2="{y1:.1f}" stroke="#22d3ee" stroke-width="1"/>
  <text x="{x1 + 26:.1f}" y="{cy + 4:.1f}" fill="#22d3ee" font-family="ui-monospace, monospace" font-size="10.5" font-weight="700">Y: {ky:g} mm</text>

  <!-- Right Spec Callout -->
  <rect x="364" y="64" width="142" height="162" rx="6" fill="#020617" stroke="#334155" stroke-width="1"/>
  <text x="375" y="84" fill="#38bdf8" font-family="ui-monospace, monospace" font-size="10" font-weight="700">CAD &amp; PROBE SPECS</text>
  <text x="375" y="103" fill="#e2e8f0" font-family="ui-sans-serif, sans-serif" font-size="10">Contacts: {fp['pins']}</text>
  <text x="375" y="120" fill="#e2e8f0" font-family="ui-sans-serif, sans-serif" font-size="10">Min Pitch: {fp['pitch']:.2f} mm</text>
  <text x="375" y="137" fill="#e2e8f0" font-family="ui-sans-serif, sans-serif" font-size="10">Mount: 4x {escape(fp['mount_screw'])} (Ø{hole_d:g})</text>
  <text x="375" y="154" fill="#e2e8f0" font-family="ui-sans-serif, sans-serif" font-size="10">Hole Pitch: {mx:g}x{my:g} mm</text>
  <text x="375" y="171" fill="#e2e8f0" font-family="ui-sans-serif, sans-serif" font-size="10">Ref Probe Ø: {pogo.barrel_d:.2f} mm</text>
  <text x="375" y="188" fill="#e2e8f0" font-family="ui-sans-serif, sans-serif" font-size="10">Work Stroke: {pogo.work:.2f} mm</text>
  <text x="375" y="205" fill="#94a3b8" font-family="ui-sans-serif, sans-serif" font-size="10">Nom. Height: ~{total_h:g} mm</text>

  <!-- Legend Box -->
  <rect x="364" y="238" width="142" height="72" rx="6" fill="#020617" stroke="#1e293b" stroke-width="1"/>
  <text x="375" y="256" fill="#22d3ee" font-family="ui-monospace, monospace" font-size="9.5" font-weight="700">STEP AP214 INCLUDED</text>
  <text x="375" y="273" fill="#cbd5e1" font-family="ui-sans-serif, sans-serif" font-size="9.5">• 4x mounting holes</text>
  <text x="375" y="288" fill="#cbd5e1" font-family="ui-sans-serif, sans-serif" font-size="9.5">• IC nest &amp; Pin-1 chamfer</text>
  <text x="375" y="303" fill="#cbd5e1" font-family="ui-sans-serif, sans-serif" font-size="9.5">• Lid &amp; height envelope</text>

  <!-- Footer -->
  <text x="20" y="404" fill="#64748b" font-family="ui-sans-serif, sans-serif" font-size="10">Preliminary CAD/keep-out guidance; final dimensions confirmed against your IC package outline drawing | fasticsocket.com</text>
</svg>
"""


def render_3d_preview_png(fp: Dict[str, Any], solid: Part.Shape, chip: Chip, pogo: Pogo, out_path: Path) -> None:
    """Render a 2-panel 3D STEP isometric & mid-plane cutaway preview PNG using auto_2d3d socketgen.render."""
    kx = float(fp["keepout_x"])
    ky = float(fp["keepout_y"])
    bx = float(fp["body_x"])
    by = float(fp["body_y"])
    mx = float(fp["mount_pitch_x"])
    my = float(fp["mount_pitch_y"])
    base_h = float(fp["base_h"])
    pocket_z0 = max(2.2, base_h - 1.6)

    deflection = max(0.08, min(kx, ky) * 0.008)
    housing_verts, housing_tris = sg_render.mesh(solid, deflection)
    items = [(housing_verts, housing_tris, (0.64, 0.76, 0.89), (0.0, 0.0, 0.0))]

    # Add representative gold spring-probe tips inside the CNC IC pocket
    contacts = chip.contacts
    step = max(1, len(contacts) // 220)
    tip_d = min(max(0.24, pogo.barrel_d * 0.82), max(0.32, float(fp["pitch"]) * 0.62))
    probe_shapes = [
        sg_build.cylz(tip_d, float(px), float(py), pocket_z0 - 0.5, pocket_z0 + 0.55)
        for px, py in contacts[::step]
    ]
    if probe_shapes:
        probe_comp = Part.makeCompound(probe_shapes)
        pv, pt = sg_render.mesh(probe_comp, max(0.05, tip_d * 0.28))
        if len(pt):
            items.append((pv, pt, (0.96, 0.73, 0.16), (0.0, 0.0, 0.0)))

    fig, axes = plt.subplots(1, 2, figsize=(8.8, 4.5), dpi=110, facecolor="#0f172a")
    fig.subplots_adjust(left=0.03, right=0.97, top=0.81, bottom=0.11, wspace=0.06)

    for ax in axes:
        ax.set_facecolor("#0f172a")

    sg_render.draw(axes[0], items, az=-56, el=30, title="")
    axes[0].set_title("3D STEP Isometric (AP214 + 4x Mount Holes)", color="#38bdf8", fontsize=9.5, fontweight="bold", pad=6)

    sg_render.draw(axes[1], items, az=-64, el=22, title="", clip_y=0.0)
    axes[1].set_title("Mid-Plane Cutaway (Y >= 0 Pocket & Bore)", color="#22d3ee", fontsize=9.5, fontweight="bold", pad=6)

    title_code = fp["code"] if len(fp["code"]) <= 44 else fp["short_code"] + " (" + f"{fp['pitch']:.2f} mm pitch)"
    fig.text(
        0.035,
        0.93,
        f"{title_code} — 3D STEP (AP214) & Cutaway Preview",
        color="#f8fafc",
        fontsize=10.2,
        fontweight="bold",
        family="monospace",
    )
    fig.text(
        0.035,
        0.875,
        f"Keep-Out: {kx:g}x{ky:g} mm  |  IC Pocket: {bx:g}x{by:g} mm  |  Mount: 4x {fp['mount_screw']} ({mx:g}x{my:g} mm)  |  Nom. H: ~{fp['total_height']:g} mm",
        color="#94a3b8",
        fontsize=8.6,
    )
    fig.text(
        0.035,
        0.035,
        "Generated from Open CASCADE B-Rep STEP geometry (auto_2d3d) · Final probe & housing tolerances confirmed per POD | fasticsocket.com",
        color="#64748b",
        fontsize=7.8,
    )
    fig.savefig(str(out_path), facecolor="#0f172a")
    plt.close(fig)


def main() -> int:
    CAD_DIR.mkdir(parents=True, exist_ok=True)
    built_steps = 0
    built_svgs = 0
    built_pngs = 0

    for fp in FOOTPRINTS:
        slug = fp["slug"]
        step_path = CAD_DIR / f"{slug}.step"
        svg_path = CAD_DIR / f"{slug}.svg"
        png_path = CAD_DIR / f"{slug}-3d.png"

        chip, pogo, layout_kind = _derive_auto2d3d_chip_and_pogo(fp)

        # Preserve already-shipped structured FreeCAD STEP files (>=20 KB); upgrade 5 KB box envelopes & build all new packages
        need_step = (not step_path.exists()) or (step_path.stat().st_size < 20000)
        if need_step:
            solid = build_structured_step_solid(fp)
            export_step(fp, solid, step_path)
            built_steps += 1

        # Verify STEP geometry in FreeCAD Part
        verify = Part.Shape()
        verify.read(str(step_path))
        cyls = [f for f in verify.Faces if "Cylinder" in str(f.Surface)]
        bb = verify.BoundBox
        if len(verify.Solids) != 1 or not verify.isValid() or len(cyls) < 4:
            raise RuntimeError(
                f"STEP verification failed for {slug}: solids={len(verify.Solids)}, valid={verify.isValid()}, cyls={len(cyls)}"
            )
        if abs(bb.XLength - fp["keepout_x"]) > 0.05 or abs(bb.YLength - fp["keepout_y"]) > 0.05:
            raise RuntimeError(
                f"STEP BoundBox X/Y mismatch for {slug}: got ({bb.XLength:.2f}, {bb.YLength:.2f}), "
                f"expected ({fp['keepout_x']}, {fp['keepout_y']})"
            )

        svg_text = render_blueprint_svg(fp, chip, pogo, layout_kind)
        svg_path.write_text(svg_text, encoding="utf-8")
        built_svgs += 1

        render_3d_preview_png(fp, verify, chip, pogo, png_path)
        built_pngs += 1

    print(
        f"OK: verified {len(FOOTPRINTS)} footprints via auto_2d3d + FreeCAD "
        f"(built {built_steps} structured STEP models, {built_svgs} 2D SVG blueprints, {built_pngs} 3D PNG renders)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
