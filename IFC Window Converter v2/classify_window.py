"""
classify_window.py — map a baked IfcWindow to a FormX window type + build recipe.

Pure and geometry-free: it reads only the family/type **Name** (Revit names look like
``Window-Casement-Double:60" x 60":1624599``). The converter applies the *geometric* gates
(fill-ratio < 0.95, unreadable / GeometricSet geometry) separately; here we only handle the
name-driven type/panel mapping.

FormX window taxonomy (PDF "IFC Standardizer: Template Gallery categorizing"), reconciled against
FormX's real name→type library (``classification_ground_truth.csv``, 853 labelled IfcWindow names):
  SINGLE_PANEL_WINDOW × {FIXED, CASEMENT, AWNING, SLIDER, DOUBLE_HUNG}
  TRAPEZOID_WINDOW           (classified by name; parametric golden not built yet → gated)
  DOUBLE_HORIZONTAL_WINDOW / DOUBLE_VERTICAL_WINDOW  (goldens exist but NO Revit family name maps to
                             them in the library — even '…-Double' units are single-panel windows
                             with an operation type; the compound doubles are produced only by a
                             future adjacency-merge pass, never by name → not emitted here.)

Two CSV-driven changes vs the first pass:
  * SKYLIGHTS are FormX windows, not gated: 'Skylight-Flat' → SINGLE_PANEL_WINDOW/FIXED,
    'Skylight-Top-Hung' → SINGLE_PANEL_WINDOW/AWNING (checked before the 'hung' rule).
  * '…-Double' (Window-Casement-Double, Window-Sliding-Double, Window-Double-Hung-Double) →
    SINGLE_PANEL_WINDOW with the operation panel, NOT a compound DOUBLE_* type.

Returns a recipe dict consumed by the converter:
  { gate, reason, formx_type, predef, split, part_type, golden,
    panels:[(PanelPosition, IfcWindowPanelOperationEnum)], pset_panel:{...}, name }
"""

# FormX panel label → IfcWindowPanelOperationEnum (schema-stable in IFC2X3/IFC4/IFC4X3)
PANEL_OP = {
    "WINDOW_PANEL_FIXED":       "FIXEDCASEMENT",
    "WINDOW_PANEL_CASEMENT":    "SIDEHUNGRIGHTHAND",
    "WINDOW_PANEL_AWNING":      "TOPHUNG",
    "WINDOW_PANEL_SLIDER":      "SLIDINGHORIZONTAL",
    "WINDOW_PANEL_DOUBLE_HUNG": "SLIDINGVERTICAL",
}

# operation keyword found in the name → FormX panel label
_OP_KEYWORD = [
    ("casement", "WINDOW_PANEL_CASEMENT"),
    ("awning",   "WINDOW_PANEL_AWNING"),
    ("slider",   "WINDOW_PANEL_SLIDER"),
    ("sliding",  "WINDOW_PANEL_SLIDER"),
    ("glid",     "WINDOW_PANEL_SLIDER"),   # Andersen 'Gliding'/'Glider' product line = horizontal slider
    ("fixed",    "WINDOW_PANEL_FIXED"),
]


def _name_blob(win, wt):
    return " ".join(s for s in (getattr(win, "Name", None),
                                getattr(wt, "Name", None)) if s).lower()


def _trailing_id(name):
    """Revit names end in ':<elementid>' — keep it as a stable handle (matches v1)."""
    if name and ":" in name:
        tail = name.rsplit(":", 1)[-1].strip()
        if tail:
            return tail
    return None


def _panel_from_keyword(blob):
    for kw, label in _OP_KEYWORD:
        if kw in blob:
            return label
    return "WINDOW_PANEL_FIXED"      # confirmed default when no operation keyword matches


def _named(formx_type, win):
    eid = _trailing_id(getattr(win, "Name", None))
    return f"{formx_type}:{eid}" if eid else formx_type


