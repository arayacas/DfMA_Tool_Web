"""
IFC -> BIM_Ontology mapping engine.

Pipeline:
  1. open IFC with ifcopenshell
  2. steel-structure detection (materials + element-type taxonomy fit)
  3. element extraction (placement, profile dims, project info)
  4. classification into ontology classes (Stud/Track/Joist/Nogging/Fastener)
  5. connection detection via axis-aligned bounding-box overlap
  6. emit structured JSON + a TTL conformant to the corrected BIM_Ontology
     (reified Geometric_Information / Project_information nodes, connectsElement,
     hasIntersection, and rule-materialised Crossing typing)

Geometry is derived analytically from IfcLocalPlacement + profile/quantity
dimensions, so no OpenCASCADE shape compilation is required and the engine runs
on any IFC2X3/IFC4 file that carries placements. Classification rules live in
CLASS_RULES (single editable table) so the taxonomy is easy to extend.
"""
from __future__ import annotations
import os, re, math, datetime, json, hashlib
from pathlib import Path
import ifcopenshell
import rdflib
from rdflib import Graph, Namespace, Literal, URIRef, RDF, RDFS, OWL, XSD
from rdflib.collection import Collection
from rdflib import BNode

NS = Namespace("http://www.semanticweb.org/mmari/ontologies/2026/0/BIM_Ontology#")
TBOX = Path(__file__).parent / "tbox.ttl"

# ---- steel material signals ------------------------------------------------
STEEL_PAT = re.compile(
    r"steel|metal|galv|cold[\s\-]?form|cold[\s\-]?roll|"
    r"\bs235\b|\bs275\b|\bs355\b|\bg550\b|\bg350\b|gauge",
    re.I,
)

# ---- classification table (ordered; first hit wins) ------------------------
# Each rule: (ontology_class, ifc_type_set_or_None, name_regex_or_None)
CLASS_RULES = [
    ("Fastener",  {"IfcMechanicalFastener", "IfcFastener", "IfcDiscreteAccessory"}, None),
    ("Fastener",  None, r"connector|fastener|bracket|clip|gusset|screw|bolt|rivet|anchor"),
    # --- SSMA / North-American cold-formed designators (digits-first):
    #     <web>S<flange>-<mil> = stud, ...T... = track, ...U... = cold-rolled channel.
    #     NOTE: U (cold-rolled channel) is mapped to Nogging (bridging/blocking);
    #     revise if this file uses U-channel as a track/runner instead.
    ("Track",     None, r"\b\d{2,4}[Tt]\d{2,3}-\d{2,3}\b"),
    ("Stud",      None, r"\b\d{2,4}[Ss]\d{2,3}-\d{2,3}\b"),
    ("Nogging",   None, r"\b\d{2,4}[Uu]\d{2,3}-\d{2,3}\b"),
    ("Track",     None, r"\btrack\b|\bu[\-_ ]?section\b|\bu1\d{3}\b|runner"),
    ("Nogging",   None, r"nogg|nogging|noggin|blocking|dwang|bridging"),
    ("Strap",    None, r"\bstrap\b|\bbrace\b|\bbracing\b"),
    ("Stud",      None, r"\bstud\b"),                # 'Stud-Joist' -> Stud (matches source data)
    ("Joist",     None, r"\bjoist\b|\brafter\b"),
    ("Stud",      None, r"\bc[\-_ ]?section\b|\bc1\d{3}\b"),
]
# IFC types considered candidate structural members at all
MEMBER_TYPES = {
    "IfcMember", "IfcBeam", "IfcColumn", "IfcPlate", "IfcMemberStandardCase",
    "IfcBeamStandardCase", "IfcColumnStandardCase", "IfcMechanicalFastener",
    "IfcFastener", "IfcDiscreteAccessory", "IfcBuildingElementProxy",
}

# Fallback panel entities for IFC files that do not contain explicit
# IfcElementAssembly panel objects.
BUILDING_ELEMENT_TYPES = {
    "IfcWall",
    "IfcWallStandardCase",
    "IfcSlab",
    "IfcRoof",
}

# In Research_CaseStudy2.ifc, the 91 prefabricated panels are stored as
# IfcElementAssembly objects. Their columns and beams are connected to them
# through IfcRelAggregates.
PRIMARY_PANEL_TYPE = "IfcElementAssembly"

GAP_TOL = 10.0          # mm: max bbox gap to count as a connection
# families that are not physical structural members (voids, annotation, holes)
EXCLUDE_NAME = re.compile(r"service\s*hole|opening|\bvoid\b|\bhole\b|punch(?:ing)?|"
                          r"annotation|service\s*penetration", re.I)
PARALLEL_TOL = 10.0     # deg: axes within this of 0/180 are 'parallel'
PERP_TOL = 7.0          # deg: axes within this of 90 are a 'right angle'
COLOCATE_TOL = 3.0      # mm: two contact points closer than this are co-located
# Number of decimal places used when comparing panel geometry.
# Lower values tolerate small numerical differences from the IFC export.
PANEL_SIGNATURE_DP = 2

ALLOWED_CONNECTION_PAIRS = {
    frozenset(("Stud", "Track")),
    frozenset(("Stud", "Nogging")),
    frozenset(("Stud", "Joist")),
    frozenset(("Joist", "Track")),
    frozenset(("Strap", "Stud")),
    frozenset(("Strap", "Track")),
    frozenset(("Strap", "Joist")),
    frozenset(("Strap", "Nogging")),
}

def _clamp01(v):
    return 0.0 if v < 0 else (1.0 if v > 1 else v)


def _segment_contact(ei, ej):
    """Closest-approach contact point between the two member segments (midpoint
    of the closest points) and the clear gap. Returns (point_xyz|None, gap|None);
    None when a segment is unavailable (fall back to the bbox centroid)."""
    import numpy as np
    if not (ei.get("p0") and ei.get("p1") and ej.get("p0") and ej.get("p1")):
        return None, None
    P1 = np.array(ei["p0"]); Q1 = np.array(ei["p1"])
    P2 = np.array(ej["p0"]); Q2 = np.array(ej["p1"])
    d1 = Q1 - P1; d2 = Q2 - P2; r = P1 - P2
    a = float(d1.dot(d1)); e = float(d2.dot(d2)); ff = float(d2.dot(r)); eps = 1e-9
    if a < eps and e < eps:
        s = t = 0.0
    elif a < eps:
        s = 0.0; t = _clamp01(ff / e)
    else:
        c = float(d1.dot(r))
        if e < eps:
            t = 0.0; s = _clamp01(-c / a)
        else:
            b = float(d1.dot(d2)); denom = a * e - b * b
            s = _clamp01((b * ff - c * e) / denom) if denom > eps else 0.0
            t = (b * s + ff) / e
            if t < 0:
                t = 0.0; s = _clamp01(-c / a)
            elif t > 1:
                t = 1.0; s = _clamp01((b - c) / a)
    c1 = P1 + d1 * s; c2 = P2 + d2 * t
    r_i = 0.5 * max(ei.get("width") or 0.0, ei.get("depth") or 0.0, 0.0)
    r_j = 0.5 * max(ej.get("width") or 0.0, ej.get("depth") or 0.0, 0.0)
    gap = max(0.0, float(np.linalg.norm(c1 - c2)) - r_i - r_j)
    return ((c1 + c2) / 2.0).tolist(), gap


