# IFC Window Converter v2 — Algorithm (golden-template-swap)

The go-forward FormX method (CLAUDE.md §2a): **classify → instantiate the FormX golden template
→ inject params → swap**. Each baked `IfcWindow` is rebuilt as a clean parametric instance of one
of FormX's defined window types, sized from the window's own measured extents, authored straight
into the source file's schema + units. Everything that is not a window is preserved exactly.

This supersedes v1 (`../IFC Window Converter/`), which authored one neutral hollow-frame+pane for
*every* window regardless of type. v2 is **type-driven**: the classification picks the geometry.

---

## Step 0 — Inputs & grounding

FormX's window taxonomy is the PDF *"IFC Standardizer: Template Gallery categorizing"*:

| FormX type | Geometry | Panel subtypes |
|---|---|---|
| `SINGLE_PANEL_WINDOW` | lining + 1 pane | FIXED · CASEMENT · AWNING · SLIDER · DOUBLE_HUNG |
| `DOUBLE_HORIZONTAL_WINDOW` | lining + vertical mullion + L/R panes | per-panel |
| `DOUBLE_VERTICAL_WINDOW` | lining + horizontal transom + T/B panes | per-panel |
| `TRAPEZOID_WINDOW` | 4 mitred solid frame strips + inset pane (convex quad) | FIXED |

Grounding: the classifier is reconciled to **FormX's real name→type library**
(`classification_ground_truth.csv`, 853 labelled `IfcWindow` names → window_type + panel_type;
`classify_window.py` reproduces it **100%**, verified by `test_classification_csv.py`). What the
library establishes:
- **Only `SINGLE_PANEL_WINDOW` and `TRAPEZOID_WINDOW` are produced by name.** No Revit family name
  maps to `DOUBLE_HORIZONTAL`/`DOUBLE_VERTICAL` — even `Window-Casement-Double`/`Window-Sliding-Double`
  are single-panel windows carrying an *operation* panel. The compound doubles are produced only by a
  future adjacency-merge pass (deferred; no opening hosts >1 window in the ADUs). Their goldens remain.
- **Skylights ARE FormX windows** (not gated): `Skylight-Flat` → SINGLE/FIXED, `Skylight-Top-Hung` →
  SINGLE/AWNING. Rebuilt in the element's own measured local frame, so a roof-plane skylight lands
  correctly oriented.
- **DOUBLE_HUNG** is a `SINGLE_PANEL_WINDOW` panel subtype (two stacked sashes, horizontal transom).
- **Trapezoid** (`TRAPEZOID_WINDOW`) is **built** (2026-07-20) — the first non-rectangular golden;
  the converter recovers the instance's 4-corner silhouette and applies the shared trapezoid recipe.

## Step 1 — Classify (`classify_window.py`)

Pure, geometry-free. Reads the family/type **Name**. Ordered keyword rules (first match wins):

