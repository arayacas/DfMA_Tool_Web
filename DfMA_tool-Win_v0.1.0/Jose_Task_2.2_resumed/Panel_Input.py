"""
Description: 
    This script runs the DfMA tool through streamlit (Web Deployment Version)

------
Dependencies:
Streamlit
IfcOpenShell
stPyVista
trame
------
Author: Jose Pablo Araya Castillo
Date: May 12, 2026
"""

import streamlit as st
import os
import json
import tempfile
from PIL import Image
import UI_Helpers
import re
from rdflib.namespace import RDF, OWL, XSD
import re
import ifcopenshell
from rdflib import Graph, URIRef, Literal, BNode


# --- DYNAMIC PATH RESOLUTION ---
# 1. Get the absolute path to the folder containing this specific script (Jose_Task_2.2_resumed)
current_dir = os.path.dirname(os.path.abspath(__file__))

# 2. Go up one level to 'DfMA_tool-Win_v0.1.0', then into the 'Images' folder
images_dir = os.path.join(current_dir, "..", "Images")

# --- PAGE SETUP ---
# 3. Safely join the dynamic directory with your image files
logo_path = os.path.join(images_dir, "smart_logo.jpeg")
try:
    logo_img = Image.open(logo_path)
except Exception:
    logo_img = "🏗️"

st.set_page_config(
    layout="wide",
    page_title="DifeMA",
    page_icon=logo_img
)

# Side bar format (external to Streamlit)
st.markdown(
    """
    <style>
    /* Target the sidebar navigation menu items */
    [data-testid="stSidebarNav"] span {
        font-size: 30px !important; 
    }
    </style>
    """,
    unsafe_allow_html=True
)

lablogo_path = os.path.join(images_dir, "horizontal_smart.png")
try:
    UI_Helpers.add_floating_lab_logo(lablogo_path, url="https://rafiqahmads.com/")
except Exception:
    pass

# --- DEFAULT CONSTRAINTS SETTINGS (WEB SAFE) ---
# We store the path to the constraints file in session_state so other pages can find it
if 'config_path' not in st.session_state:
    st.session_state['config_path'] = None

