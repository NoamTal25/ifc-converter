"""
golden_geometry.py — the SINGLE shared parametric window recipe.

Both ``generate_goldens.py`` (which writes the reviewable golden template IFCs) and the
converter (``IFC_window_converter_V2.py``, which rebuilds baked windows in-place) author
geometry through this one module. That guarantees a converted window is *provably identical*
to its golden template, only scaled to the measured instance dimensions.

Geometry entities (``IfcExtrudedAreaSolid`` / ``IfcRectangleProfileDef`` / placements / points /
directions) are stable across IFC2X3 / IFC4 / IFC4X3, so this module is schema-agnostic. (The frame
is 4 solid ``IfcRectangleProfileDef`` bars, NOT an ``IfcRectangleHollowProfileDef`` — Gaudi
mis-renders the hollow profile; §6.) The schema-*specific* parts
(surface styles, window-type & panel property sets, Pset value types) live in
``schema_adapter.py``.

Coordinate convention (profile 2D plane): **X = width, Y = height**; the solid is extruded
along the *depth* axis (through-wall). The caller supplies ``depth_dir`` + ``width_dir`` so
the same recipe lands axis-aligned for a standalone golden, or along the measured through-wall
axis for an in-wall instance.
"""
import numpy as np

# ── canonical FormX frame proportions (millimetres) — used by the standalone goldens.
# The converter passes its own file-unit values (FRAME_THK_M / scale, …) instead.
LINING_DEPTH = 120.0   # frame depth into wall (extrusion depth)
LINING_THK   =  60.0   # frame face width  (width of each of the 4 lining bars)
GLAZE_THK    =  24.0   # glazing unit thickness
BAR_THK      =  60.0   # mullion / transom thickness


# ── low-level entity helpers ────────────────────────────────────────────────────
def _pt(f, *c):
    return f.create_entity("IfcCartesianPoint", Coordinates=tuple(float(x) for x in c))

def _dir(f, *c):
    return f.create_entity("IfcDirection", DirectionRatios=tuple(float(x) for x in c))

def _ax2(f, cx=0.0, cy=0.0):
    return f.create_entity("IfcAxis2Placement2D",
                           Location=_pt(f, cx, cy), RefDirection=_dir(f, 1, 0))


def _extrude_along(f, profile, center, depth_dir, width_dir, depth):
    """Extrude ``profile`` by ``depth`` along ``depth_dir``, centred on ``center``.

    Maps profile-local +Z → ``depth_dir`` and profile-local +X → ``width_dir`` (so profile X
    is window width and profile Y is window height). The placement Location is pulled back half
    the depth so the solid straddles ``center`` in the through-wall direction; any in-plane
    offset of the part lives in the profile's own 2D Position (cx, cy).
    """
    loc = np.asarray(center, float) - np.asarray(depth_dir, float) * (depth / 2.0)
    pos = f.create_entity("IfcAxis2Placement3D", Location=_pt(f, *loc),
                          Axis=_dir(f, *depth_dir), RefDirection=_dir(f, *width_dir))
    return f.create_entity("IfcExtrudedAreaSolid", SweptArea=profile, Position=pos,
                           ExtrudedDirection=_dir(f, 0, 0, 1), Depth=float(depth))


def _rect(f, xdim, ydim, cx=0.0, cy=0.0):
    return f.create_entity("IfcRectangleProfileDef", ProfileType="AREA",
                           Position=_ax2(f, cx, cy), XDim=float(xdim), YDim=float(ydim))


def _poly_profile(f, pts):
    """A solid closed-polygon profile (``IfcArbitraryClosedProfileDef``) from 2D (x=width, y=height)
    points. Explicitly closed (first point repeated). Used for non-rectangular members (trapezoid
    frame strips + pane) — a SOLID arbitrary profile, never a hollow ring, so it renders flush in
    every viewer (the §6 Gaudi lesson only bit ``IfcRectangleHollowProfileDef``)."""
    cpts = [_pt(f, float(x), float(y)) for (x, y) in pts]
    cpts.append(cpts[0])
    line = f.create_entity("IfcPolyline", Points=cpts)
    return f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=line)


def _signed_area(pts):
    a = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def _ensure_ccw(pts):
    """Return pts wound counter-clockwise (positive signed area)."""
    return list(pts) if _signed_area(pts) > 0 else list(pts)[::-1]


