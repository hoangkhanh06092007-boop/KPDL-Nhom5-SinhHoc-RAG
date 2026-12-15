"""
Bước B5: Backend FastAPI kết nối giao diện Web HTML/CSS/JS với lõi RAG (`scripts/rag_engine.py`).

Chạy cục bộ:
    uvicorn server:app --reload --port 8000

Truy cập:
    - Web App:          http://localhost:8000
    - Tài liệu API:     http://localhost:8000/docs
    - Ảnh SGK tĩnh:     http://localhost:8000/images/...
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scripts.rag_engine import BiologyRAGEngine

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
DB_DIR = Path(os.environ.get("CHROMA_DB_DIR", DATA_DIR / "chroma_db"))
IMAGE_DIR = Path(os.environ.get("IMAGE_DIR", DATA_DIR / "Image"))
WEB_DIR = BASE_DIR / "web"
FEEDBACK_FILE = DATA_DIR / "feedback.jsonl"

app = FastAPI(
    title="API Trợ lý Sinh học SGK 6–12 (KNTT) — Nhóm 5",
    description="Backend FastAPI phục vụ Web App HTML cho đồ án Khai phá dữ liệu.",
    version="1.0.0",
)

# Cho phép Frontend mở bằng Live Server / Antigravity preview gọi API thoải mái khi dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if IMAGE_DIR.exists():
    app.mount("/images", StaticFiles(directory=str(IMAGE_DIR)), name="images")

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

_engine_cache: dict[str, BiologyRAGEngine] = {}
_filters_cache: dict[int, dict[str, list[str]]] | None = None


def _get_engine(api_key_override: str | None = None) -> BiologyRAGEngine:
    key = (api_key_override or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        raise HTTPException(
            status_code=400,
            detail="Thiếu GEMINI_API_KEY. Hãy tạo file .env chứa GEMINI_API_KEY=... hoặc gửi qua header X-Gemini-Api-Key.",
        )
    if not DB_DIR.exists():
        raise HTTPException(
            status_code=500,
            detail=f"Không tìm thấy thư mục Vector DB tại '{DB_DIR}'. Hãy tải chroma_db từ Google Drive đặt vào data/chroma_db.",
        )
    if key not in _engine_cache:
        _engine_cache[key] = BiologyRAGEngine(db_dir=DB_DIR, api_key=key)
    return _engine_cache[key]


def _to_image_url(duong_dan_anh: str | None) -> str:
    """Chuyển 'Image/Lớp 12/STT12012.PNG' -> '/images/L%E1%BB%9Bp%2012/STT12012.PNG'."""
    raw = (duong_dan_anh or "").strip().replace("\\", "/")
    if not raw:
        return ""
    if raw.lower().startswith("image/"):
        raw = raw[6:]
    parts = [quote(p) for p in raw.split("/") if p]
    return "/images/" + "/".join(parts) if parts else ""


def _attach_image_urls(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched = []
    for s in sources:
        item = dict(s)
        item["image_url"] = _to_image_url(s.get("duong_dan_anh", ""))
        enriched.append(item)
    return enriched


# =========================
# Request Schemas
# =========================

class ChatMessage(BaseModel):
    role: str = Field(..., description="'user' hoặc 'assistant'")
    content: str


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1)
    lop: int | None = Field(None, ge=6, le=12)
    chuong: str | None = None
    bai: str | None = None
    top_k: int = Field(5, ge=1, le=10)
    history: list[ChatMessage] = Field(default_factory=list)


class QuizRequest(BaseModel):
    lop: int = Field(..., ge=6, le=12)
    bai: str | None = None
    topic: str | None = None
    num_questions: int = Field(5, ge=1, le=15)
    question_types: list[str] | None = None
    muc_do: str | None = None


class StudyHelperRequest(BaseModel):
    lop: int = Field(..., ge=6, le=12)
    bai: str = Field(..., min_length=1)


class FeedbackRequest(BaseModel):
    question: str
    answer: str
    rating: str = Field(..., description="'up' hoặc 'down'")
    comment: str | None = ""


# =========================
# Routes
# =========================

@app.get("/", include_in_schema=False)
def serve_home():
    index_file = WEB_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return JSONResponse(
        {
            "message": "Backend FastAPI đang chạy tốt! Hãy tạo file web/index.html hoặc xem tài liệu API tại /docs."
        }
    )


@app.get("/api/health")
def health_check(x_gemini_api_key: str | None = Header(default=None)):
    db_ok = DB_DIR.exists()
    img_ok = IMAGE_DIR.exists()
    vector_count = 0
    if db_ok and (x_gemini_api_key or os.environ.get("GEMINI_API_KEY")):
        try:
            vector_count = _get_engine(x_gemini_api_key).collection.count()
        except Exception:
            vector_count = 0
    return {
        "status": "ok",
        "chroma_db_found": db_ok,
        "image_dir_found": img_ok,
        "vector_count": vector_count,
    }


@app.get("/api/filters")
def get_filters(x_gemini_api_key: str | None = Header(default=None)):
    """Trả về cây bộ lọc {lop: {chuong: [bai, ...]}} cho dropdown."""
    global _filters_cache
    if _filters_cache is None:
        engine = _get_engine(x_gemini_api_key)
        _filters_cache = engine.get_filter_options()
    return {"filters": _filters_cache}


@app.post("/api/chat")
def chat_rag(req: ChatRequest, x_gemini_api_key: str | None = Header(default=None)):
    engine = _get_engine(x_gemini_api_key)
    res = engine.ask(
        question=req.question,
        top_k=req.top_k,
        lop=req.lop,
        chuong=req.chuong,
        bai=req.bai,
        history=[m.model_dump() for m in req.history],
    )
    res["sources"] = _attach_image_urls(res.get("sources", []))
    return res


@app.post("/api/quiz")
def generate_quiz(req: QuizRequest, x_gemini_api_key: str | None = Header(default=None)):
    engine = _get_engine(x_gemini_api_key)
    res = engine.generate_quiz(
        lop=req.lop,
        bai=req.bai,
        topic=req.topic,
        num_questions=req.num_questions,
        question_types=req.question_types,
        muc_do=req.muc_do,
    )
    res["sources"] = _attach_image_urls(res.get("sources", []))
    for q in res.get("questions", []):
        q["image_url"] = _to_image_url(q.get("duong_dan_anh", ""))
    return res


@app.post("/api/study-helper")
def study_helper(req: StudyHelperRequest, x_gemini_api_key: str | None = Header(default=None)):
    engine = _get_engine(x_gemini_api_key)
    res = engine.summarize_lesson(lop=req.lop, bai=req.bai)
    res["sources"] = _attach_image_urls(res.get("sources", []))
    return res


@app.post("/api/feedback")
def save_feedback(req: FeedbackRequest):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "rating": req.rating,
        "question": req.question,
        "answer": req.answer[:500],
        "comment": req.comment or "",
    }
    with FEEDBACK_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"status": "saved"}