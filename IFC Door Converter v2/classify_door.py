"""
classify_door.py — map a baked IfcDoor to a FormX door type + build recipe.

Pure and (almost) geometry-free: it reads the family/type **Name** (Revit names look like
``Door-Interior-Double-Full Glass-Wood:84" x 96":2205482``) and resolves it to one of the 16 FormX
door types in ``door_types.py``. The converter applies the *geometric* gates (fill-ratio,
unreadable / bodiless geometry) separately; here we handle the name-driven type mapping + the
glazed/folding modifiers, plus a **name gate** for un-templatable overhead / garage / rolling doors
(no FormX overhead type → preserve + flag, like the trapezoid window).

Rules implement the PDF "IFC Standardizer: Template Gallery categorizing" DOORS section, tuned +
validated against FormX's real name→type library (``classification_ground_truth.csv``, 572 labelled
IfcDoor names). In priority order (more specific first):
    OPENING · POCKET · BARN(±SINGLE) · BIFOLD(four_fold→glass / interior|2-panel→2-panel /
    folding→glass) · NANAWALL/HSW → SLIDING · INTERIOR+DOUBLE · INTERIOR+SINGLE · SINGLE+FLUSH ·
    DOUBLE+EXTERIOR · SHOWER · SLIDE+SWING · SLIDING/SLIDER/BYPASS/PATIO · DOUBLE · → default SINGLE.

Key CSV-driven ordering: the INTERIOR rules run BEFORE the bare SINGLE+FLUSH rule, so
``Door-Interior-Single-Flush_Panel-Wood`` classifies as DOOR_INTERIOR_SINGLE (not DOOR_SINGLE_FLUSH)
— only a bare ``Single-Flush`` (no "interior") is a flush slab.

DEFERRED (PDF, needs geometry): "two doors side-by-side sharing one opening's bbox →
DOOR_BIFOLDING_SWING_COMBO" is an adjacency rule the name alone can't decide — left for a future
adjacency pass (no such pair occurs in the grounding ADUs). The barn / slide-and-swing / combo types
have goldens but no labelled name in the library yet — reachable only by explicit naming.

Returns a recipe dict consumed by the converter:
  { gate, reason, formx_type, golden, recipe(geometry knobs), operation, user_op,
    panel_props:[(PanelPosition, PanelOperation)], folding, glazed, name }
"""
import door_types


def _norm(s):
    return (s or "").lower().replace("-", " ").replace("_", " ")


# Glazing descriptors that contain the words 'single'/'double' but mean GLAZING, not leaf count
# (e.g. "double glazed", "single pane"). Scrubbed before the leaf-count rules so they don't flip
# a door's panel count. (A real "double door … full glass" keeps its 'double' — only the glazing
# phrase is removed.)
_GLAZE_DESC = ("single glaz", "double glaz", "triple glaz",
               "single pane", "double pane", "triple pane",
               "single lite", "double lite", "single glazing", "double glazing")

# Keywords that imply an actual leaf — if present, a stray "opening" in the name is NOT a cased
# opening (e.g. "Sliding_Glass_Opening_Wall" is a sliding door, not DOOR_OPENING).
_LEAF_KW = ("swing", "flush", "sliding", "slider", "pocket", "barn", "bifold", "bi fold",
            "fold", "french", "panel", "hinged", "slide", "patio", "bypass", "nanawall")

# Sliding glass-wall SYSTEMS that carry no plain "sliding/slider" keyword in their family name.
# NanaWall / HSW ("horizontal sliding wall") folding-sliding glass walls → DOOR_SLIDING per the
# FormX library (e.g. "Door-NanaWall-HSW60_Concept_A"). 'hsw' is matched only when followed by a
# model number (hsw60/hsw75/…) so a stray 3-char "HSW" token in an unrelated door name can't force
# a glazed sliding wall (audit footgun).
_SLIDING_SYSTEM = ("nanawall",)

# Un-templatable overhead / garage / rolling doors: no FormX overhead type exists, so gate them
# (preserve + flag) rather than rebuild a giant hinged swing slab — the project's §2b.9/§6
# gate-and-preserve rule (same disposition as the trapezoid window). BLANK/unassigned in the library.
_GATE_KW = ("garage", "overhead", "sectional", "rolling", "roll up", "rollup")


def _is_sliding_system(blob):
    return any(k in blob for k in _SLIDING_SYSTEM) or any(f"hsw{d}" in blob for d in "0123456789")


def _name_blob(door, dt):
    parts = [getattr(door, "Name", None), getattr(door, "ObjectType", None),
             getattr(dt, "Name", None) if dt else None]
    return _norm(" ".join(p for p in parts if p))


def _trailing_id(name):
    """Revit names end in ':<elementid>' — keep it as a stable handle (matches v1 / windows)."""
    if name and ":" in name:
        tail = name.rsplit(":", 1)[-1].strip()
        if tail:
            return tail
    return None