1. `trapezoid` → `TRAPEZOID_WINDOW` (FIXED), `shape='trapezoid'` → built from the measured 4-corner
   silhouette (converter gates only if the silhouette isn't a clean convex quad)
2. `skylight` → `SINGLE_PANEL_WINDOW` + (`flat`/`fixed` → FIXED, else AWNING). *Before* the `hung`
   rule, so `Skylight-Top-Hung` is an awning single, not a double-hung.
3. `hung` → `SINGLE_PANEL_WINDOW` + `DOUBLE_HUNG` (golden `SINGLE-DOUBLEHUNG`, split H)
4. `casement`/`awning`/`slider|sliding`/`fixed` → `SINGLE_PANEL_WINDOW` + that panel
5. no keyword → `SINGLE_PANEL_WINDOW` + **FIXED**

(No `double`→compound branch: per the library, `…-Double` names are single-panel windows — rule 4
picks their operation panel.)

Returns a recipe: `{gate, reason, formx_type, predef, split, part_type, golden, panels, pset_panel, name}`.

## Step 2 — Measure (the element's OWN local frame)

- Read the local-frame vertex cloud from the geom kernel (metres → ÷ unit scale = file units).
- bbox extents → **depth = thinnest axis** (through-wall). Of the two face axes, the one whose
  world direction is most vertical (largest |world-Z| from the placement matrix) = **height**;
  the other = **width**. This orients a mullion/transom correctly under any rotation.
- **Gates (geometric):** fill-ratio < 0.95 (convex-hull silhouette ÷ bounding rect ⇒ non-rect),
  no `Body` representation, or unreadable geometry (`GeometricSet`) → preserve original, flag.
  **Trapezoids skip the fill-ratio gate** (they're deliberately non-rect); instead `_trapezoid_corners`
  recovers the silhouette (convex hull → drop near-collinear vertices) and gates only if it isn't a
  clean convex quad. Corners are projected onto the **same `depth_dir × width_dir` basis** the builder
  authors in — a raw-axis projection would silently Y-mirror the slope (a trapezoid is asymmetric under
  Y-flip, and the bbox-drift check can't see it).

## Step 3 — Author geometry (`golden_geometry.py`, the SHARED recipe)

The same module that generates the reviewable golden IFCs (`generate_goldens.py`) authors the
in-place geometry, so a converted window is provably identical to its golden, scaled. Topologies:
- `split=None` → 4-bar lining + 1 centred pane
- `split='V'` → 4-bar lining + centred vertical mullion + L/R panes (DOUBLE_HORIZONTAL)
- `split='H'` → 4-bar lining + centred horizontal transom + T/B panes (DOUBLE_VERTICAL / double-hung)
- `shape='trapezoid'` (`build_trapezoid_items`) → a general **convex quad**: 4 mitred **solid**
  `IfcArbitraryClosedProfileDef` frame strips (one per edge, tiling the border between the outer quad
  and an inward-offset inner quad) + 1 inset solid pane. All SOLID profiles (no hollow → flush, the §6
  lesson). The golden `TRAPEZOID.ifc` is a canonical right-trapezoid (horizontal sill, tall left jamb,
  short right jamb, sloped head); a converted instance uses its own measured 4 corners.

Lining = **4 solid `IfcRectangleProfileDef` bars** (head + sill full-width, two jambs spanning the
inner height) of width `frame_thk` — **NOT** an `IfcRectangleHollowProfileDef`. Gaudi mis-renders the
hollow profile (it draws the ring's inner opening larger than authored, leaving a uniform pane↔frame
"space"; Blender/openIFC render it flush, and openIFC *skips* it entirely). A 3-window side-by-side
test (hollow = gap, 4 bars = flush) confirmed this in Gaudi — see CLAUDE.md §6. Panes/mullion/transom
= `IfcRectangleProfileDef`; all extruded along the measured depth axis, centred on the measured box,
so the rebuild lands exactly in the opening. `frame_thk`/`glaze_thk`/`bar_thk` are clamped so a small
instance still yields a valid frame + inset pane.

## Step 4 — Styles, params, swap

- **Surface styles** — harvest the original window's `IfcSurfaceStyle`s (bucket by transparency:
  glass = most transparent, frame = opaque), re-attach glass to panes and frame to lining+bars.
  Fallback default pair if the original carried none. (Derive-from-baked, not baked into goldens.)
- **FormX param apparatus**, all at the **occurrence level** (never a second `IfcWindowType` —
  these windows are already typed by Revit and `IfcRelDefinesByType` is `[0:1]`; we link via
  `IfcRelDefinesByProperties`, which is many-per-element):
  - `IfcWindowLiningProperties` + `IfcWindowPanelProperties` (parametric window detail), and
  - `Pset_WindowCommon` — the PDF contract: `OverallWidth/Height`, `Depth`, `RoughWidth/Height`,
    `PanelType` (or `PanelTypeLeft/Right` · `Top/Bottom`), `SplitWidth`/`SplitHeight`,
    `HandFlipped`, `FacingFlipped` (default False until a source signal exists).
- **Swap the Body only** — replace the `Body` `IfcShapeRepresentation` in place, matched by
  `.id()` (ifcopenshell returns fresh wrappers — `is` never matches, §6), dropping the stale 2D
  `FootPrint` (openIFC drops the Body of shared-footprint products, §6) while preserving `GlobalId`,
  `ObjectPlacement`, and the opening→fill→void→host chain + spatial containment.
  Old per-window rep is cleaned up (de-referenced from any presentation layer first; the shared
  `IfcRepresentationMap` is never touched).
- Canonical `Name` = the FormX type (+ trailing Revit id); `PredefinedType`/`PartitioningType`
  set where the schema supports them; `Description = "FormX-WIN2 parametric window"` for idempotency.

## Step 5 — Per-schema adapter (`schema_adapter.py`)

The single locus of IFC2X3 / IFC4 / IFC4X3 divergence (and the flagged place a per-schema
standardized procedure may later live): surface-style wrapping (`IfcPresentationStyleAssignment`
in 2X3 vs direct), `PredefinedType`/`PartitioningType` availability, property-set value types,
and `IfcWindowType` vs `IfcWindowStyle`. Every author-side helper degrades gracefully (skip + log,
never abort).

## Step 6 — verify() + tester

Built-in `verify()` re-opens src+out and asserts: non-window counts/GlobalIds/fill-void edges
unchanged; openings unmoved; rebuilt windows keep placement; face-plane world-bbox drift ≤ 20 mm;
every new item styled; `validate` errors ≤ source. The separate tester
(`test_window_converter_v2.py`) re-derives invariants independently and **manipulates** each
rebuilt window (kernel-free analytic bbox), with teeth (baked originals must fail) + pinned
baselines.

---

## Files

| File | Role |
|---|---|
| `generate_goldens.py` → `golden_templates/*.ifc` | Authors the 7 reviewable golden templates |
| `golden_geometry.py` | **Shared** parametric recipe (goldens + converter): `build_window_items` (orthogonal) + `build_trapezoid_items` (convex quad) |
| `classify_window.py` | Name → recipe |
| `schema_adapter.py` | Per-schema quirks |
| `IFC_window_converter_V2.py` | Main converter (`-WIN2`) + `verify()` |
| `test_window_converter_v2.py` | Automated manipulability tester |
| `classification_ground_truth.csv` + `test_classification_csv.py` | FormX's real name→type library + 100% regression harness |

## Results (all 4 real ADUs)

| Fixture | Schema | Windows | Rebuilt | Gated/Skipped |
|---|---|---|---|---|
| LEXFORD_OFFICE-C1 | IFC2X3 | 7 | 7 | 0 (trapezoid now built via TRAPEZOID.ifc) |
| SAN_JUAN_CYPRESS…-W1-L1 | IFC4X3 | 6 | 6 | 0 (skylight now rebuilds → awning single) |
| Sunflower_A | IFC2X3 | 5 | 4 | 1 bodiless "Square Opening" |
| Turnberry…-C1 | IFC4 | 8 | 8 (all single-panel; 2 named "…-Double") | 0 |

`verify()` ALL CHECKS PASSED on all 4 · 0 new validate errors · tester 4/4 teeth verified ·
CSV harness 100% (853 names).

## Open / deferred

- Adjacency-merge of two single windows into one compound DOUBLE (the only path to the DOUBLE_*
  types now; no fixture needs it; flag if seen).
- **Trapezoid golden — DONE (2026-07-20).** `TRAPEZOID.ifc` + `build_trapezoid_items`; LEXFORD's rake
  trapezoid rebuilds (0.0 mm drift, round-trip corners 0.00000). Remaining: Gaudi review of the first
  arbitrary-profile golden; only handles a convex QUAD (a 3-corner triangle or >4-corner shape gates).
- Skylight golden refinement (currently the single-panel template in the skylight's own frame).
- `HandFlipped`/`FacingFlipped` derivation from a real source signal (default False today).
- Per-schema instantiation may want divergent procedures (`schema_adapter` is the locus).
