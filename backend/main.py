"""
main.py — FastAPI application entry point.

All business logic lives in dedicated modules:
  config.py    — constants, dirs, shared clients
  history.py   — session history persistence
  models.py    — Pydantic request/response schemas
  pdf_utils.py — PDF text extraction & vision processing
  scraper.py   — multi-layer PDF escalation download
  search.py    — Firecrawl search & URL legitimacy filter
  ask.py       — RAG query pipeline (ChromaDB + LLM)
"""

import asyncio
import json
import os
import re
import uuid
from datetime import datetime
from typing import List

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from ask import rag_response, chroma_client
from config import UPLOAD_DIR
from history import read_history, write_history
from models import QueryRequest, SearchManual
from pdf_utils import build_text_chunks, get_page_texts, process_pdf_vision
from scraper import escalated_pdf_download
from search import search_firecrawl


# ── App setup ─────────────────────────────────────────────────────────────────

app = FastAPI(title="RAG JSON API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:8000"],
    allow_credentials=True,
    allow_headers=["*"],
    allow_methods=["*"],
)


# ── Helper: derive a safe ChromaDB collection name ────────────────────────────

def _collection_name(filename: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9]", "_", filename)
    return f"collection_{safe}"


# ── Routes ────────────────────────────────────────────────────────────────────

@app.post("/api/upload")
def upload_pdf(
    file: UploadFile = File(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
):
    """
    Accept a PDF upload, chunk and upsert its text into ChromaDB, then kick
    off vision processing as a background task.
    """
    if not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="PDFs only.")

    target_path = os.path.join(UPLOAD_DIR, file.filename)

    try:
        import shutil
        with open(target_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        collection_name = _collection_name(file.filename)

        page_texts = get_page_texts(target_path)
        background_tasks.add_task(process_pdf_vision, target_path, collection_name)

        documents, metadatas, ids = build_text_chunks(page_texts, file.filename)

        if documents:
            collection = chroma_client.get_or_create_collection(name=collection_name)
            collection.upsert(documents=documents, metadatas=metadatas, ids=ids)

        # Re-use an existing session for this collection, or mint a new one
        history = read_history()
        existing = next(
            (s for s in history["sessions"] if s["collection_name"] == collection_name),
            None,
        )
        session_id = existing["id"] if existing else str(uuid.uuid4())

        return {
            "collection_name": collection_name,
            "display_title": file.filename,
            "session_id": session_id,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        file.file.close()


@app.get("/api/download")
async def download_and_ingest(url: str, background_tasks: BackgroundTasks):
    """
    Attempt to download a PDF from *url* via the multi-layer escalation
    strategy, then ingest it into ChromaDB. Streams NDJSON progress events.
    """
    async def event_stream():
        try:
            pdf_content: bytes | None = None

            async for event in escalated_pdf_download(url):
                if event["status"] == "progress":
                    yield json.dumps({
                        "status": "progress",
                        "layer": event["layer"],
                        "message": event["message"],
                    }) + "\n"
                elif event["status"] == "success":
                    pdf_content = event["content"]

            if not pdf_content:
                raise HTTPException(
                    status_code=400,
                    detail={"message": "Failed to extract PDF.", "url": url},
                )

            yield json.dumps({
                "status": "progress",
                "layer": 4,
                "message": "Saving and vectorizing document...",
            }) + "\n"

            # Derive filename from URL
            filename = url.split("/")[-1]
            if not filename.endswith(".pdf"):
                filename = f"manual_{uuid.uuid4().hex[:8]}.pdf"

            target_path = os.path.join(UPLOAD_DIR, filename)
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None, lambda: open(target_path, "wb").write(pdf_content)
            )

            collection_name = _collection_name(filename)

            page_texts = await loop.run_in_executor(None, get_page_texts, target_path)
            background_tasks.add_task(process_pdf_vision, target_path, collection_name)

            documents, metadatas, ids = build_text_chunks(page_texts, filename)

            if documents:
                collection = chroma_client.get_or_create_collection(name=collection_name)
                await loop.run_in_executor(
                    None,
                    lambda: collection.upsert(documents=documents, metadatas=metadatas, ids=ids),
                )

            session_id = str(uuid.uuid4())

            yield json.dumps({
                "status": "complete",
                "collection_name": collection_name,
                "display_title": filename,
                "session_id": session_id,
            }) + "\n"

        except HTTPException as he:
            detail = he.detail
            if not isinstance(detail, dict):
                detail = {"message": str(detail)}
            yield json.dumps({
                "status": "error",
                "status_code": he.status_code,
                "detail": detail,
            }) + "\n"
        except Exception as e:
            yield json.dumps({
                "status": "error",
                "status_code": 500,
                "detail": {"message": str(e)},
            }) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.get("/api/pdf/{filename}")
async def get_pdf(filename: str):
    """Serve a previously ingested PDF file."""
    file_path = os.path.join(UPLOAD_DIR, filename)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="PDF not found")
    return FileResponse(file_path, media_type="application/pdf", filename=filename)


@app.post("/api/ask")
def ask_rag(payload: QueryRequest):
    """Answer a question against a ChromaDB collection and persist the exchange."""
    try:
        answer = rag_response(payload.question, payload.collection_name)

        if payload.session_id:
            history = read_history()
            session = next(
                (s for s in history["sessions"] if s["id"] == payload.session_id), None
            )

            if not session:
                session = {
                    "id": payload.session_id,
                    "pdf_name": payload.pdf_name
                    or payload.collection_name.replace("collection_", ""),
                    "collection_name": payload.collection_name,
                    "created_at": datetime.now().isoformat(),
                    "messages": [],
                }
                history["sessions"].append(session)

            session["messages"].append({
                "question": payload.question,
                "answer": answer,
                "timestamp": datetime.now().isoformat(),
            })
            write_history(history)

        return {"answer": answer}

    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/history")
def get_history():
    """Return all conversation sessions."""
    return read_history()


@app.get("/api/search", response_model=List[SearchManual])
def search_manuals(q: str):
    """Search for a product manual via Firecrawl."""
    return search_firecrawl(q)