def _pick_type(blob):
    """Return (formx_type, reason) for the (glazing-scrubbed) normalized name blob, in PDF priority
    order."""
    has = lambda *kw: all(k in blob for k in kw)
    any_ = lambda *kw: any(k in blob for k in kw)

    # DOOR_OPENING only when there is no leaf-implying word — a stray "opening" in a leafed door's
    # name (e.g. "Self-Opening-Automatic-Single", "Sliding_Glass_Opening") must not collapse it to a
    # leafless cased opening. "single"/"double" imply a leaf count, so they bar OPENING too.
    if "opening" in blob and not any_(*_LEAF_KW, "single", "double"):
        return "DOOR_OPENING", "name: opening"
    if "pocket" in blob:                               return "DOOR_POCKET", "name: pocket"
    if "barn" in blob:
        return ("DOOR_SINGLE_BARN", "name: barn+single") if "single" in blob \
               else ("DOOR_BARN", "name: barn")
    # bi-fold / folding family. CSV ground truth:
    #   four_fold / 4-panel                         → DOOR_BIFOLDING_GLASS   (e.g. real 'four_fold')
    #   interior / 2-panel / 2-wide bifold           → DOOR_INTERIOR_BIFOLDING_2_PANEL
    #   generic exterior "folding" (e.g. Kolbe Ultra Folding_Door) → DOOR_BIFOLDING_GLASS
    if any_("bifold", "bi fold", "bifolding", "four fold", "fourfold") or ("fold" in blob):
        if any_("four fold", "fourfold", "4 panel", "4 fold"):
            return "DOOR_BIFOLDING_GLASS", "name: four-fold (4-panel bifold, glazed)"
        if "interior" in blob or any_("2 panel", "2 wide", "2wide"):
            return "DOOR_INTERIOR_BIFOLDING_2_PANEL", "name: interior bifold (2-panel)"
        if "folding" in blob:
            return "DOOR_BIFOLDING_GLASS", "name: folding glass door"
        return "DOOR_INTERIOR_BIFOLDING_2_PANEL", "name: bifold (2-panel default)"
    # NanaWall / HSW folding-sliding glass wall systems → sliding (no plain 'sliding' keyword).
    if _is_sliding_system(blob):                       return "DOOR_SLIDING", "name: nanawall/hsw sliding wall"
    # INTERIOR rules BEFORE the bare SINGLE+FLUSH rule: 'Door-Interior-Single-Flush_Panel-Wood' is
    # an interior single, not a flush slab (CSV). Only a bare 'Single-Flush' (no 'interior') is flush.
    if has("interior", "double"):                      return "DOOR_INTERIOR_DOUBLE", "name: interior+double"
    if has("interior", "single"):                      return "DOOR_INTERIOR_SINGLE", "name: interior+single"
    if has("single", "flush"):                         return "DOOR_SINGLE_FLUSH", "name: single+flush"
    if has("double", "exterior"):                      return "DOOR_DOUBLE", "name: double+exterior"
    if "shower" in blob:                               return "DOOR_SHOWER", "name: shower"
    if has("slide", "swing") or has("sliding", "swing"):
        return "DOOR_SLIDE_AND_SWING", "name: slide+swing"
    if any_("sliding", "slider", "bypass"):            return "DOOR_SLIDING", "name: sliding"
    if "double" in blob and "single" not in blob:      return "DOOR_DOUBLE", "name: double"
    return "DOOR_SINGLE", "default: single"


def classify(door, dt=None):
    """Return the build recipe for one door (see module docstring)."""
    blob = _name_blob(door, dt)
    # Gate un-templatable overhead / garage / rolling doors (no FormX overhead type): preserve +
    # flag, exactly like the trapezoid-window gate. These are BLANK (unassigned) in FormX's library;
    # rebuilding them as a hinged swing slab would corrupt the export (a ~16 ft giant swing leaf).
    if any(k in blob for k in _GATE_KW):
        eid = _trailing_id(getattr(door, "Name", None))
        return dict(gate=True, formx_type="(gated: overhead/garage)",
                    reason="overhead/garage/sectional door — no FormX overhead type yet (preserved + flagged)",
                    name=f"(gated):{eid}" if eid else "(gated)")
    # glazed modifier read from the RAW blob; then scrub glazing descriptors so "double glazed" /
    # "single pane" don't drive the leaf-count rules in _pick_type.
    glazed_name = ("glass" in blob) or ("glazed" in blob) or ("glazing" in blob)
    type_blob = blob
    for g in _GLAZE_DESC:
        type_blob = type_blob.replace(g, " ")
    formx_type, reason = _pick_type(type_blob)
    td = door_types.TYPES[formx_type]

    # glazed = the type's intrinsic default OR an explicit glazing keyword in the name.
    glazed = bool(td["recipe"].get("glazed")) or glazed_name
    recipe = dict(td["recipe"])            # copy so we can override glazed per instance
    recipe["glazed"] = glazed

    eid = _trailing_id(getattr(door, "Name", None))
    name = f"{formx_type}:{eid}" if eid else formx_type

    return dict(
        gate=False, reason=reason,
        formx_type=formx_type, golden=td["filename"],
        recipe=recipe, operation=td["operation"], user_op=td["user_op"],
        panel_props=td["panel_positions"], folding=bool(td["folding"]),
        glazed=glazed, name=name,
    )
