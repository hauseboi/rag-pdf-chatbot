"""
pdf_utils.py — PDF text extraction and vision (image/vector) processing.
"""

import os
import base64
import fitz  # PyMuPDF

from config import (
    CAPTION_MARGIN,
    VISION_PROMPT,
    groq_vision_client,
    CHUNK_SIZE,
    CHUNK_OVERLAP,
)
from langchain_text_splitters import RecursiveCharacterTextSplitter


# ── Caption helper ────────────────────────────────────────────────────────────

def get_caption(fitz_page, img_rect) -> str:
    """Return the text block immediately below *img_rect*, if any."""
    blocks = fitz_page.get_text("blocks")
    candidates = []
    for block in blocks:
        bx0, by0, bx1, by1, text, _, btype = block
        if btype != 0:
            continue
        if (img_rect.y1 <= by0 <= img_rect.y1 + CAPTION_MARGIN) or (
            img_rect.y0 >= by1 >= img_rect.y0 - CAPTION_MARGIN
        ):
            candidates.append((by0, text.strip()))

    if not candidates:
        return ""
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


# ── Vision / LLM description ──────────────────────────────────────────────────

def describe_crop(png_bytes: bytes) -> str:
    """Send a PNG image to the Groq vision model and return its description."""
    img_b64 = base64.b64encode(png_bytes).decode("utf-8")
    response = groq_vision_client.chat.completions.create(
        model="meta-llama/llama-4-scout-17b-16e-instruct",
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{img_b64}"},
                    },
                    {"type": "text", "text": VISION_PROMPT},
                ],
            }
        ],
        max_tokens=1000,
    )
    return response.choices[0].message.content


# ── Vector-figure region detection ───────────────────────────────────────────

def find_vector_figure_regions(fitz_page) -> list:
    """
    Locate caption blocks that start with 'Figure' or 'Fig.' and return the
    rectangular region *above* each caption (where the actual figure lives).
    """
    blocks = fitz_page.get_text("blocks")
    page_width = fitz_page.rect.width
    regions = []

    for block in blocks:
        x0, y0, x1, y1, text, _, btype = block
        if btype != 0:
            continue
        t = text.strip().lower()
        if t.startswith("figure") or t.startswith("fig."):
            margin = 10
            clip = fitz.Rect(0, max(0, y0 - 400), page_width, y0 - margin)
            if clip.height > 50:
                regions.append((clip, text.strip()))

    return regions


# ── Text extraction ───────────────────────────────────────────────────────────

def get_page_texts(file_path: str) -> list[str]:
    """Return a list of raw text strings, one per page."""
    doc = fitz.open(file_path)
    page_texts = []
    for page in doc:
        page_texts.append(page.get_text("text"))
    doc.close()
    return page_texts


def build_text_chunks(
    page_texts: list[str],
    source_filename: str,
) -> tuple[list[str], list[dict], list[str]]:
    """
    Split page texts into overlapping chunks and build ChromaDB-ready
    (documents, metadatas, ids) tuples.
    """
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        length_function=len,
        separators=["\n\n", "\n", " ", ""],
    )

    documents: list[str] = []
    metadatas: list[dict] = []
    ids: list[str] = []
    chunk_counter = 0

    for page_num, page_text in enumerate(page_texts, start=1):
        if not page_text.strip():
            continue
        for chunk in text_splitter.split_text(page_text):
            if chunk.strip():
                documents.append(chunk)
                ids.append(f"ID{chunk_counter}")
                metadatas.append({"source": source_filename, "page": page_num})
                chunk_counter += 1

    return documents, metadatas, ids


# ── Vision processing (background task) ──────────────────────────────────────