# --- 1. INITIALIZE WEB-SAFE PARAMETERS & PRESETS ---
# Define our robot hardware presets in a dictionary
ROBOT_PRESETS = {
    "Default": {
        "max_length": 6.00,
        "max_height": 3.00,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 50.00,     
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 5000,
        "part_max_height_mm": 5000,
        "part_max_depth_mm" : 5000,
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 150,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific fallbacks
        "repeatability_mm": 0.0,
        "axis_limits_deg": None
    },
"ABB IRB 2600-20/1.65": {
        "max_length": 1.65,
        "max_height": 1.65,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 20.00,             # Matched to 20kg payload
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 4000,      # Matched to 1650mm reach
        "part_max_height_mm": 1650,
        "part_max_depth_mm" : 1650,
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 100.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "repeatability_mm": 0.04,
        "axis_limits_deg": {
            "J1": [-180, 180],
            "J2": [-95, 155],
            "J3": [-180, 75],
            "J4": [-400, 400],
            "J5": [-120, 120],
            "J6": [-400, 400]
        }
    },
"ABB IRB 2600-20/1.65 + ABB IRBT 2005 Linear Unit": {
        "max_length": 4.00,
        "max_height": 1.65,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 20.00,             # Matched to 20kg payload
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 4000,      # Matched to 1650mm reach
        "part_max_height_mm": 1650,
        "part_max_depth_mm" : 1650,
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 100.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "repeatability_mm": 0.04,
        "axis_limits_deg": {
            "J1": [-180, 180],
            "J2": [-95, 155],
            "J3": [-180, 75],
            "J4": [-400, 400],
            "J5": [-120, 120],
            "J6": [-400, 400]
        }
    },
"ABB IRB 2600-20/1.65 + Dobot CR10": {
        "max_length": 1.65,
        "max_height": 4.00,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 20.00,             # Matched to 20kg payload
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 4000,      # Matched to 1650mm reach
        "part_max_height_mm": 1650,
        "part_max_depth_mm" : 1650,
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 100.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "repeatability_mm": 0.04,
        "axis_limits_deg": {
            "J1": [-180, 180],
            "J2": [-95, 155],
            "J3": [-180, 75],
            "J4": [-400, 400],
            "J5": [-120, 120],
            "J6": [-400, 400]
        }
    },
"ABB IRB 2600-20/1.65 + ABB IRBT 2005 Linear Unit + Dobot CR10": {
        "max_length": 4.00,
        "max_height": 4.00,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 20.00,             # Matched to 20kg payload
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 4000,      # Matched to 1650mm reach
        "part_max_height_mm": 1650,
        "part_max_depth_mm" : 1650,
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 100.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "repeatability_mm": 0.04,
        "axis_limits_deg": {
            "J1": [-180, 180],
            "J2": [-95, 155],
            "J3": [-180, 75],
            "J4": [-400, 400],
            "J5": [-120, 120],
            "J6": [-400, 400]
        }
    },
"DOBOT CR10 (Helper Robot)": {
        "max_length": 1.525,
        "max_height": 1.525,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 10.00,             # Matched to 10kg payload
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 1525,      # Matched to absolute maximum reach
        "part_max_height_mm": 1525,
        "part_max_depth_mm" : 1525,
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 100.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "is_cobot": True,
        "working_radius_mm": 1300,       # Optimal safe working zone
        "repeatability_mm": 0.03,
        "axis_limits_deg": {
            "J1": [-360, 360],
            "J2": [-360, 360],
            "J3": [-160, 160],
            "J4": [-360, 360],
            "J5": [-360, 360],
            "J6": [-360, 360]
        }
    },
"KUKA KR 250 R2700-2": {
        "max_length": 2.700,             # 2.7 meter reach
        "max_height": 2.700,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 250.00,            # Matched to KR 250 payload limit
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 4200,      # Matched to our edge-mounted maximum width calculation
        "part_max_height_mm": 2701,
        "part_max_depth_mm" : 2400,      # Constrained to the safe effective reach for tooling
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 250.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "effective_reach_mm": 2400,      # Safety limit factoring in the nail gun/gripper
        "repeatability_mm": 0.05,
        "axis_limits_deg": {
            "J1": [-185, 185],
            "J2": [-140, -5],
            "J3": [-120, 168],
            "J4": [-350, 350],
            "J5": [-122.5, 122.5],
            "J6": [-350, 350]
        }
    },
"KUKA KR 250 R2700-2 + Dobot CR10": {
        "max_length": 2.700,             # 2.7 meter reach
        "max_height": 4.000,
        "hole_tol": 0.010,
        "track_cont_tol": 0.020,
        "track_hole_tol": 0.20,
        "max_weight": 250.00,            # Matched to KR 250 payload limit
        "allowed_holes_mm": "3, 12",
        "hole_size_tol_mm": 2.0,
        "max_parts": 50,
        "stud_spacing_mm": "600, 100",
        "stud_tol_mm": 50, 
        "joist_depth_tolerance_mm": 100,
        "part_max_length_mm": 4200,      # Matched to our edge-mounted maximum width calculation
        "part_max_height_mm": 2701,
        "part_max_depth_mm" : 2400,      # Constrained to the safe effective reach for tooling
        "hole_border_clearance_mm": 20,
        "slanted_beam_angle" : 45,
        "total_assembly_payload_limit_kg": 250.0,
        "CoG_radius_tolerance_mm" : 250,
        # Hardware specific additions
        "effective_reach_mm": 2400,      # Safety limit factoring in the nail gun/gripper
        "repeatability_mm": 0.05,
        "axis_limits_deg": {
            "J1": [-185, 185],
            "J2": [-140, -5],
            "J3": [-120, 168],
            "J4": [-350, 350],
            "J5": [-122.5, 122.5],
            "J6": [-350, 350]
        }
    },
}
# Ensure session state is initialized on first load
if "design_params" not in st.session_state:
    st.session_state["design_params"] = ROBOT_PRESETS["Default"].copy()