def _angle_deg(a, b):
    """Acute angle (0..90 deg) between two axis vectors; None if unavailable."""
    import numpy as np
    if not a or not b:
        return None
    va, vb = np.array(a), np.array(b)
    na, nb = np.linalg.norm(va), np.linalg.norm(vb)
    if na == 0 or nb == 0:
        return None
    c = abs(float(np.dot(va, vb)) / (na * nb))
    c = max(0.0, min(1.0, c))
    return math.degrees(math.acos(c))


def _ends_at(el, P):
    """True if contact point P falls near an endpoint of the member (the member
    terminates at the joint) rather than along its span."""
    import numpy as np
    p0, p1 = el.get("p0"), el.get("p1")
    if not p0 or not p1:
        return False
    a = np.array(p0); b = np.array(p1); p = np.array(P)
    L = float(np.linalg.norm(b - a))
    if L < 1e-6:
        return True
    t = float(np.dot(p - a, (b - a) / L))          # param along axis, 0..L
    end_tol = max(el.get("depth") or 0.0, el.get("width") or 0.0, 10.0)
    return t <= end_tol or t >= L - end_tol


def _classify_connection(ei, ej, P, gap):
    """Return one of Perpendicular / Crossing / Angled / Lateral, or 'Connection'
    when axes are unavailable or a fastener is involved (the geometric joint
    taxonomy describes member-to-member junctions, not fastenings)."""
    if ei["cls"] == "Fastener" or ej["cls"] == "Fastener":
        return "Connection"
    theta = _angle_deg(ei.get("axis"), ej.get("axis"))
    if theta is None:
        return "Connection"
    if theta <= PARALLEL_TOL:
        return "Lateral"
    end_i = _ends_at(ei, P)
    end_j = _ends_at(ej, P)
    if not end_i and not end_j:
        return "Crossing"                          # both members run through
    if abs(theta - 90.0) <= PERP_TOL:
        return "Perpendicular"                     # T-junction at right angle
    return "Angled"                                # T/Y junction at a skew angle