def process_pdf_vision(file_path: str, collection_name: str) -> None:
    """
    Extract and describe every raster image and vector figure in the PDF,
    then upsert them into ChromaDB as vision chunks.

    Designed to run as a background task — does NOT return anything.
    """
    # Import here to avoid a circular dependency at module load time
    from ask import chroma_client  # noqa: PLC0415

    doc = fitz.open(file_path)
    collection = chroma_client.get_or_create_collection(name=collection_name)

    for page_num in range(len(doc)):
        page = doc[page_num]
        images = page.get_images(full=True)

        injections: list[tuple[float, str]] = []

        # ── Raster image pass ─────────────────────────────────────────────────
        for img_info in images:
            xref = img_info[0]
            rects = page.get_image_rects(xref)
            if not rects:
                continue
            img_rect = rects[0]

            if img_rect.width < 80 or img_rect.height < 80:
                continue

            try:
                pix = fitz.Pixmap(doc, xref)
                if pix.colorspace and pix.colorspace.n > 3:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                png_bytes = pix.tobytes("png")

                caption = get_caption(page, img_rect)
                print(f"Page {page_num + 1} — describing figure: '{caption or 'untitled'}'")

                description = describe_crop(png_bytes)
                block = (
                    f"\n[Figure on page {page_num + 1}: {caption or 'Untitled figure'}]\n"
                    f"{description}\n"
                )
                injections.append((img_rect.y1, block))

            except Exception as e:
                print(f"Could not extract image on page {page_num + 1}: {e}")
                continue

        # ── Vector figure pass (caption-based) ───────────────────────────────
        figure_regions = find_vector_figure_regions(page)
        for clip_rect, caption in figure_regions:
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip_rect)
                png_bytes = pix.tobytes("png")

                if len(png_bytes) > 3.5 * 1024 * 1024:
                    print(f"Vector figure too large on page {page_num + 1}, skipping")
                    continue

                print(f"Page {page_num + 1} — vector figure: '{caption}'")
                description = describe_crop(png_bytes)
                block = f"\n[Figure on page {page_num + 1}: {caption}]\n{description}\n"
                injections.append((clip_rect.y1, block))

            except Exception as e:
                print(f"Could not render vector figure on page {page_num + 1}: {e}")
                continue

        # ── Upsert raster + vector injections ────────────────────────────────
        if injections:
            injections.sort(key=lambda x: x[0])
            for i, (_, block) in enumerate(injections):
                chunk_id = f"vision_p{page_num + 1}_f{i}"
                collection.upsert(
                    documents=[block],
                    metadatas=[{
                        "source": os.path.basename(file_path),
                        "type": "figure",
                        "page": page_num,
                    }],
                    ids=[chunk_id],
                )
                print(f"Vision chunk upserted — {chunk_id}")

        # ── Full-page fallback for vector-heavy pages without captions ────────
        # Fires when a page has many drawings but no "Figure X:" captions.
        # Guards against pages full of decorative lines (len(drawings) > 80
        # AND sparse text < 300 chars).
        page_text = page.get_text("text").strip()
        drawings = page.get_drawings()

        if not figure_regions and len(drawings) > 80 and len(page_text) < 300:
            try:
                mat = fitz.Matrix(2, 2)
                pix = page.get_pixmap(matrix=mat)
                png_bytes = pix.tobytes("png")

                # Downscale if the render is too large
                if len(png_bytes) > 3.5 * 1024 * 1024:
                    pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5))
                    png_bytes = pix.tobytes("png")

                print(
                    f"Page {page_num + 1} — vector content without captions, "
                    "rendering full page"
                )
                description = describe_crop(png_bytes)
                block = f"\n[Full page render, page {page_num + 1}]\n{description}\n"
                collection.upsert(
                    documents=[block],
                    metadatas=[{
                        "source": os.path.basename(file_path),
                        "type": "figure",
                        "page": page_num,
                    }],
                    ids=[f"vision_p{page_num + 1}_fullpage"],
                )
                print(f"Vision chunk upserted — vision_p{page_num + 1}_fullpage")

            except Exception as e:
                print(f"Full-page fallback failed on page {page_num + 1}: {e}")

    doc.close()
    print(f"Vision processing complete — {os.path.basename(file_path)}")
