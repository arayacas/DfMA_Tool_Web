import atexit
import os
import subprocess
import sys
import time
import urllib.request

import streamlit as st
import streamlit.components.v1 as components
from PIL import Image

# --- DYNAMIC PATH RESOLUTION ---
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.abspath(os.path.join(current_dir, ".."))
images_dir = os.path.join(current_dir, "..", "..", "Images")
ontology_app_dir = os.path.join(parent_dir, "ontology_app")

if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

import UI_Helpers

# --- PAGE SETUP ---
logo_path = os.path.join(images_dir, "smart_logo.jpeg")
try:
    logo_img = Image.open(logo_path)
except Exception:
    logo_img = None

st.set_page_config(
    layout="wide",
    page_title="Ontology Generator",
    page_icon=logo_img,
)

st.markdown(
    """
    <style>
    [data-testid="stSidebarNav"] span {
        font-size: 30px !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

lablogo_path = os.path.join(images_dir, "horizontal_smart.png")
try:
    UI_Helpers.add_floating_lab_logo(lablogo_path, url="https://rafiqahmads.com/")
except Exception:
    pass

FLASK_URL = "http://127.0.0.1:5000"
HEALTH_URL = f"{FLASK_URL}/health"


def is_flask_running() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=1) as resp:
            return resp.status == 200
    except Exception:
        return False


@st.cache_resource
def ensure_flask_server(app_dir: str):
    """Start the local Flask ontology server once and shut it down on exit."""
    if is_flask_running():
        return None

    app_script = os.path.join(app_dir, "app.py")
    if not os.path.exists(app_script):
        raise FileNotFoundError(f"Could not find Flask app at: {app_script}")

    # Do not redirect stdout/stderr to PIPE without reading, or long print logs
    # from engine.py will eventually block the server.
    proc = subprocess.Popen(
        [sys.executable, app_script],
        cwd=app_dir,
    )

    def _cleanup():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    atexit.register(_cleanup)

    # Wait up to 15 seconds for Flask to respond on /health
    for _ in range(30):
        if is_flask_running():
            return proc
        if proc.poll() is not None:
            raise RuntimeError("Ontology Flask server exited unexpectedly during startup.")
        time.sleep(0.5)

    raise TimeoutError("Ontology Flask server did not respond on port 5000 in time.")


# --- UI LAYOUT ---
st.title("Ontology Generator")
st.write("Upload a steel-panel IFC file below to generate its BIM Ontology (.ttl).")

st.sidebar.markdown("### Display Settings")
iframe_height = st.sidebar.slider("Viewer Height (px)", min_value=600, max_value=1400, value=900, step=50)
st.sidebar.markdown(f"[Open in full browser tab]({FLASK_URL})")

try:
    with st.spinner("Starting Ontology Generator service..."):
        ensure_flask_server(ontology_app_dir)

    components.iframe(FLASK_URL, height=iframe_height, scrolling=True)

except Exception as exc:
    st.error(f"Could not start the Ontology Generator: {exc}")
    st.info("Verify that 'flask' is installed in your virtual environment and that port 5000 is free.")