def _local(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", s)

def _normalize_ontology_name(value):
    """ Normalize ontology labels and local names so names such as:
        Double_Angled
        Double Angled
        double-angled
        can be compared consistently.  """
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _ontology_entity_name(g, entity):
    """
    Return the rdfs:label of an ontology entity.

    If the entity has no label, use the final part of its IRI.
    """
    label = g.value(entity, RDFS.label)

    if label is not None:
        return str(label)

    if isinstance(entity, URIRef):
        iri = str(entity)
        return re.split(r"[/#]", iri)[-1]

    return str(entity)


def _build_ontology_name_index(g):
    """
    Create an index:

        normalized label/local name -> ontology URI

    This is necessary because WebProtege may use opaque IRIs such as:
        http://webprotege.stanford.edu/RC...
    while the readable class name is stored in rdfs:label.
    """
    index = {}
    entities = set()

    for s, p, o in g:
        if isinstance(s, URIRef):
            entities.add(s)

        if isinstance(p, URIRef):
            entities.add(p)

        if isinstance(o, URIRef):
            entities.add(o)

    for entity in entities:
        names = []

        for label in g.objects(entity, RDFS.label):
            names.append(str(label))

        iri_local_name = re.split(r"[/#]", str(entity))[-1]
        names.append(iri_local_name)

        for name in names:
            normalized = _normalize_ontology_name(name)

            if normalized:
                index.setdefault(normalized, entity)

    return index


def _restriction_nodes(g, class_uri):
    """
    Return OWL restriction nodes attached to a class.

    Supports restrictions represented through:
      - rdfs:subClassOf
      - owl:equivalentClass
      - owl:intersectionOf
    """
    for relation in (RDFS.subClassOf, OWL.equivalentClass):
        for node in g.objects(class_uri, relation):
            yield node

            intersection = g.value(node, OWL.intersectionOf)

            if intersection is not None:
                try:
                    for item in Collection(g, intersection):
                        yield item
                except Exception:
                    pass


def _relation_targets(g, class_uri, property_uri):
    """
    Read the ontology classes connected through one object property.

    Supports both:

        Class requiresOperation Operation

    and standard OWL restrictions such as:

        Class SubClassOf
            requiresOperation some Operation
    """
    targets = []

    # Direct triple, if the ontology serializer uses one
    for target in g.objects(class_uri, property_uri):
        if isinstance(target, URIRef):
            targets.append(target)

    # OWL restrictions
    for node in _restriction_nodes(g, class_uri):
        if g.value(node, OWL.onProperty) != property_uri:
            continue

        for restriction_type in (
            OWL.someValuesFrom,
            OWL.allValuesFrom,
            OWL.hasValue,
        ):
            for target in g.objects(node, restriction_type):
                if isinstance(target, URIRef):
                    targets.append(target)

    # Remove duplicate URIs while preserving order
    return list(dict.fromkeys(targets))


def load_ppr_rules():
    """
    Read Product-Process-Resource mappings from tbox.ttl.

    Returns:

        {
            "Perpendicular": {
                "process": ["Fastening"],
                "resource": ["Screw_gun"]
            }
        }
    """
    g = Graph()
    g.parse(str(TBOX), format="turtle")

    name_index = _build_ontology_name_index(g)

    requires_operation = name_index.get(
        _normalize_ontology_name("requiresOperation")
    )

    requires_resource = name_index.get(
        _normalize_ontology_name("requiresResource")
    )

    if requires_operation is None:
        raise ValueError(
            "The object property 'requiresOperation' was not found "
            "in tbox.ttl. Verify its rdfs:label."
        )

    if requires_resource is None:
        raise ValueError(
            "The object property 'requiresResource' was not found "
            "in tbox.ttl. Verify its rdfs:label."
        )

    connection_types = [
        "Angled",
        "Crossing",
        "Double_Angled",
        "Lateral",
        "Perpendicular",
    ]

    rules = {}

    for connection_type in connection_types:
        connection_uri = name_index.get(
            _normalize_ontology_name(connection_type)
        )

        if connection_uri is None:
            rules[connection_type] = {
                "process": [],
                "resource": [],
            }
            continue

        operation_uris = _relation_targets(
            g,
            connection_uri,
            requires_operation
        )

        operations = []
        resources = []

        for operation_uri in operation_uris:
            operation_name = _ontology_entity_name(
                g,
                operation_uri
            )

            operations.append(operation_name)

            resource_uris = _relation_targets(
                g,
                operation_uri,
                requires_resource
            )

            for resource_uri in resource_uris:
                resources.append(
                    _ontology_entity_name(g, resource_uri)
                )

        rules[connection_type] = {
            "process": list(dict.fromkeys(operations)),
            "resource": list(dict.fromkeys(resources)),
        }

    return rules


# --------------------------------------------------------------------------- #
# IFC reading helpers
# --------------------------------------------------------------------------- #
def _placement_point(elem):
    """World XYZ of the element's local placement origin (mm)."""
    m = _matrix(elem)
    if m is None:
        return None
    return float(m[0][3]), float(m[1][3]), float(m[2][3])


def _matrix(elem):
    try:
        return ifcopenshell.util.placement.get_local_placement(elem.ObjectPlacement)
    except Exception:
        return None


def _dir(d):
    import numpy as np
    v = np.array(d.DirectionRatios, dtype=float)
    n = np.linalg.norm(v)
    return v / n if n else v


def _a2p_rot(p):
    """3x3 rotation (cols x,y,z) of an IfcAxis2Placement3D."""
    import numpy as np
    z = _dir(p.Axis) if getattr(p, "Axis", None) else np.array([0.0, 0, 1])
    x = _dir(p.RefDirection) if getattr(p, "RefDirection", None) else np.array([1.0, 0, 0])
    x = x - np.dot(x, z) * z
    nx = np.linalg.norm(x)
    x = x / nx if nx else np.array([1.0, 0, 0])
    return np.column_stack([x, np.cross(z, x), z])


def _extrusion(elem):
    """(world_axis_unit, depth, base_point_world) from the first extruded-area
    solid body, transformed by the object placement; None if not found."""
    import numpy as np
    M = _matrix(elem)
    rep = getattr(elem, "Representation", None)
    if M is None or not rep:
        return None
    for r in rep.Representations or []:
        for item in r.Items or []:
            it = item
            if it.is_a("IfcMappedItem"):
                items = it.MappingSource.MappedRepresentation.Items
                it = items[0] if items else None
            if it is not None and it.is_a("IfcExtrudedAreaSolid"):
                d_local = _dir(it.ExtrudedDirection)
                base_local = np.zeros(3)
                if it.Position is not None:
                    d_local = _a2p_rot(it.Position).dot(d_local)
                    base_local = np.array(it.Position.Location.Coordinates, dtype=float)
                R, t = M[:3, :3], M[:3, 3]
                d_world = R.dot(d_local)
                nrm = np.linalg.norm(d_world)
                if nrm:
                    d_world = d_world / nrm
                return d_world, float(it.Depth), R.dot(base_local) + t
    return None


def _axis_from_axis_rep(elem):
    """Endpoints from an 'Axis' representation (IfcPolyline centreline), the most
    reliable source for Revit beams. Points (often 2D) are padded to 3D and
    transformed by the object placement. Returns (axis, p0, p1) or None."""
    import numpy as np
    M = _matrix(elem)
    rep = getattr(elem, "Representation", None)
    if M is None or not rep:
        return None
    for r in rep.Representations or []:
        if r.RepresentationIdentifier != "Axis":
            continue
        for it in r.Items or []:
            if it.is_a("IfcPolyline") and it.Points and len(it.Points) >= 2:
                def w(p):
                    c = list(p.Coordinates)
                    if len(c) == 2:
                        c = [c[0], c[1], 0.0]
                    return (M @ np.array([c[0], c[1], c[2], 1.0]))[:3]
                p0 = w(it.Points[0]); p1 = w(it.Points[-1])
                d = p1 - p0; n = np.linalg.norm(d)
                if n < 1e-6:
                    continue
                return (d / n).tolist(), p0.tolist(), p1.tolist()
    return None


_PROFILE_CODE = re.compile(r"\b([CUZLT])(\d{3})(\d{2})-(\d{1,2})\b")            # metric, letter-first (C10251-15)
_SSMA_CODE    = re.compile(r"\b(\d{2,4})([STUFLstufl])(\d{2,3})-(\d{2,3})\b")   # imperial, digits-first (600S200-54)


def _dims_from_name(name, native_per_mm=1.0, native_per_inch=25.4):
    """Recover (width, depth, thickness) from a section designator embedded in the
    element name, used only when no parametric profile is attached. Two naming
    conventions are supported:

      * metric, letter-first        'C10251-15'  = C 102 x 51 x 1.5 mm
      * SSMA imperial, digits-first '600S200-54' = 6.00" web x 2.00" flange, 54 mil

    Values are returned in the model's native length unit (via native_per_mm /
    native_per_inch) so they stay consistent with the placement coordinates.
    Returns {} if the name matches neither convention."""
    if not name:
        return {}
    m = _PROFILE_CODE.search(name)
    if m:
        depth_mm = float(m.group(2))
        width_mm = float(m.group(3))
        thick_mm = float(m.group(4)) / 10.0
        return {"depth": depth_mm * native_per_mm,
                "width": width_mm * native_per_mm,
                "thickness": thick_mm * native_per_mm}
    s = _SSMA_CODE.search(name)
    if s:
        depth_in = int(s.group(1)) / 100.0      # web depth, units of 1/100 in
        width_in = int(s.group(3)) / 100.0      # flange width, units of 1/100 in
        thick_in = int(s.group(4)) / 1000.0     # design thickness, mil (1/1000 in)
        return {"depth": depth_in * native_per_inch,
                "width": width_in * native_per_inch,
                "thickness": thick_in * native_per_inch}
    return {}


def _length_native_factors(model):
    """(native_per_mm, native_per_inch): factors converting a length expressed in
    mm or in inches into the model's own length unit, so name-derived section
    dimensions match the scale of the placement coordinates."""
    name = None
    try:
        proj = model.by_type("IfcProject")[0]
        for u in proj.UnitsInContext.Units:
            if getattr(u, "UnitType", None) != "LENGTHUNIT":
                continue
            if u.is_a("IfcConversionBasedUnit"):
                name = (u.Name or "").lower()
            elif u.is_a("IfcSIUnit"):
                name = ((u.Prefix or "") + (u.Name or "")).lower()
    except Exception:
        name = None
    if name and ("inch" in name or name == "in"):
        return 1.0 / 25.4, 1.0                  # native unit = inch
    if name and ("foot" in name or "feet" in name):
        return 1.0 / 304.8, 1.0 / 12.0          # native unit = foot
    if name and name.startswith("milli"):
        return 1.0, 25.4                        # native unit = mm
    if name in ("metre", "meter"):
        return 1.0 / 1000.0, 0.0254             # native unit = m
    if name and name.startswith("centi"):
        return 0.1, 2.54
    return 1.0, 25.4                            # default: assume mm-native


def _geom_bbox_endpoints(elem):
    """Axis, endpoints (world), length, width and depth derived from the raw
    representation bounding box. Fallback for members with no parametric profile,
    no recognised section code in the name, and no extrusion/axis body (e.g.
    faceted IfcFaceBasedSurfaceModel meshes). The member length is assumed to run
    along the longest local extent. Returns None if no points are found."""
    import numpy as np
    M = _matrix(elem)
    rep = getattr(elem, "Representation", None)
    if M is None or not rep:
        return None
    pts = []
    seen = set()

    def walk(inst):
        try:
            iid = inst.id()
        except Exception:
            iid = None
        if iid is not None:
            if iid in seen:
                return
            seen.add(iid)
        if inst.is_a("IfcCartesianPoint"):
            c = list(inst.Coordinates)
            if len(c) == 2:
                c = [c[0], c[1], 0.0]
            pts.append([float(c[0]), float(c[1]), float(c[2])])
            return
        for attr in inst:
            if isinstance(attr, ifcopenshell.entity_instance):
                walk(attr)
            elif isinstance(attr, (list, tuple)):
                for a in attr:
                    if isinstance(a, ifcopenshell.entity_instance):
                        walk(a)

    for r in rep.Representations or []:
        for it in r.Items or []:
            walk(it)
    if not pts:
        return None
    P = np.array(pts, dtype=float)
    lo = P.min(axis=0); hi = P.max(axis=0)
    ext = hi - lo
    k = int(np.argmax(ext))                          # longest local axis = member length
    length = float(ext[k])
    cross = sorted(float(ext[i]) for i in range(3) if i != k)
    depth = cross[0] if cross else None              # thinner cross dimension
    width = cross[-1] if cross else None             # wider cross dimension
    c = (lo + hi) / 2.0
    a = c.copy(); b = c.copy()
    a[k] = lo[k]; b[k] = hi[k]
    R, t = M[:3, :3], M[:3, 3]
    pa = R.dot(a) + t; pb = R.dot(b) + t
    d = pb - pa; n = np.linalg.norm(d)
    axis = (d / n).tolist() if n else None
    return axis, pa.tolist(), pb.tolist(), length, width, depth


def _axis_endpoints(elem, length):
    """Return (axis_unit|None, p0|None, p1|None) in world mm. Order of preference:
    Axis centreline polyline -> extrusion body -> local +Z over `length`."""
    import numpy as np
    ax = _axis_from_axis_rep(elem)
    if ax is not None:
        return ax
    ext = _extrusion(elem)
    if ext is not None:
        d, depth, base = ext
        return d.tolist(), base.tolist(), (base + depth * d).tolist()
    M = _matrix(elem)
    if M is None:
        return None, None, None
    d = M[:3, :3].dot(np.array([0.0, 0, 1]))
    nrm = np.linalg.norm(d)
    d = d / nrm if nrm else d
    t = M[:3, 3]
    if length:
        return d.tolist(), t.tolist(), (t + length * d).tolist()
    return d.tolist(), t.tolist(), t.tolist()


def _quantities(elem):
    out = {}
    for rel in getattr(elem, "IsDefinedBy", []) or []:
        if rel.is_a("IfcRelDefinesByProperties"):
            pdef = rel.RelatingPropertyDefinition
            if pdef and pdef.is_a("IfcElementQuantity"):
                for q in pdef.Quantities or []:
                    for attr in ("LengthValue", "AreaValue", "VolumeValue", "WeightValue"):
                        if hasattr(q, attr) and getattr(q, attr) is not None:
                            out[q.Name] = float(getattr(q, attr))
    return out


def _profile_dims(elem):
    """Width/Depth/Thickness from an associated parametric profile, if any."""
    dims = {}
    try:
        for rel in getattr(elem, "HasAssociations", []) or []:
            if rel.is_a("IfcRelAssociatesMaterial"):
                mat = rel.RelatingMaterial
                profiles = []
                if mat.is_a("IfcMaterialProfileSetUsage"):
                    profiles = mat.ForProfileSet.MaterialProfiles or []
                elif mat.is_a("IfcMaterialProfileSet"):
                    profiles = mat.MaterialProfiles or []
                for mp in profiles:
                    p = mp.Profile
                    if p is None:
                        continue
                    # width: Width (C), FlangeWidth (U/L), OverallWidth (I)
                    for w in ("Width", "FlangeWidth", "OverallWidth"):
                        if getattr(p, w, None):
                            dims["width"] = float(getattr(p, w)); break
                    # depth: Depth (C/U), OverallDepth (I)
                    for d in ("Depth", "OverallDepth"):
                        if getattr(p, d, None):
                            dims["depth"] = float(getattr(p, d)); break
                    # thickness: WallThickness (C), WebThickness (U/I), Thickness (L)
                    for t in ("WallThickness", "WebThickness", "Thickness"):
                        if getattr(p, t, None):
                            dims["thickness"] = float(getattr(p, t)); break
    except Exception:
        pass
    return dims


def _materials(elem):
    names = []
    try:
        for rel in getattr(elem, "HasAssociations", []) or []:
            if rel.is_a("IfcRelAssociatesMaterial"):
                mat = rel.RelatingMaterial
                names += _material_names(mat)
    except Exception:
        pass
    return names


def _material_names(mat):
    out = []
    if mat is None:
        return out
    if mat.is_a("IfcMaterial"):
        out.append(mat.Name)
    elif mat.is_a("IfcMaterialList"):
        for m in mat.Materials or []:
            out += _material_names(m)
    elif mat.is_a("IfcMaterialLayerSetUsage"):
        out += _material_names(mat.ForLayerSet)
    elif mat.is_a("IfcMaterialLayerSet"):
        for l in mat.MaterialLayers or []:
            if l.Material: out.append(l.Material.Name)
    elif mat.is_a("IfcMaterialProfileSetUsage"):
        out += _material_names(mat.ForProfileSet)
    elif mat.is_a("IfcMaterialProfileSet"):
        for p in mat.MaterialProfiles or []:
            if p.Material: out.append(p.Material.Name)
    return [n for n in out if n]


def _storey(elem):
    try:
        for rel in getattr(elem, "ContainedInStructure", []) or []:
            s = rel.RelatingStructure
            if s and s.is_a("IfcBuildingStorey"):
                return s.Name
    except Exception:
        pass
    return None

def _build_parent_map(model):
    """
    Build a child -> parent map using explicit IFC decomposition
    and nesting relationships.

    A child can have more than one parent, so each entry stores a list.
    """
    parent_map = {}

    for relationship_type in (
        "IfcRelAggregates",
        "IfcRelNests",
    ):
        try:
            relationships = model.by_type(
                relationship_type
            )
        except Exception:
            continue

        for relationship in relationships:
            parent = getattr(
                relationship,
                "RelatingObject",
                None
            )

            children = getattr(
                relationship,
                "RelatedObjects",
                []
            ) or []

            if parent is None:
                continue

            for child in children:
                parent_map.setdefault(
                    child.id(),
                    []
                ).append(
                    parent.id()
                )

    return parent_map


def _find_panel_ancestor_id(
    child_ifc_id,
    parent_map,
    panel_ifc_ids
):
    """
    Walk upward through the explicit IFC hierarchy until
    an IfcWall, IfcSlab, or IfcRoof is found.
    """
    pending = list(
        parent_map.get(
            child_ifc_id,
            []
        )
    )

    visited = set()

    while pending:
        current_id = pending.pop()

        if current_id in visited:
            continue

        visited.add(current_id)

        if current_id in panel_ifc_ids:
            return current_id

        pending.extend(
            parent_map.get(
                current_id,
                []
            )
        )

    return None


def _world_to_panel_local_point(
    world_point,
    panel_matrix
):
    """
    Convert a world-coordinate point to the local coordinate
    system of its panel.

    This allows identical panels to be compared even when they
    are installed at different positions in the building.
    """
    if world_point is None or panel_matrix is None:
        return None

    import numpy as np

    try:
        matrix = np.asarray(
            panel_matrix,
            dtype=float
        )

        inverse_matrix = np.linalg.inv(
            matrix
        )

        point = np.array(
            [
                float(world_point[0]),
                float(world_point[1]),
                float(world_point[2]),
                1.0,
            ],
            dtype=float
        )

        local_point = inverse_matrix.dot(
            point
        )

        return [
            float(local_point[0]),
            float(local_point[1]),
            float(local_point[2]),
        ]

    except Exception:
        return None


def _world_to_panel_local_vector(
    world_vector,
    panel_matrix
):
    """
    Convert a world-coordinate direction vector to the local
    coordinate system of its panel.
    """
    if world_vector is None or panel_matrix is None:
        return None

    import numpy as np

    try:
        rotation = np.asarray(
            panel_matrix,
            dtype=float
        )[:3, :3]

        inverse_rotation = np.linalg.inv(
            rotation
        )

        vector = inverse_rotation.dot(
            np.asarray(
                world_vector,
                dtype=float
            )
        )

        norm = np.linalg.norm(vector)

        if norm > 0:
            vector = vector / norm

        return [
            float(vector[0]),
            float(vector[1]),
            float(vector[2]),
        ]

    except Exception:
        return None


def _rounded_signature_value(value):
    if value is None:
        return None

    return round(
        float(value),
        PANEL_SIGNATURE_DP
    )


def _rounded_signature_vector(values):
    if values is None:
        return None

    return [
        _rounded_signature_value(value)
        for value in values
    ]


def _panel_signature(
    panel_class,
    materials,
    panel_elements,
    internal_connections
):
    """
    Generate a design signature for one panel.

    Absolute building coordinates are intentionally excluded.
    The signature uses panel-local geometry, dimensions,
    component classes and internal connections.
    """
    if not panel_elements:
        return None

    element_key_by_gid = {}
    element_records = []

    for element in panel_elements:
        record = {
            "class": element.get("cls"),

            "dimensions": {
                "width": _rounded_signature_value(
                    element.get("width")
                ),
                "depth": _rounded_signature_value(
                    element.get("depth")
                ),
                "thickness": _rounded_signature_value(
                    element.get("thickness")
                ),
                "length": _rounded_signature_value(
                    element.get("length")
                ),
            },

            "local_position":
                _rounded_signature_vector(
                    element.get(
                        "panel_local_pos"
                    )
                ),

            "local_axis":
                _rounded_signature_vector(
                    element.get(
                        "panel_local_axis"
                    )
                ),
        }

        element_key = json.dumps(
            record,
            sort_keys=True,
            separators=(",", ":")
        )

        element_key_by_gid[
            element["gid"]
        ] = element_key

        element_records.append(
            element_key
        )

    connection_records = []

    for connection in internal_connections:
        element_a_key = element_key_by_gid.get(
            connection["a"]
        )

        element_b_key = element_key_by_gid.get(
            connection["b"]
        )

        if (
            element_a_key is None
            or element_b_key is None
        ):
            continue

        first_key, second_key = sorted(
            (
                element_a_key,
                element_b_key
            )
        )

        connection_records.append({
            "kind": connection.get("kind"),
            "type": connection.get("ctype"),
            "element_a": first_key,
            "element_b": second_key,
        })

    payload = {
        "panel_class": panel_class,

        "materials": sorted(
            material
            for material in materials
            if material
        ),

        "elements": sorted(
            element_records
        ),

        "connections": sorted(
            json.dumps(
                connection,
                sort_keys=True,
                separators=(",", ":")
            )
            for connection in connection_records
        ),
    }

    signature_text = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":")
    )

    return hashlib.sha1(
        signature_text.encode("utf-8")
    ).hexdigest()