# --- HARDWARE SELECTION UI ---
st.markdown("Hardware Presets")
st.write("Select the robotic system you are analyzing this panel for:")

col_preset, col_btn = st.columns([3, 1])

with col_preset:
    selected_hardware = st.selectbox(
        "Available Configurations:", 
        options=list(ROBOT_PRESETS.keys()),
        label_visibility="collapsed"
    )

with col_btn:
    if st.button("Apply Preset"):
        st.session_state["design_params"] = ROBOT_PRESETS[selected_hardware].copy()
        st.rerun()

# Just a visual confirmation of the currently active hardware
st.caption(f"**Currently Active Parameter Set:** {selected_hardware} (Payload: {st.session_state['design_params']['max_weight']}kg)")

# --- 2. INITIALIZE PINNED RULES (For your new dashboard system) ---
if "pinned_rules" not in st.session_state:
    st.session_state["pinned_rules"] = ["max_length", "max_height", "max_weight"]
# --- ONTOLOGY PARSING & WHOLE-BUILDING PANEL SLICING ---

# --- ONTOLOGY PARSING & WHOLE-BUILDING PANEL SLICING ---

SCHEMA_TYPES = {
    OWL.Ontology,
    OWL.Class,
    OWL.ObjectProperty,
    OWL.DatatypeProperty,
    OWL.AnnotationProperty,
    OWL.FunctionalProperty,
    OWL.InverseFunctionalProperty,
    OWL.TransitiveProperty,
    OWL.SymmetricProperty,
}

IFC_MEMBER_TYPES = (
    "IfcMember", "IfcBeam", "IfcColumn", "IfcPlate",
    "IfcMemberStandardCase", "IfcBeamStandardCase", "IfcColumnStandardCase",
    "IfcMechanicalFastener", "IfcFastener", "IfcDiscreteAccessory",
    "IfcBuildingElementProxy",
)

def _local_name(uri):
    s = str(uri)
    return s.split("#")[-1] if "#" in s else s.split("/")[-1]

def _sanitize_guid(guid):
    """Matches engine.py's _local() sanitization for IFC GlobalIds."""
    return re.sub(r"[^A-Za-z0-9_]", "_", str(guid))

def _natural_sort_key(text):
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", str(text))]

@st.cache_resource(show_spinner="Parsing ontology graph...")
def load_ontology_graph(file_path):
    g = Graph()
    ext = os.path.splitext(file_path)[1].lower()
    parse_format = "json-ld" if ext == ".jsonld" else "turtle" if ext == ".ttl" else "xml"
    g.parse(file_path, format=parse_format)
    return g

def get_building_panels(g):
    """
    Returns {panel_name: wall_uri} for all :Wall / :Floor / :Roof panel individuals,
    sorted naturally (1E-1, 1E-2, ..., 1E-30, 2E-8).
    """
    raw_panels = {}
    for s, _, o in g.triples((None, RDF.type, None)):
        if isinstance(s, URIRef) and isinstance(o, URIRef) and _local_name(o) in {"Wall", "Floor", "Roof"}:
            panel_name = None
            for p, val in g.predicate_objects(s):
                if _local_name(p) == "hasName" and isinstance(val, Literal):
                    panel_name = str(val).strip()
                    break
            if not panel_name:
                panel_name = _local_name(s)
            if panel_name in raw_panels:
                panel_name = f"{panel_name} ({_local_name(s)})"
            raw_panels[panel_name] = s

    sorted_names = sorted(raw_panels.keys(), key=_natural_sort_key)
    return {name: raw_panels[name] for name in sorted_names}

def _copy_bnode_subtree(src_g, dst_g, node, visited):
    if node in visited:
        return
    visited.add(node)
    for p, o in src_g.predicate_objects(node):
        dst_g.add((node, p, o))
        if isinstance(o, BNode):
            _copy_bnode_subtree(src_g, dst_g, o, visited)

