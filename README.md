# Multimodal RAG Agent

A conversational AI application that lets you interact with PDF documents — whether uploaded locally or fetched automatically from the web. The system delivers accurate, cited answers using a hybrid query-routing architecture and a computer vision pipeline to extract and describe figures, floor plans, and diagrams embedded in your documents.

---

## Features

### 📄 Document Ingestion
- **Drag-and-Drop PDF Upload** — upload any local PDF directly from the browser.
- **Web Manual Search** — search for product manuals online via the integrated Firecrawl-powered search bar, filtering results to only trusted and legitimate sources.
- **Automated PDF Downloader** — a multi-layer escalation pipeline fetches PDFs from any URL:
  - **Layer 0** — Direct HTTP request (fastest path).
  - **Layer 2** — HTML parsing via BeautifulSoup to find embedded PDF links on a product/support page. Automatically picks the largest (most comprehensive) file found.
  - **Layer 3** — Domain-specific Playwright handlers for sites requiring JavaScript rendering (e.g. LG product pages: navigates UI, clicks the "Manuals & Software" tab, and captures the download).
  - **Robots.txt compliance** — all automated fetches respect `robots.txt` before crawling.
  - **CAPTCHA / Cloudflare detection** — if a human-verification wall is detected, the frontend is surfaced a "Manual Assist" link so the user can retrieve the document themselves.
  - **Streaming progress** — download and ingestion progress is streamed to the frontend via NDJSON so the user sees live layer-by-layer status updates.

### 🧠 RAG Pipeline
- **Hybrid Query Routing** — automatically classifies every query and selects the optimal retrieval strategy:
  - **Focused Mode** — vector similarity search in ChromaDB (top-k chunks) for precise, factual questions.
  - **Exhaustive Mode** — full document context scan for queries like "list all mentions of X" or "find every instance of Y".
  - **Summary Mode** — full document scan with a summary-oriented prompt for document overviews.
- **Per-page chunking** — text is split on a per-page basis using a `RecursiveCharacterTextSplitter`, preserving page-level metadata for accurate `[Page X]` citations in every answer.
- **Image artifact cleanup** — raw PNG reference strings are stripped from chunks before they are sent to the LLM.

### 🖼️ Vision-Augmented Context
- **Raster image extraction** — every embedded image is extracted, filtered for minimum size (≥ 80×80 px), and described by the Groq vision model.
- **Vector figure detection** — caption-anchored regions (`Figure X:` / `Fig. X`) are located and the area above the caption is rendered and described.
- **Full-page fallback** — pages with dense vector drawings but no captions (e.g. schematic-heavy pages with sparse text) are rendered in full and described.
- **Exhaustive visual descriptions** — the vision prompt is tuned to cover floor plans, architectural elevations, schematics, and general diagrams, including rooms, dimensions, fixtures, adjacency maps, labels, and annotations.
- **Background processing** — vision analysis is dispatched as a non-blocking FastAPI `BackgroundTask` so the chat interface is usable immediately after upload.

### 💬 Chat & Session Management
- **Persistent chat history** — all conversations are stored in a local `history.json` file and loaded in the sidebar on every session.
- **Session resumption** — re-uploading the same document reuses its existing session rather than creating a duplicate.
- **Page-cited answers** — every answer includes `[Page X]` references indicating exactly where in the document the information was found.

---

## Tech Stack

| **Layer** | **Tools** |
|---|---|
| Frontend | ReactJS, Vite, TailwindCSS |
| Backend | Python, FastAPI |
| PDF Processing | PyMuPDF (`fitz`), Langchain `RecursiveCharacterTextSplitter` |
| Web Scraping | `requests`, BeautifulSoup, Playwright |
| Web Search | Firecrawl API, `tldextract` |
| Vector Database | ChromaDB (persistent) |
| LLM API | Groq |
| Text model | `llama-3.3-70b-versatile` |
| Vision model | `meta-llama/llama-4-scout-17b-16e-instruct` |

---

## Getting Started

### Prerequisites
- [Node.js](https://nodejs.org/) (v18 or higher)
- [Python](https://www.python.org/) (v3.10 or higher)
- A [Groq API Key](https://console.groq.com/keys)
- A [Firecrawl API Key](https://www.firecrawl.dev/) *(required for web search and manual scraping)*
- Playwright browsers installed (required for JS-heavy sites):
  ```bash
  playwright install chromium
  ```

### Environment Variables

Create a `.env` file in the `backend/` directory:

```env
GROQ_API_KEY=your_groq_api_key_here
FIRECRAWL_API_KEY=your_firecrawl_api_key_here
```

### 1. Backend Setup

```bash
cd backend

# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Start the FastAPI server
uvicorn main:app --reload
```

The backend will run on `http://127.0.0.1:8000`.

### 2. Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Start the development server
npm run dev
```

The frontend will run on `http://localhost:5173`.

---

## Project Structure

```
basicrag/
├── backend/
│   ├── main.py          # FastAPI entry point & all API routes
│   ├── ask.py           # RAG query pipeline: query classification, ChromaDB retrieval, LLM prompting
│   ├── pdf_utils.py     # PDF text extraction, vision processing & ChromaDB upsert
│   ├── scraper.py       # Multi-layer PDF escalation downloader (HTTP → BS4 → Playwright)
│   ├── search.py        # Firecrawl web search & URL legitimacy filter
│   ├── config.py        # Shared constants, API clients, vision prompt, trusted hubs
│   ├── history.py       # Session history read/write helpers
│   ├── models.py        # Pydantic request/response schemas
│   ├── requirements.txt # Python dependencies
│   ├── data/            # Uploaded PDFs and history.json
│   └── chroma_db/       # ChromaDB vector storage (auto-generated)
├── frontend/
│   ├── src/             # React components, chat UI, sidebar, API client
│   ├── package.json
│   └── vite.config.ts
└── README.md
```

### API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/upload` | Upload and ingest a local PDF file |
| `GET` | `/api/download?url=<url>` | Fetch, download, and ingest a PDF from a URL (streaming NDJSON) |
| `GET` | `/api/pdf/{filename}` | Serve a previously ingested PDF |
| `POST` | `/api/ask` | Submit a question against an ingested document |
| `GET` | `/api/history` | Retrieve all saved chat sessions |
| `GET` | `/api/search?q=<query>` | Search for product manuals online |

---

## Usage

1. Open `http://localhost:5173` in your browser.
2. **Option A — Local PDF**: Drag and drop a `.pdf` file into the upload zone.
3. **Option B — Web Search**: Use the search bar to find a product manual. Select a result; the backend will attempt to download and ingest it automatically through the escalation layers.
4. The UI will show live progress during download and processing. Vision analysis runs in the background.
5. Once ready, ask questions in the chat. Specific factual queries, summary requests, and exhaustive list queries are all supported.
6. Use the sidebar to switch between or resume previous document sessions.

---