# --------------------------------------------------------------------------- #
# classification & geometry
# --------------------------------------------------------------------------- #
def classify(ifc_type, name):
    nm = name or ""
    for cls, types, pat in CLASS_RULES:
        if types and ifc_type in types:
            return cls
        if pat and re.search(pat, nm, re.I):
            return cls
    return "Structural_element"

def classify_building_element(ifc_type, predefined_type=None):
    """
    Classify IFC building elements into ontology classes:
    Wall, Floor, Roof, or Building_element.
    """

    # The case-study wall panels are explicit IfcElementAssembly objects.
    # Map them to the existing Wall ontology class.
    if ifc_type == "IfcElementAssembly":
        return "Wall"

    if ifc_type in {"IfcWall", "IfcWallStandardCase"}:
        return "Wall"

    if ifc_type == "IfcRoof":
        return "Roof"

    if ifc_type == "IfcSlab":
        if predefined_type == "ROOF":
            return "Roof"

        return "Floor"

    return "Building_element"

def _bbox(el):
    """Axis-aligned bbox (mm) around the member segment p0->p1, expanded by the
    cross-section radius. Falls back to a box centred on the placement point when
    no segment is available."""
    p0, p1 = el.get("p0"), el.get("p1")
    r = 0.5 * max(el.get("width") or 0.0, el.get("depth") or 0.0, 1.0)
    if p0 and p1:
        lo = [min(p0[i], p1[i]) - r for i in range(3)]
        hi = [max(p0[i], p1[i]) + r for i in range(3)]
        return (lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])
    p = el.get("pos")
    if p is None:
        return None
    L = el.get("length") or 0.0
    W = el.get("width") or el.get("depth") or 0.0
    D = el.get("depth") or el.get("width") or 0.0
    hx, hy, hz = L / 2.0, W / 2.0, D / 2.0
    x, y, z = p
    return (x - hx, y - hy, z - hz, x + hx, y + hy, z + hz)