_SINGLE_GOLDEN = {
    "WINDOW_PANEL_FIXED":    "SINGLE-FIXED.ifc",
    "WINDOW_PANEL_CASEMENT": "SINGLE-CASEMENT.ifc",
    "WINDOW_PANEL_AWNING":   "SINGLE-AWNING.ifc",
    "WINDOW_PANEL_SLIDER":   "SINGLE-SLIDER.ifc",
}


def _single(win, panel, reason):
    """One SINGLE_PANEL_WINDOW recipe with the given operation panel."""
    return dict(gate=False, reason=reason,
                formx_type="SINGLE_PANEL_WINDOW", predef="WINDOW",
                split=None, part_type="SINGLE_PANEL", golden=_SINGLE_GOLDEN[panel],
                panels=[("MIDDLE", PANEL_OP[panel])],
                pset_panel={"PanelType": panel},
                name=_named("SINGLE_PANEL_WINDOW", win))


def classify(win, wt=None):
    """Return the build recipe for one window (see module docstring)."""
    blob = _name_blob(win, wt)

    # 1) trapezoid — a fixed direct-glaze rake unit (TRAPEZOID_WINDOW). Built from the instance's
    #    MEASURED 4-corner silhouette via the shared trapezoid recipe (golden TRAPEZOID.ifc). The
    #    converter still gates it geometrically if the silhouette isn't a clean convex quad.
    if "trapezoid" in blob:
        return dict(gate=False, reason="trapezoid (fixed rake unit)",
                    formx_type="TRAPEZOID_WINDOW", predef="WINDOW",
                    split=None, part_type="SINGLE_PANEL", shape="trapezoid",
                    golden="TRAPEZOID.ifc",
                    panels=[("MIDDLE", PANEL_OP["WINDOW_PANEL_FIXED"])],
                    pset_panel={"PanelType": "WINDOW_PANEL_FIXED"},
                    name=_named("TRAPEZOID_WINDOW", win))

    # 2) skylight — a FormX window (NOT gated): flat → FIXED, top-hung → AWNING. Checked BEFORE the
    #    'hung' rule so 'Skylight-Top-Hung' becomes an awning single, not a double-hung.
    if "skylight" in blob:
        panel = "WINDOW_PANEL_FIXED" if ("flat" in blob or "fixed" in blob) else "WINDOW_PANEL_AWNING"
        return _single(win, panel, reason=f"skylight ({panel})")

    # 3) any "…hung…" → SINGLE_PANEL_WINDOW with a DOUBLE_HUNG panel (two stacked sashes). FormX has
    #    one hung panel type (DOUBLE_HUNG), so single/double/double-double-hung all map here.
    if "hung" in blob:
        return dict(gate=False, reason="hung (single panel, stacked sashes)",
                    formx_type="SINGLE_PANEL_WINDOW", predef="WINDOW",
                    split="H", part_type="DOUBLE_PANEL_HORIZONTAL",
                    golden="SINGLE-DOUBLEHUNG.ifc",
                    panels=[("TOP", PANEL_OP["WINDOW_PANEL_DOUBLE_HUNG"]),
                            ("BOTTOM", PANEL_OP["WINDOW_PANEL_DOUBLE_HUNG"])],
                    pset_panel={"PanelType": "WINDOW_PANEL_DOUBLE_HUNG"},
                    name=_named("SINGLE_PANEL_WINDOW", win))

    # 4) everything else → SINGLE_PANEL_WINDOW, operation panel from keyword (default FIXED).
    #    NOTE: no branch to DOUBLE_HORIZONTAL/DOUBLE_VERTICAL — per FormX's name→type library no
    #    family name maps to them; '…-Double' units are single-panel windows carrying an operation
    #    (Window-Casement-Double → CASEMENT single, Window-Sliding-Double → SLIDER single). The
    #    compound doubles are produced only by a future adjacency-merge pass (deferred).
    return _single(win, _panel_from_keyword(blob), reason=f"single ({_panel_from_keyword(blob)})")
