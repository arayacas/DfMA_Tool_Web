# IFC → BIM Ontology · Steel Structure Analyser

A small web platform that ingests an IFC model, decides whether it contains
light-gauge steel framing, classifies the members into the corrected
`BIM_Ontology` taxonomy, detects connections geometrically, and emits a
reasoner-consistent Turtle ontology.

## Run

```bash
pip install -r requirements.txt
python app.py
# open http://127.0.0.1:5000
```

Upload an `.ifc` file (a sample is in `samples/sample_steel_panel.ifc`). A
non-steel model is in `samples/sample_concrete.ifc` to see the negative path.

## What it does

```
IFC  ──►  parse (ifcopenshell)
     ──►  steel detection      materials matching steel/cold-formed + taxonomy fit
     ──►  element extraction    placement origin, profile dims, quantities, storey, material
     ──►  classification        Stud · Track · Joist · Nogging · Fastener  (CLASS_RULES table)
     ──►  connection detection  axis-aligned bounding-box overlap / gap  (GAP_TOL)
     ──►  ontology emission     TTL on top of tbox.ttl
```

The generated ABox uses the **corrected** ontology structure:

- geometry lives on a reified `Geometric_Information` node (`hasGeometricInformation`),
  identity/locating data on a `Project_information` node (`hasProjectInformation`) —
  so elements are never mis-typed as `Geometric_Information`;
- `connectsElement` (Connection → element) with its inverse `hasIntersection`;
- a connection is typed `Crossing` when it satisfies the ontology's SWRL rule
  (zero gap + positive Z-overlap), materialised at emit time.

`tbox.ttl` is the schema only (classes, properties, disjointness, the SWRL rule).
Every generated file has been checked **CONSISTENT** under HermiT with no
unsatisfiable classes and zero element→`Geometric_Information` mis-typings.

## Files

| file | role |
|------|------|
| `app.py` | Flask server: `GET /`, `POST /analyse` |
| `engine.py` | parsing, classification, connection detection, TTL emission |
| `templates/index.html` | single-page UI (upload, verdict, tables, download) |
| `tbox.ttl` | ontology schema (TBox + disjointness + SWRL) |
| `make_test_ifc.py` | regenerates the steel sample |
| `samples/` | example IFC inputs |

## Connection-type classification

Each detected connection is typed into one of the ontology's `Connection`
sub-classes from the members' axis vectors, endpoints, and contact point. θ is the
acute angle between the two member axes; "ends at" means the contact falls within
one cross-section of a member's endpoint (the member terminates at the joint)
rather than along its span. Contact is the midpoint of the segment-to-segment
closest approach, not a bounding-box centroid.

| type | rule |
|------|------|
| **Lateral** | θ ≤ 10° (axes parallel / side-by-side) |
| **Crossing** | neither member ends at the contact (both run through) |
| **Perpendicular** | a member ends at the contact and θ within 7° of 90° (T-junction) |
| **Angled** | a member ends at the contact and θ is a non-orthogonal skew angle |
| **Double_Angled** | two `Angled` connections whose contacts coincide within 3 mm (three members meeting at one location, regardless of a shared member) — both are retyped |
| `Connection` | axes unavailable, or a `Fastener` is involved (fastenings are not member-to-member joints) |

Thresholds (`PARALLEL_TOL`, `PERP_TOL`, `COLOCATE_TOL`, plus `GAP_TOL`) are
constants at the top of the connection section in `engine.py`. The five
sub-types are mutually disjoint in the ontology, so every connection carries
exactly one; generated files re-check **CONSISTENT** under HermiT.

These types are assigned by the geometric classifier in the engine, not by an
in-ontology SWRL rule — the angle-and-topology logic isn't expressible with SWRL
built-ins, so the earlier placeholder `Crossing` rule has been dropped.

## Scope and assumptions

- **Real Revit exports** often give members a tessellated B-rep body
  (`IfcFacetedBrep`) with no parametric profile, so axes/endpoints are read from
  the member's **`Axis` centreline polyline** (the most reliable source), and
  cross-section size is recovered from the Revit MF profile code in the name
  (e.g. `C10251-15` -> 102x51x1.5) when no parametric profile is attached.
  Extrusion bodies and a placement-Z fallback are used when neither is present.
- **Non-structural families** (service holes, openings, voids, annotation) are
  excluded by name so they don't generate phantom members/joints.
- **Connections are split** into member-to-member *structural joints* (which
  carry the geometric type) and *fastenings* (anything touching a `Fastener` such
  as bolts or angle connectors), so a wall with many bolts doesn't bury the real
  joints. The UI filters between them.
- Flat strap bracing that runs across studs is correctly typed **Crossing** (both
  members continue through the contact); that is expected, not an error.

- **Taxonomy is light-gauge / cold-formed framing**, because that is what the
  ontology models. Hot-rolled structural steel (generic `IfcBeam`/`IfcColumn`
  sections) is parsed and reported but falls through to `Structural_element`
  unless a `CLASS_RULES` entry is added.
- **Geometry is analytic**, from `IfcLocalPlacement` origin + profile/quantity
  dimensions (no OpenCASCADE shape compilation). This is fast and dependency-light
  but approximates each member as an axis-aligned box centred on its placement
  point; for skewed members or models without parametric profiles, connection
  geometry is coarser. Swapping `_bbox` for `ifcopenshell.geom` world bounding
  boxes is the upgrade path if you need exact contact geometry.
- Steel detection is a heuristic: explicit steel material **or** ≥2 members and
  ≥40% of members fitting the framing taxonomy. Tune in `engine.analyse`.

## Extending the classifier

Edit the `CLASS_RULES` table in `engine.py` — ordered `(class, ifc_types, name_regex)`,
first match wins. Add hot-rolled mappings, vendor profile codes, or new ontology
classes there without touching the rest of the pipeline.