def normalize_origin(elements):
    """
    Translate all element coordinates so that the minimum real IFC placement
    coordinates become the local origin (0, 0, 0).

    The same translation is applied to:
      - pos: element placement point
      - p0: member axis start point
      - p1: member axis end point

    Returns the original minimum coordinates as an offset.
    """

    # Collect the real placement coordinates available in the IFC elements
    valid_positions = [
        element["pos"]
        for element in elements
        if element.get("pos") is not None
    ]

    # If no element has a valid placement, do not translate anything
    if not valid_positions:
        return {
            "x": 0.0,
            "y": 0.0,
            "z": 0.0,
        }

    # Find the minimum real coordinates among all element placement points
    min_x = min(point[0] for point in valid_positions)
    min_y = min(point[1] for point in valid_positions)
    min_z = min(point[2] for point in valid_positions)

    def translate_point(point):
        """
        Convert one point from the original IFC coordinate system
        to the local coordinate system.
        """
        if point is None:
            return None

        return [
            float(point[0]) - min_x,
            float(point[1]) - min_y,
            float(point[2]) - min_z,
        ]

    # Apply the same translation to all geometric reference points
    for element in elements:
        element["pos"] = translate_point(element.get("pos"))
        element["p0"] = translate_point(element.get("p0"))
        element["p1"] = translate_point(element.get("p1"))

    # Save the original coordinates so they can be recovered later
    return {
        "x": float(min_x),
        "y": float(min_y),
        "z": float(min_z),
    }