def _inset_convex(pts, d):
    """Inset a convex CCW polygon inward by distance ``d`` (mitred corners, like a picture frame).

    Each edge is offset inward along its inward normal by ``d``; the inset vertex is the intersection
    of the two offset edge-lines meeting at that vertex. Returns the new CCW vertex list, or ``None``
    if the shape collapses (inset larger than the polygon can bear) or an edge is degenerate."""
    n = len(pts)
    P = [np.asarray(p, float) for p in pts]
    lines = []
    for i in range(n):
        e = P[(i + 1) % n] - P[i]
        L = float(np.hypot(e[0], e[1]))
        if L < 1e-9:
            return None
        t = e / L
        nrm = np.array([-t[1], t[0]])       # inward normal for a CCW polygon
        lines.append((P[i] + nrm * d, t))
    out = []
    for i in range(n):
        p0, t0 = lines[(i - 1) % n]          # edge arriving at vertex i
        p1, t1 = lines[i]                    # edge leaving vertex i
        A = np.array([[t0[0], -t1[0]], [t0[1], -t1[1]]])
        if abs(A[0, 0] * A[1, 1] - A[0, 1] * A[1, 0]) < 1e-9:
            return None                      # parallel edges → no clean corner
        s = np.linalg.solve(A, p1 - p0)
        out.append(tuple((p0 + s[0] * t0).tolist()))
    if _signed_area(out) <= 1e-9:
        return None
    return out


def build_trapezoid_items(f, corners, depth, *, frame_thk, glaze_thk,
                          center=(0.0, 0.0, 0.0), depth_dir=(0.0, 0.0, 1.0),
                          width_dir=(1.0, 0.0, 0.0)):
    """Author a TRAPEZOID (any convex quad) fixed window: four solid frame strips (one per edge) +
    one inset solid pane. The frame is the border between the outer quad and an inward-offset inner
    quad, tiled as four mitred solid strips — the direct analog of the rectangle recipe's four solid
    bars, so it renders flush (no hollow profile, §6).

    ``corners``: 4 ``(x=width, y=height)`` points RELATIVE TO ``center`` (any winding). Same
    profile→world convention as ``build_window_items`` (profile +X → ``width_dir``, +Y → the height
    direction ``depth_dir × width_dir``), extruded ``depth`` along ``depth_dir`` and straddling
    ``center``.

    Returns a list of ``(solid, role)`` with roles ∈ {"frame" (×4), "pane" (×1)} — same role
    vocabulary + count as a single-pane rectangle window, so styling / verify / the tester treat it
    uniformly. Raises ``ValueError`` if the quad is degenerate or the frame can't be inset."""
    if len(corners) != 4:
        raise ValueError(f"trapezoid needs 4 corners, got {len(corners)}")
    outer = _ensure_ccw([(float(x), float(y)) for x, y in corners])
    edge_len = [float(np.hypot(outer[(i + 1) % 4][0] - outer[i][0],
                               outer[(i + 1) % 4][1] - outer[i][1])) for i in range(4)]
    if min(edge_len) < 1e-6:
        raise ValueError("degenerate trapezoid edge")
    ft = float(min(frame_thk, 0.4 * min(edge_len)))     # keep the shortest edge non-degenerate
    inner = _inset_convex(outer, ft)
    if inner is None:
        raise ValueError("trapezoid frame inset collapsed (frame too thick for the shape)")

    items = []
    for i in range(4):     # one mitred solid strip per edge (outer edge → inner edge)
        strip = _ensure_ccw([outer[i], outer[(i + 1) % 4], inner[(i + 1) % 4], inner[i]])
        items.append((_extrude_along(f, _poly_profile(f, strip),
                                     center, depth_dir, width_dir, depth), "frame"))
    items.append((_extrude_along(f, _poly_profile(f, inner),     # glazing fills the inner opening
                                 center, depth_dir, width_dir, depth), "pane"))
    return items