def _collect_descendant_guids(entity, visited=None):
    """Recursively collects GlobalIds under an IfcElementAssembly / panel."""
    if visited is None:
        visited = set()
    guids = set()
    eid = entity.id()
    if eid in visited:
        return guids
    visited.add(eid)

    for rel_attr in ("IsDecomposedBy", "IsNestedBy"):
        for rel in getattr(entity, rel_attr, []) or []:
            for obj in getattr(rel, "RelatedObjects", []) or []:
                if hasattr(obj, "GlobalId") and obj.GlobalId:
                    guids.add(_sanitize_guid(obj.GlobalId))
                guids.update(_collect_descendant_guids(obj, visited))
    return guids

def _get_panel_guids_from_ifc(ifc_path, panel_name, wall_uri):
    """
    Fallback bridge when the .ttl does not contain Wall->Member links:
    matches the selected panel via IFC GlobalIds (supports both whole-building
    and single-panel IFC files).
    """
    if not ifc_path or not os.path.exists(ifc_path):
        return set(), None

    model = ifcopenshell.open(ifc_path)
    wall_guid = _local_name(wall_uri)

    # 1. Check explicit panel assemblies (IfcElementAssembly) or fallback building elements
    candidates = []
    for ptype in ("IfcElementAssembly", "IfcWall", "IfcWallStandardCase", "IfcSlab", "IfcRoof"):
        try:
            candidates.extend(model.by_type(ptype))
        except Exception:
            pass

    for panel_ent in candidates:
        ent_guid = _sanitize_guid(getattr(panel_ent, "GlobalId", ""))
        ent_name = (getattr(panel_ent, "Name", "") or "").strip()
        if ent_guid == wall_guid or ent_name == panel_name:
            guids = _collect_descendant_guids(panel_ent)
            if guids:
                return guids, "IFC Assembly"

    # 2. Single-panel IFC fallback: collect all structural member GlobalIds in the file
    guids = set()
    for ifc_cls in IFC_MEMBER_TYPES:
        try:
            for elem in model.by_type(ifc_cls):
                if hasattr(elem, "GlobalId") and elem.GlobalId:
                    guids.add(_sanitize_guid(elem.GlobalId))
        except Exception:
            pass

    return guids, "Single-Panel IFC"


LINEAR_UNIT_PROPS = {
    "hasX", "hasY", "hasZ",
    "hasContactX", "hasContactY", "hasContactZ",
    "hasWidth", "hasHeight", "hasThickness", "hasLength",
    "hasGapDistance", "hasOverlapX", "hasOverlapY", "hasOverlapZ",
}
AREA_UNIT_PROPS = {"hasNetCrossSectionalArea"}