def _overlap_1d(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


CELL = 1000.0          # mm: spatial-hash cell size
MAX_CELLS_PER_BOX = 4096  # guard against pathological coordinate ranges


def _cells_for_box(b, pad):
    """Grid cells an (optionally padded) box touches; None if it spans too many."""
    x0, y0, z0, x1, y1, z1 = b
    ix0, ix1 = int((x0 - pad) // CELL), int((x1 + pad) // CELL)
    iy0, iy1 = int((y0 - pad) // CELL), int((y1 + pad) // CELL)
    iz0, iz1 = int((z0 - pad) // CELL), int((z1 + pad) // CELL)
    n = (ix1 - ix0 + 1) * (iy1 - iy0 + 1) * (iz1 - iz0 + 1)
    if n > MAX_CELLS_PER_BOX:
        return None
    return [(cx, cy, cz)
            for cx in range(ix0, ix1 + 1)
            for cy in range(iy0, iy1 + 1)
            for cz in range(iz0, iz1 + 1)]


def detect_connections(elements):
    """Bbox-proximity connections via a uniform spatial hash (near-linear).

    Each box is registered in the grid cells its GAP-padded extent covers, so
    only spatially-near pairs are ever compared. Pathologically large boxes fall
    into an 'oversized' bucket compared against everything (rare)."""
    boxes = [(e, _bbox(e)) for e in elements]
    boxes = [(e, b) for e, b in boxes if b]

    grid = {}            # cell -> [index,...]
    oversized = []       # indices whose box spans too many cells
    for idx, (_, b) in enumerate(boxes):
        cells = _cells_for_box(b, GAP_TOL)
        if cells is None:
            oversized.append(idx)
            continue
        for c in cells:
            grid.setdefault(c, []).append(idx)

    candidates = set()   # unordered index pairs to test
    for members in grid.values():
        m = len(members)
        if m < 2:
            continue
        for i in range(m):
            for j in range(i + 1, m):
                a, c = members[i], members[j]
                candidates.add((a, c) if a < c else (c, a))

    for o in oversized:  # compare oversized against all
        for k in range(len(boxes)):
            if k != o:
                candidates.add((o, k) if o < k else (k, o))

    conns = []

    for (i, j) in candidates:
        ei, bi = boxes[i]
        ej, bj = boxes[j]

        # Fasteners are joiners, not members that "cross".
        # Skip fastener-fastener connections.
        if ei["cls"] == "Fastener" and ej["cls"] == "Fastener":
            continue

        # Fasteners may connect to any structural member.
        has_fastener = (
            ei["cls"] == "Fastener"
            or ej["cls"] == "Fastener"
        )

        # For member-to-member joints, only allow selected class pairs.
        if not has_fastener:
            pair = frozenset((ei["cls"], ej["cls"]))

            if pair not in ALLOWED_CONNECTION_PAIRS:
                continue

        ox = _overlap_1d(bi[0], bi[3], bj[0], bj[3])
        oy = _overlap_1d(bi[1], bi[4], bj[1], bj[4])
        oz = _overlap_1d(bi[2], bi[5], bj[2], bj[5])

        # Gap = separation on the most-separated axis
        # (0 if boxes intersect).
        gx = max(
            0.0,
            max(bi[0], bj[0]) - min(bi[3], bj[3])
        )
        gy = max(
            0.0,
            max(bi[1], bj[1]) - min(bi[4], bj[4])
        )
        gz = max(
            0.0,
            max(bi[2], bj[2]) - min(bi[5], bj[5])
        )

        gap = max(gx, gy, gz)

        if gap > GAP_TOL:
            continue

        cx = (
            max(bi[0], bj[0])
            + min(bi[3], bj[3])
        ) / 2.0

        cy = (
            max(bi[1], bj[1])
            + min(bi[4], bj[4])
        ) / 2.0

        cz = (
            max(bi[2], bj[2])
            + min(bi[5], bj[5])
        ) / 2.0

        seg_pt, seg_gap = _segment_contact(ei, ej)

        if seg_pt is not None:
            cx, cy, cz = seg_pt
            gap = seg_gap

        ctype = _classify_connection(
            ei,
            ej,
            (cx, cy, cz),
            gap
        )

        kind = (
            "fastening"
            if has_fastener
            else "joint"
        )

        conns.append({
            "id": f"conn_{ei['gid']}_{ej['gid']}",
            "a": ei["gid"],
            "b": ej["gid"],
            "overlapX": ox,
            "overlapY": oy,
            "overlapZ": oz,
            "gap": gap,
            "contactX": cx,
            "contactY": cy,
            "contactZ": cz,
            "ctype": ctype,
            "kind": kind,
        })

    # Double_Angled: any two Angled connections whose contact points coincide
    # within COLOCATE_TOL (regardless of shared member) -> retype both.
    angled = [c for c in conns if c["ctype"] == "Angled"]

    for m in range(len(angled)):
        for n in range(m + 1, len(angled)):
            ca, cb = angled[m], angled[n]

            d2 = (
                (ca["contactX"] - cb["contactX"]) ** 2
                + (ca["contactY"] - cb["contactY"]) ** 2
                + (ca["contactZ"] - cb["contactZ"]) ** 2
            )

            if d2 <= COLOCATE_TOL ** 2:
                ca["ctype"] = "Double_Angled"
                cb["ctype"] = "Double_Angled"

    conns.sort(key=lambda c: c["id"])

    return conns


# --------------------------------------------------------------------------- #
# main analysis
# --------------------------------------------------------------------------- #
def analyse(ifc_path):
    import ifcopenshell.util.placement  # noqa: ensures submodule import
    model = ifcopenshell.open(ifc_path)
    schema = model.schema
    npm, npi = _length_native_factors(model)   # native-unit factors for name-derived dims

    elements = []
    seen_elements = set()
    for t in MEMBER_TYPES:
        try:
            insts = model.by_type(t)
        except Exception:
            continue
        for el in insts:
            name = getattr(el, "Name", None)
            if EXCLUDE_NAME.search(name or ""):
                continue
            gid = el.GlobalId if hasattr(el, "GlobalId") and el.GlobalId else f"{el.id()}"
            # Skip duplicate IFC elements
            if gid in seen_elements:
                continue

            seen_elements.add(gid)
            mats = _materials(el)
            q = _quantities(el)
            dims = _profile_dims(el)
            if not dims.get("width") and not dims.get("depth"):
                dims.update(_dims_from_name(name, npm, npi))
            length = q.get("Length") or dims.get("length")
            axis, p0, p1 = _axis_endpoints(el, length)
            import numpy as np

            def _zeroseg(a, b):
                return (a is None) or (b is None) or \
                    float(np.linalg.norm(np.array(b) - np.array(a))) < 1e-6

            # geometry fallback: fill missing section dims and/or a missing axis
            # segment straight from the representation bounding box (handles
            # faceted meshes and unrecognised naming conventions).
            if (not dims.get("width") and not dims.get("depth")) or axis is None or _zeroseg(p0, p1):
                gb = _geom_bbox_endpoints(el)
                if gb:
                    g_axis, g_p0, g_p1, g_len, g_w, g_d = gb
                    if axis is None or _zeroseg(p0, p1):
                        axis, p0, p1 = g_axis, g_p0, g_p1
                        if not length:
                            length = g_len
                    if not dims.get("width"):
                        dims["width"] = g_w
                    if not dims.get("depth"):
                        dims["depth"] = g_d
            if (length is None) and p0 and p1:
                length = float(np.linalg.norm(np.array(p1) - np.array(p0))) or None
            elements.append({
                "gid": _local(gid),
                "ifc_id": el.id(),
                "ifc_type": el.is_a(),
                "name": name,
                "materials": mats,
                "pos": _placement_point(el),
                "axis": axis, "p0": p0, "p1": p1,
                "length": length,
                "width": dims.get("width"),
                "depth": dims.get("depth"),
                "thickness": dims.get("thickness"),
                "area": q.get("CrossSectionArea") or q.get("Area"),
                "storey": _storey(el),
                "cls": None,
            })
    
    building_elements = []
    seen_building_elements = set()

    # IFC placement matrix for every explicit panel.
    # It remains outside the JSON summary because NumPy matrices
    # are not JSON serializable
    panel_matrices = {}

    # Prefer explicit panel assemblies. This case-study IFC contains exactly
    # 91 IfcElementAssembly objects, and all 1,263 framing members are aggregated
    # beneath those assemblies. Only use walls/slabs/roofs as a fallback for
    # other IFC files that do not contain assembly panels.
    try:
        panel_entities = list(
            model.by_type(PRIMARY_PANEL_TYPE)
        )
    except Exception:
        panel_entities = []

    panel_source = PRIMARY_PANEL_TYPE

    if not panel_entities:
        panel_source = "fallback building elements"
        panel_entities = []

        for t in BUILDING_ELEMENT_TYPES:
            try:
                panel_entities.extend(
                    model.by_type(t)
                )
            except Exception:
                continue

    print(
        f"[panel source] {panel_source}: "
        f"{len(panel_entities)} explicit panels"
    )

    for el in panel_entities:
        gid = (
            el.GlobalId
            if hasattr(el, "GlobalId") and el.GlobalId
            else f"{el.id()}"
        )

        # Avoid duplicate panel records.
        if gid in seen_building_elements:
            continue

        seen_building_elements.add(gid)

        ifc_type = el.is_a()
        predefined_type = getattr(
            el,
            "PredefinedType",
            None
        )

        panel_matrices[el.id()] = _matrix(el)

        building_elements.append({
            "gid": _local(gid),
            "ifc_id": el.id(),
            "ifc_type": ifc_type,
            "name": getattr(el, "Name", None),
            "predefined_type": predefined_type,
            "storey": _storey(el),

            # Original panel position before building-origin normalization.
            "pos": _placement_point(el),

            # Direct panel materials. Member materials are added later when
            # the panel summary is constructed.
            "materials": _materials(el),

            "cls": classify_building_element(
                ifc_type,
                predefined_type
            ),
        })

    for e in elements:
        e["cls"] = classify(
            e["ifc_type"],
            e["name"]
        )


    # ---------------------------------------------------------------
    # Associate structural elements with explicit IFC panels
    # ---------------------------------------------------------------

    parent_map = _build_parent_map(model)

    panel_by_ifc_id = {
        panel["ifc_id"]: panel
        for panel in building_elements
    }

    panel_ifc_ids = set(
        panel_by_ifc_id.keys()
    )

    for element in elements:
        panel_ifc_id = _find_panel_ancestor_id(
            element["ifc_id"],
            parent_map,
            panel_ifc_ids
        )

        if panel_ifc_id is None:
            element["panel_id"] = None
            element["panel_name"] = None
            element["panel_local_pos"] = None
            element["panel_local_axis"] = None
            continue

        panel = panel_by_ifc_id[
            panel_ifc_id
        ]

        panel_matrix = panel_matrices.get(
            panel_ifc_id
        )

        element["panel_id"] = panel["gid"]
        element["panel_name"] = panel.get(
            "name"
        )

        element["panel_local_pos"] = (
            _world_to_panel_local_point(
                element.get("pos"),
                panel_matrix
            )
        )

        element["panel_local_axis"] = (
            _world_to_panel_local_vector(
                element.get("axis"),
                panel_matrix
            )
        )


    origin_offset = normalize_origin(
        elements
    )


    # Apply the same origin normalization to panel positions
    for panel in building_elements:
        panel_position = panel.get("pos")

        if panel_position is None:
            continue

        panel["pos"] = [
            float(panel_position[0])
            - origin_offset["x"],

            float(panel_position[1])
            - origin_offset["y"],

            float(panel_position[2])
            - origin_offset["z"],
        ]

    # ---- steel detection ----
    all_mats = [m for e in elements for m in e["materials"]]
    steel_mats = sorted({m for m in all_mats if STEEL_PAT.search(m or "")})
    framing = [e for e in elements if e["cls"] in {"Stud", "Track", "Joist", "Nogging", "Fastener","Strap"}]
    frac_framing = (len(framing) / len(elements)) if elements else 0.0
    is_steel = bool(steel_mats) or (len(framing) >= 2 and frac_framing >= 0.4)
    if steel_mats and framing:
        reason = f"steel materials present ({', '.join(steel_mats)}) and {len(framing)} framing members recognised"
    elif steel_mats:
        reason = f"steel materials present ({', '.join(steel_mats)})"
    elif framing:
        reason = f"no explicit steel material, but {len(framing)}/{len(elements)} members fit the light-gauge framing taxonomy"
    else:
        reason = "no steel materials and no recognisable framing members"

    connections = detect_connections(elements) if is_steel else []

    # ---------------------------------------------------------------
    # Associate connections with panels
    # ---------------------------------------------------------------

    elements_by_id = {
        element["gid"]: element
        for element in elements
    }

    for connection in connections:
        element_a = elements_by_id.get(
            connection["a"]
        )

        element_b = elements_by_id.get(
            connection["b"]
        )

        panel_ids = []

        if (
            element_a
            and element_a.get("panel_id")
        ):
            panel_ids.append(
                element_a["panel_id"]
            )

        if (
            element_b
            and element_b.get("panel_id")
        ):
            panel_ids.append(
                element_b["panel_id"]
            )

        connection["panel_ids"] = list(
            dict.fromkeys(panel_ids)
        )

    # Read Product-Process-Resource knowledge from the ontology
    ppr_rules = load_ppr_rules()

    # Assign the ontology-defined operations and resources
    # to each detected connection for display in the application
    for c in connections:
        rule = ppr_rules.get(
            c["ctype"],
            {
                "process": [],
                "resource": [],
            }
        )

        c["process"] = rule["process"]
        c["resource"] = rule["resource"]

    conn_types = {}      # geometric types over member-to-member joints only
    n_fastenings = 0
    for c in connections:
        if c["kind"] == "fastening":
            n_fastenings += 1
        else:
            conn_types[c["ctype"]] = conn_types.get(c["ctype"], 0) + 1

    # ---------------------------------------------------------------
    # Build panel summaries
    # ---------------------------------------------------------------

    panel_elements_map = {
        panel["gid"]: []
        for panel in building_elements
    }

    for element in elements:
        panel_id = element.get("panel_id")

        if panel_id in panel_elements_map:
            panel_elements_map[
                panel_id
            ].append(element)


    panel_connections_map = {
        panel["gid"]: []
        for panel in building_elements
    }

    for connection in connections:
        for panel_id in connection.get(
            "panel_ids",
            []
        ):
            if panel_id in panel_connections_map:
                panel_connections_map[
                    panel_id
                ].append(connection)


    panels = []

    for building_element in building_elements:
        panel_id = building_element["gid"]

        panel_elements = panel_elements_map.get(
            panel_id,
            []
        )

        panel_connections = (
            panel_connections_map.get(
                panel_id,
                []
            )
        )

        # Only connections whose two elements belong to this panel
        # are included in the repeated-design signature.
        internal_connections = []

        for connection in panel_connections:
            element_a = elements_by_id.get(
                connection["a"]
            )

            element_b = elements_by_id.get(
                connection["b"]
            )

            if (
                element_a
                and element_b
                and element_a.get("panel_id")
                    == panel_id
                and element_b.get("panel_id")
                    == panel_id
            ):
                internal_connections.append(
                    connection
                )

        panel_materials = set(
            building_element.get(
                "materials",
                []
            )
        )

        for element in panel_elements:
            for material in element.get(
                "materials",
                []
            ):
                if material:
                    panel_materials.add(
                        material
                    )

        connection_counts = {}

        for connection in panel_connections:
            connection_type = connection.get(
                "ctype",
                "Connection"
            )

            connection_counts[
                connection_type
            ] = (
                connection_counts.get(
                    connection_type,
                    0
                )
                + 1
            )

        panel_position = (
            building_element.get("pos")
        )

        signature = _panel_signature(
            building_element.get("cls"),
            panel_materials,
            panel_elements,
            internal_connections
        )

        panels.append({
            "id": panel_id,
            "name": building_element.get(
                "name"
            ),
            "type": building_element.get(
                "cls"
            ),
            "ifc_type": building_element.get(
                "ifc_type"
            ),
            "storey": building_element.get(
                "storey"
            ),

            "x": (
                panel_position[0]
                if panel_position
                else None
            ),

            "y": (
                panel_position[1]
                if panel_position
                else None
            ),

            "z": (
                panel_position[2]
                if panel_position
                else None
            ),

            "materials": sorted(
                panel_materials
            ),

            "element_count": len(
                panel_elements
            ),

            "connection_count": len(
                panel_connections
            ),

            "counts": _class_counts(
                panel_elements
            ),

            "connection_counts":
                connection_counts,

            "_signature": signature,
        })


    # Sort panels before assigning group names
    panels.sort(
        key=lambda panel: (
            panel.get("storey") or "",
            panel.get("name")
                or panel["id"]
        )
    )


    # Group panels with the same structural signature
    signature_groups = {}

    for panel in panels:
        signature = panel.get(
            "_signature"
        )

        # Panels without assigned components are kept unique.
        # Otherwise every empty panel would incorrectly appear identical.
        if signature is None:
            signature = (
                "UNASSIGNED:"
                + panel["id"]
            )

        signature_groups.setdefault(
            signature,
            []
        ).append(panel)


    for group_number, group in enumerate(
        signature_groups.values(),
        start=1
    ):
        group_id = (
            f"PT-{group_number:03d}"
        )

        repeat_count = len(group)

        for panel in group:
            panel["group_id"] = group_id
            panel["repeat_count"] = (
                repeat_count
            )
            panel["is_repeated"] = (
                repeat_count > 1
            )

            panel.pop(
                "_signature",
                None
            )


    assigned_elements = sum(
        1
        for element in elements
        if element.get("panel_id")
    )

    repeated_designs = sum(
        1
        for group in signature_groups.values()
        if len(group) > 1
    )

    print(
        f"[panel grouping] "
        f"{len(panels)} panels | "
        f"{assigned_elements}/{len(elements)} "
        f"elements assigned | "
        f"{repeated_designs} repeated designs"
    )

    notes = []
    if len(elements) > 20000:
        notes.append(f"large model ({len(elements)} members) — connection detection used a "
                     f"spatial index; review GAP_TOL/CELL if results look off")
    no_pos = sum(1 for e in elements if e["pos"] is None)
    if no_pos:
        notes.append(f"{no_pos} member(s) had no resolvable placement and were excluded from "
                     f"connection detection")
    no_axis = sum(1 for e in elements if not e.get("axis") and e["cls"] not in {"Fastener"})
    if no_axis:
        notes.append(f"{no_axis} member(s) had no resolvable axis (no extrusion body) — their "
                     f"connections are reported as generic Connection, not a sub-type")

    summary = {
        "file": os.path.basename(ifc_path),
        "schema": schema,
        "is_steel": is_steel,
        "reason": reason,
        "origin_offset": origin_offset,
        "panels": panels,
        "n_panels": len(panels),
        "n_repeated_designs": repeated_designs,
        "building_elements": building_elements,
        "n_building_elements": len(building_elements),
        "steel_materials": steel_mats,
        "counts": _class_counts(elements),
        "n_elements": len(elements),
        "n_connections": len(connections),
        "n_joints": sum(1 for c in connections if c["kind"] == "joint"),
        "n_fastenings": n_fastenings,
        "connection_types": conn_types,
        "n_crossings": conn_types.get("Crossing", 0),
        "notes": notes,
        "elements": elements,
        "connections": connections,
    }
    return summary, model


def _class_counts(elements):
    out = {}
    for e in elements:
        out[e["cls"]] = out.get(e["cls"], 0) + 1
    return out


# --------------------------------------------------------------------------- #
# ontology (ABox) emission
# --------------------------------------------------------------------------- #
def to_ttl(summary):
    g = Graph()
    g.parse(str(TBOX), format="turtle")   # TBox: classes, properties, disjointness, SWRL
    g.bind("", NS)
    g.add((U("hasMember"), RDF.type, OWL.ObjectProperty))
    g.add((U("belongsToPanel"), RDF.type, OWL.ObjectProperty))
    def U(x): return URIRef(str(NS) + x)
    def f(v): return Literal(float(v), datatype=XSD.float)

    for be in summary.get("building_elements", []):
        s = U(be["gid"])

        g.add((s, RDF.type, OWL.NamedIndividual))
        g.add((s, RDF.type, U(be["cls"])))

        if be["name"]:
            g.add((
                s,
                U("hasName"),
                Literal(be["name"], datatype=XSD.string)
            ))

        if be["storey"]:
            g.add((
                s,
                U("hasStorey"),
                Literal(be["storey"], datatype=XSD.string)
            ))

        if be["predefined_type"]:
            g.add((
                s,
                U("hasPredefinedType"),
                Literal(
                    str(be["predefined_type"]),
                    datatype=XSD.string
                )
            ))

    for e in summary["elements"]:
        s = U(e["gid"])
        g.add((s, RDF.type, OWL.NamedIndividual))
        g.add((s, RDF.type, U(e["cls"])))
        if e.get("panel_id"):
            g.add((U(e["panel_id"]), U("hasMember"), s))
            g.add((s, U("belongsToPanel"), U(e["panel_id"])))
        # reified Geometric_Information node
        geo_vals = {"hasWidth": e["width"], "hasThickness": e["thickness"],
                    "hasLength": e["length"], "hasNetCrossSectionalArea": e["area"]}
        if e["depth"] is not None:
            geo_vals["hasHeight"] = e["depth"]
        if e["pos"]:
            geo_vals["hasX"], geo_vals["hasY"], geo_vals["hasZ"] = e["pos"]
        geo_vals = {k: v for k, v in geo_vals.items() if v is not None}
        if geo_vals:
            gn = U(e["gid"] + "_geom")
            g.add((gn, RDF.type, OWL.NamedIndividual)); g.add((gn, RDF.type, U("Geometric_Information")))
            g.add((s, U("hasGeometricInformation"), gn))
            for k, v in geo_vals.items():
                g.add((gn, U(k), f(v)))
        # reified Project_information node
        pn_added = False
        pn = U(e["gid"] + "_proj")
        if e["name"]:
            g.add((pn, U("hasName"), Literal(e["name"], datatype=XSD.string))); pn_added = True
        if e["storey"]:
            g.add((pn, U("hasStorey"), Literal(e["storey"], datatype=XSD.string))); pn_added = True
        if pn_added:
            g.add((pn, RDF.type, OWL.NamedIndividual)); g.add((pn, RDF.type, U("Project_information")))
            g.add((s, U("hasProjectInformation"), pn))

    for c in summary["connections"]:
        cn = U(c["id"])
        g.add((cn, RDF.type, OWL.NamedIndividual)); g.add((cn, RDF.type, U("Connection")))
        if c["ctype"] != "Connection":
            g.add((cn, RDF.type, U(c["ctype"])))     # geometric classification
        g.add((cn, U("connectsElement"), U(c["a"])))
        g.add((cn, U("connectsElement"), U(c["b"])))
        g.add((U(c["a"]), U("hasIntersection"), cn))
        g.add((U(c["b"]), U("hasIntersection"), cn))
        for k, prop in (("overlapX", "hasOverlapX"), ("overlapY", "hasOverlapY"),
                        ("overlapZ", "hasOverlapZ"), ("gap", "hasGapDistance"),
                        ("contactX", "hasContactX"), ("contactY", "hasContactY"),
                        ("contactZ", "hasContactZ")):
            g.add((cn, U(prop), f(c[k])))

    return g.serialize(format="turtle")
