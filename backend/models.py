"""
models.py — Pydantic request/response models.
"""

from pydantic import BaseModel


class SearchManual(BaseModel):
    title: str
    url: str
    domain: str


class QueryRequest(BaseModel):
    question: str
    collection_name: str
    session_id: str | None = None
    pdf_name: str | None = None