# ── the recipe ───────────────────────────────────────────────────────────────────
def build_window_items(f, width, height, depth, *, frame_thk, glaze_thk, bar_thk, split,
                        center=(0.0, 0.0, 0.0), depth_dir=(0.0, 0.0, 1.0),
                        width_dir=(1.0, 0.0, 0.0)):
    """Author one window's body as clean parametric swept solids.

    Returns a list of ``(solid, role)`` where role ∈ {"frame", "bar", "pane"}:
      - exactly FOUR "frame" solids (the lining border, as 4 solid bars — see note below),
      - 0 or 1 "bar" (mullion if split='V', transom if split='H'),
      - 1 or 2 "pane" (centred glazing).

    FRAME = 4 SOLID BARS, NOT a hollow profile (CLAUDE.md §6). FormX's viewer Gaudi mis-renders
    ``IfcRectangleHollowProfileDef`` — it draws the ring's inner opening larger than authored,
    leaving a uniform "space" band between the lining and the pane (Blender/openIFC render the same
    mesh flush; the repo README also notes openIFC *skips* hollow-profile frames). Building the
    border from four plain ``IfcRectangleProfileDef`` bars renders flush in every viewer, including
    Gaudi (confirmed by side-by-side test), at the cost of 4 solids instead of 1.

    ``split``: None → single pane · 'V' → vertical mullion, left/right panes
    (DOUBLE_HORIZONTAL) · 'H' → horizontal transom, top/bottom panes (DOUBLE_VERTICAL /
    double-hung sashes).

    All lengths are in the caller's file units. ``frame_thk`` / ``glaze_thk`` are clamped so a
    small instance still yields a valid (non-degenerate) frame + inset pane.
    """
    # Clamp so a tiny instance can't produce a frame thicker than the window or a glaze unit
    # deeper than the wall (identical clamps to window converter v1 — goldens never trip them).
    frame_thk = float(min(frame_thk, 0.4 * min(width, height)))
    glaze_thk = float(min(glaze_thk, 0.6 * depth))
    bar_thk   = float(min(bar_thk, 0.4 * min(width, height)))

    # Glazing fills the FULL lining depth and exactly fills the opening, flush with the lining
    # faces — so there is no recessed "well" (the Gaudi gap) and the glass front tiles cleanly
    # against the lining front (adjacent areas, non-overlapping → no z-fighting). The
    # mullion/transom run the FULL window extent so they meet the head/sill/jambs instead of
    # stopping at the inner opening (they used to end at iH/iW, leaving the gap at the frame top).
    glaze_depth = depth

    iW = width - 2 * frame_thk     # inner glazed-opening width
    iH = height - 2 * frame_thk    # inner glazed-opening height

    items = []
    # Outer lining frame — FOUR solid bars (top/bottom span full width; left/right span the inner
    # height between them), forming a border of thickness `frame_thk`. Replaces the single
    # IfcRectangleHollowProfileDef, which Gaudi mis-renders (the pane↔frame "space" — §6).
    items += [
        (_extrude_along(f, _rect(f, width, frame_thk, cy=(height - frame_thk) / 2.0),
                        center, depth_dir, width_dir, depth), "frame"),   # head
        (_extrude_along(f, _rect(f, width, frame_thk, cy=-(height - frame_thk) / 2.0),
                        center, depth_dir, width_dir, depth), "frame"),   # sill
        (_extrude_along(f, _rect(f, frame_thk, iH, cx=-(width - frame_thk) / 2.0),
                        center, depth_dir, width_dir, depth), "frame"),   # left jamb
        (_extrude_along(f, _rect(f, frame_thk, iH, cx=(width - frame_thk) / 2.0),
                        center, depth_dir, width_dir, depth), "frame"),   # right jamb
    ]

    if split == "V":
        # Vertical mullion between the jambs (meets head + sill); left + right panes.
        items.append((_extrude_along(f, _rect(f, bar_thk, iH),
                                     center, depth_dir, width_dir, depth), "bar"))
        pane_w = (iW - bar_thk) / 2.0
        off = bar_thk / 2.0 + pane_w / 2.0
        for cx in (-off, off):
            items.append((_extrude_along(f, _rect(f, pane_w, iH, cx=cx),
                                        center, depth_dir, width_dir, glaze_depth), "pane"))

    elif split == "H":
        # Horizontal transom between the jambs (meets head + sill); top + bottom panes.
        items.append((_extrude_along(f, _rect(f, iW, bar_thk),
                                     center, depth_dir, width_dir, depth), "bar"))
        pane_h = (iH - bar_thk) / 2.0
        off = bar_thk / 2.0 + pane_h / 2.0
        for cy in (off, -off):
            items.append((_extrude_along(f, _rect(f, iW, pane_h, cy=cy),
                                        center, depth_dir, width_dir, glaze_depth), "pane"))

    else:
        # Single pane filling the opening.
        items.append((_extrude_along(f, _rect(f, iW, iH),
                                     center, depth_dir, width_dir, glaze_depth), "pane"))

    return items
