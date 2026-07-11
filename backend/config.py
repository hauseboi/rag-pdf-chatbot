import os
from openai import OpenAI

# ── Directory paths ──────────────────────────────────────────────────────────
UPLOAD_DIR = "./data"
HISTORY_FILE = "./data/history.json"

os.makedirs(UPLOAD_DIR, exist_ok=True)

# ── Groq vision client (shared across modules) ───────────────────────────────
groq_vision_client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.getenv("GROQ_API_KEY"),
)

# ── Vision prompt ─────────────────────────────────────────────────────────────
VISION_PROMPT = """You are analyzing a figure extracted from an architectural or technical document.

First state the figure type (floor plan, elevation rendering, schematic, diagram, etc.).

If this is a FLOOR PLAN or ARCHITECTURAL LAYOUT, describe exhaustively:
- Every labeled room and space, with its approximate position on the page (top-left, center-right, etc.)
- Every door symbol: which two spaces it connects, and swing direction if shown
- Every window symbol: which wall it sits in and its approximate position along that wall
- All built-in fixtures visible per room: toilets, sinks, bathtubs, showers, kitchen counters,
  islands, cabinets, pantry shelving, laundry appliances, stairs, columns
- Room adjacency map: which rooms share a wall or have a direct doorway connection
- Any dimensions or measurements labeled on the drawing
- Circulation paths: how you would walk from the entry through the home
- Any elements marked as optional, alternate, or upgrade (dashed lines, "OPT." labels, etc.)
- Garage bays, porch, patio, mud room, utility areas

If this is a RENDERED ELEVATION or EXTERIOR VIEW, describe:
- Architectural style, roofline shape, number of visible stories
- Exterior materials (stucco, siding, brick, etc.)
- Window count, shape, and placement per facade
- Garage doors: count and width
- Entry features: porch columns, steps, door style

For ALL figure types also note:
- Every text label, annotation, legend entry, and title visible
- Any north arrow, scale bar, or grid references

Be exhaustive. This description is the only representation of this figure in the knowledge base."""

# ── Caption scan margin (points below image bottom) ───────────────────────────
CAPTION_MARGIN = 60

# ── Trusted manual hubs ───────────────────────────────────────────────────────
TRUSTED_HUBS = {
    "manualslib.com",
    "manualsonline.com",
    "ifixit.com",
    "manualdirectory.com",
    "manualowl.com",
    "manualshelf.com",
}

# ── Text splitter settings ────────────────────────────────────────────────────
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