def detect_ontology_unit_scale(g):
    """
    Auto-detects meters vs. inches vs. mm from Geometric_Information cross-section
    dimensions (hasWidth / hasHeight). Returns (scale_to_meters, unit_label).
    """
    cross_dims = []
    for s, _, o in g.triples((None, RDF.type, None)):
        if isinstance(o, URIRef) and _local_name(o) == "Geometric_Information":
            for p, val in g.predicate_objects(s):
                if _local_name(p) in ("hasWidth", "hasHeight") and isinstance(val, Literal):
                    try:
                        fv = float(val)
                        if fv > 0:
                            cross_dims.append(fv)
                    except (ValueError, TypeError):
                        pass

    if cross_dims:
        cross_dims.sort()
        median_dim = cross_dims[len(cross_dims) // 2]
        if median_dim >= 25.0:
            return 0.001, "mm -> m"
        elif median_dim >= 0.5:
            return 0.0254, "in -> m"
    return 1.0, "m"

def _add_scaled(dst_g, s, p, o, scale):
    if scale != 1.0 and isinstance(o, Literal):
        pname = _local_name(p)
        if pname in LINEAR_UNIT_PROPS:
            try:
                dst_g.add((s, p, Literal(float(o) * scale, datatype=XSD.float)))
                return
            except (ValueError, TypeError):
                pass
        elif pname in AREA_UNIT_PROPS:
            try:
                dst_g.add((s, p, Literal(float(o) * (scale ** 2), datatype=XSD.float)))
                return
            except (ValueError, TypeError):
                pass
    dst_g.add((s, p, o))

def extract_single_panel_graph(full_graph, wall_uri, panel_name, all_wall_uris, ifc_path=None):
    """
    Extracts TBox schema + selected panel + its structural members, _geom/_proj nodes,
    and internal connections into a standalone single-panel Turtle graph.
    """
    unit_scale, unit_label = detect_ontology_unit_scale(full_graph)
    panel_graph = Graph()
    for prefix, ns in full_graph.namespaces():
        panel_graph.bind(prefix, ns)
    
    other_walls = set(all_wall_uris) - {wall_uri}

    # 1. Copy full TBox (Classes, Properties, OWL Restrictions, Ontology header)
    schema_subjects = set()
    for s, _, o in full_graph.triples((None, RDF.type, None)):
        if o in SCHEMA_TYPES:
            schema_subjects.add(s)

    bnode_visited = set()
    for s in schema_subjects:
        for p, o in full_graph.predicate_objects(s):
            panel_graph.add((s, p, o))
            if isinstance(o, BNode):
                _copy_bnode_subtree(full_graph, panel_graph, o, bnode_visited)

    # 2. Copy the selected :Wall individual
    for p, o in full_graph.predicate_objects(wall_uri):
        if o not in other_walls:
            panel_graph.add((wall_uri, p, o))

    # 3. Discover panel members via direct RDF links (if engine.py emitted them)
    panel_members = set()
    match_source = "Ontology RDF Links"

    for p, o in full_graph.predicate_objects(wall_uri):
        if p != RDF.type and isinstance(o, URIRef) and o not in other_walls and o not in schema_subjects:
            panel_members.add(o)

    for s, p, _ in full_graph.triples((None, None, wall_uri)):
        if isinstance(s, URIRef) and s not in other_walls and s not in schema_subjects:
            panel_members.add(s)

    # 4. Fallback: resolve panel members using the uploaded IFC's GlobalIds
    if not panel_members and ifc_path:
        target_guids, ifc_mode = _get_panel_guids_from_ifc(ifc_path, panel_name, wall_uri)
        if target_guids:
            match_source = ifc_mode
            for s in set(full_graph.subjects(RDF.type, OWL.NamedIndividual)):
                if isinstance(s, URIRef) and s not in all_wall_uris:
                    if _sanitize_guid(_local_name(s)) in target_guids:
                        panel_members.add(s)

    # 5. Identify internal connections (both connected members belong to this panel)
    candidate_conns = set()
    for member in panel_members:
        for p, o in full_graph.predicate_objects(member):
            if _local_name(p) == "hasIntersection" and isinstance(o, URIRef):
                candidate_conns.add(o)
        for conn, p, _ in full_graph.triples((None, None, member)):
            if isinstance(conn, URIRef) and _local_name(p) == "connectsElement":
                candidate_conns.add(conn)

    valid_conns = set()
    for conn in candidate_conns:
        endpoints = [
            o for p, o in full_graph.predicate_objects(conn)
            if _local_name(p) == "connectsElement" and isinstance(o, URIRef)
        ]
        if endpoints and all(ep in panel_members for ep in endpoints):
            valid_conns.add(conn)

    # 6. Copy member triples, _geom/_proj detail nodes, and valid internal connections
    detail_nodes = set()
    for member in panel_members:
        for p, o in full_graph.predicate_objects(member):
            if o in other_walls:
                continue
            if _local_name(p) == "hasIntersection" and o not in valid_conns:
                continue
            panel_graph.add((member, p, o))
            if p != RDF.type and isinstance(o, URIRef) and o not in schema_subjects and o not in valid_conns:
                detail_nodes.add(o)

    for node in detail_nodes:
        for p, o in full_graph.predicate_objects(node):
            if o not in other_walls:
                _add_scaled(panel_graph, node, p, o, unit_scale)

    for conn in valid_conns:
        for p, o in full_graph.predicate_objects(conn):
            if o not in other_walls:
                _add_scaled(panel_graph, conn, p, o, unit_scale)

    physical_members = [
        m for m in panel_members
        if not _local_name(m).endswith(("_geom", "_proj")) and m != wall_uri
    ]
    return panel_graph, len(physical_members), len(valid_conns), f"{match_source} | Units: {unit_label}"
    
# Title
st.title("Design for Manufacturing and Robot Assembly check tool")
st.write("Upload an IFC file to check for DfMA constraints and rules")

st.write("DfMA Tool Setup")
st.markdown("### Step 1: Upload Files")

col1, col2 = st.columns(2)

# ==========================================
# 1. 3D Geometry / IFC
# ==========================================

with col1:
    st.markdown("#### BIM .ifc 3D Geometry")
    
    if 'current_ifc_path' in st.session_state and os.path.exists(st.session_state['current_ifc_path']):
        st.success(f"IFC Loaded & Ready")
        
        # Button to clear just the IFC memory and delete the temp file from the server
        if st.button("Upload Different IFC"):
            try:
                os.remove(st.session_state['current_ifc_path']) 
            except Exception: pass
            del st.session_state['current_ifc_path']        
            st.rerun()                                      
    else:
        ifcfile = st.file_uploader("Drop an IFC file here", type=["ifc"]) 

        if ifcfile is not None:
            st.info("Processing Geometry...")
            
            # Creates a unique temp file just for this user
            with tempfile.NamedTemporaryFile(delete=False, suffix=".ifc") as tmp_file:
                tmp_file.write(ifcfile.getbuffer())
                st.session_state['current_ifc_path'] = tmp_file.name

                # ---> NEW LINE: Save the original filename! <---
                st.session_state['original_ifc_name'] = ifcfile.name
                
            st.rerun()

# ==========================================
# 2. THE BRAIN (Ontology)
# ==========================================
with col2:
    st.markdown("#### .ttl Ontology")

    if 'raw_ontology_path' in st.session_state and os.path.exists(st.session_state['raw_ontology_path']):
        raw_ont_path = st.session_state['raw_ontology_path']

        try:
            full_graph = load_ontology_graph(raw_ont_path)
            building_panels = get_building_panels(full_graph)

            # IF statement: Whole-building ontology vs. single-panel ontology
            if len(building_panels) > 1:
                st.success(f"Building Ontology Loaded ({len(building_panels)} panels detected)")

                panel_names = list(building_panels.keys())

                # Preserve previous selection, or auto-match the uploaded IFC filename
                default_idx = 0
                prev_panel = st.session_state.get('active_ontology_panel')
                if prev_panel in panel_names:
                    default_idx = panel_names.index(prev_panel)
                elif 'original_ifc_name' in st.session_state:
                    ifc_base = os.path.splitext(st.session_state['original_ifc_name'])[0]
                    for idx, p_name in enumerate(panel_names):
                        if p_name == ifc_base or ifc_base.startswith(f"{p_name}_"):
                            default_idx = idx
                            break

                selected_panel = st.selectbox(
                    "Select Panel Ontology:",
                    options=panel_names,
                    index=default_idx
                )

                current_ifc = st.session_state.get('current_ifc_path')
                extract_key = (selected_panel, current_ifc)

                # Re-extract only if the selected panel or uploaded IFC changed
                needs_extract = (
                    st.session_state.get('active_ontology_key') != extract_key
                    or 'current_ontology_path' not in st.session_state
                    or not os.path.exists(st.session_state['current_ontology_path'])
                )

                if needs_extract:
                    with st.spinner(f"Extracting ontology for panel {selected_panel}..."):
                        panel_graph, n_members, n_conns, match_source = extract_single_panel_graph(
                            full_graph,
                            building_panels[selected_panel],
                            selected_panel,
                            building_panels.values(),
                            ifc_path=current_ifc
                        )

                        # Delete previous sliced temp file
                        old_sliced = st.session_state.get('sliced_ontology_path')
                        if old_sliced and old_sliced != raw_ont_path and os.path.exists(old_sliced):
                            try:
                                os.remove(old_sliced)
                            except Exception:
                                pass

                        with tempfile.NamedTemporaryFile(delete=False, suffix=".ttl") as tmp_panel:
                            panel_graph.serialize(destination=tmp_panel.name, format="turtle")
                            st.session_state['sliced_ontology_path'] = tmp_panel.name
                            st.session_state['current_ontology_path'] = tmp_panel.name

                        st.session_state['active_ontology_panel'] = selected_panel
                        st.session_state['active_ontology_key'] = extract_key
                        st.session_state['active_ontology_stats'] = (n_members, n_conns, match_source)

                n_members, n_conns, match_source = st.session_state.get('active_ontology_stats', (0, 0, ""))
                if n_members > 0:
                    st.caption(
                        f"Active Panel: **{selected_panel}** | Members: {n_members} | "
                        f"Connections: {n_conns} | Source: {match_source}"
                    )
                elif not current_ifc:
                    st.info(
                        f"Panel **{selected_panel}** selected. Upload the matching `.ifc` file on the left "
                        "to map its members (or add the `hasMember` link to `engine.py`)."
                    )
                else:
                    st.warning(
                        f"No members from the uploaded IFC matched panel **{selected_panel}** in the ontology. "
                        "Check that the IFC file belongs to the same building model."
                    )

            else:
                # Single-panel ontology: keep original workflow untouched
                st.session_state['current_ontology_path'] = raw_ont_path
                st.session_state['active_ontology_panel'] = None
                st.session_state['active_ontology_key'] = None
                st.success("Ontology Loaded & Ready")

        except Exception as e:
            st.error(f"Error reading Ontology file: {e}")

        if st.button("Upload Different Ontology"):
            for key in ('sliced_ontology_path', 'current_ontology_path', 'raw_ontology_path'):
                path_to_rm = st.session_state.get(key)
                if path_to_rm and os.path.exists(path_to_rm):
                    try:
                        os.remove(path_to_rm)
                    except Exception:
                        pass
                st.session_state.pop(key, None)

            for key in ('active_ontology_panel', 'active_ontology_key', 'active_ontology_stats'):
                st.session_state.pop(key, None)

            load_ontology_graph.clear()
            st.rerun()

    else:
        ontology_file = st.file_uploader("Drop Ontology file here", type=['jsonld', 'ttl', 'rdf'])

        if ontology_file is not None:
            st.info("Processing Ontology...")

            file_extension = "." + ontology_file.name.split('.')[-1]
            with tempfile.NamedTemporaryFile(delete=False, suffix=file_extension) as tmp_file:
                tmp_file.write(ontology_file.getbuffer())
                st.session_state['raw_ontology_path'] = tmp_file.name
                st.session_state['current_ontology_path'] = tmp_file.name

            st.rerun()

# Check if both are loaded to give the green light
st.markdown("---")
if 'current_ifc_path' in st.session_state and 'current_ontology_path' in st.session_state:
    st.success("All systems ready! Please move to the DfMA Display page.")
elif 'current_ifc_path' in st.session_state:
    st.warning("Geometry loaded. Waiting for Ontology file...")
else:
    st.info("Please upload your project files above to begin.")

st.info("Download a Simple Sample .ifc file for a LGS panel:")

sample_file_path = os.path.join(os.path.dirname(__file__), "..", "load", "LGS_roof_flat_IFC4.ifc")

if os.path.exists(sample_file_path):
    with open(sample_file_path, "rb") as file:
        st.download_button(
            label="Download Sample LGS Wall (.ifc)",
            data=file,
            file_name="LGS_roof_flat_IFC4.ifc",
            mime="application/octet-stream"
        )








