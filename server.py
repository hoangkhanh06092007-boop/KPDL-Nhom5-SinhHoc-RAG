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

import base64
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import chromadb
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from scripts.rag_engine import (
    BiologyRAGEngine,
    DEFAULT_COLLECTION,
    get_filter_options_from_db,
    get_shared_collection,
)

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
DB_DIR = Path(os.environ.get("CHROMA_DB_DIR", DATA_DIR / "chroma_db"))
IMAGE_DIR = Path(os.environ.get("IMAGE_DIR", DATA_DIR / "Image"))
WEB_DIR = BASE_DIR / "web"
FEEDBACK_FILE = DATA_DIR / "feedback.jsonl"

WEB_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="API Trợ lý Sinh học SGK 6–12 (KNTT) — Nhóm 5",
    description="Backend FastAPI phục vụ Web App HTML cho đồ án Khai phá dữ liệu.",
    version="1.1.0",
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

app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

_engine_cache: dict[str, BiologyRAGEngine] = {}
_filters_cache: dict[int, dict[str, list[str]]] | None = None


def _get_engine(api_key_override: str | None = None) -> BiologyRAGEngine:
    key = (api_key_override or os.environ.get("GEMINI_API_KEY", "")).strip()
    if key == "dien_api_key_cua_ban_vao_day":
        key = ""
    if not key:
        raise HTTPException(
            status_code=400,
            detail="Thiếu GEMINI_API_KEY. Hãy tạo file .env chứa GEMINI_API_KEY=... hoặc nhập key trong mục Cài đặt trên Web.",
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
    """Chuyển 'Image/Lớp 12/STT12012.PNG' -> '/images/L%E1%BB%9Bp%2012/STT12012.PNG' (chỉ khi file tồn tại)."""
    raw = (duong_dan_anh or "").strip().replace("\\", "/")
    if not raw or raw.lower() in {"không", "khong", "none", "null", "n/a"}:
        return ""
    if raw.lower().startswith("image/"):
        raw = raw[6:]
    parts = [p for p in raw.split("/") if p]
    if not parts:
        return ""

    # Xác minh tệp tồn tại thực tế trong data/Image để tránh ảnh bị vỡ
    if IMAGE_DIR.exists():
        candidate = IMAGE_DIR.joinpath(*parts)
        if not candidate.is_file():
            # Thử đối chiếu không phân biệt hoa/thường phần đuôi file (.PNG/.png/.jpg)
            parent = candidate.parent
            if parent.is_dir():
                stem_lower = candidate.stem.lower()
                matched = next(
                    (f.name for f in parent.iterdir() if f.is_file() and f.stem.lower() == stem_lower),
                    None,
                )
                if matched:
                    parts[-1] = matched
                else:
                    return ""
            else:
                return ""

    return "/images/" + "/".join(quote(p) for p in parts)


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
    question: str = Field("", description="Câu hỏi văn bản (có thể để trống nếu có đính kèm ảnh)")
    lop: int | None = Field(None, ge=6, le=12)
    chuong: str | None = None
    bai: str | None = None
    top_k: int = Field(5, ge=1, le=10)
    history: list[ChatMessage] = Field(default_factory=list)
    image_base64: str | None = Field(None, description="Ảnh đính kèm dạng base64 hoặc data URL")
    image_mime: str | None = None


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
    key = (x_gemini_api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    api_key_ok = bool(key and key != "dien_api_key_cua_ban_vao_day")
    vector_count = 0
    if db_ok:
        try:
            col = get_shared_collection(DB_DIR, DEFAULT_COLLECTION)
            vector_count = col.count()
        except Exception:
            vector_count = 0
    return {
        "status": "ok",
        "chroma_db_found": db_ok,
        "image_dir_found": img_ok,
        "api_key_configured": api_key_ok,
        "vector_count": vector_count,
    }


@app.get("/api/filters")
def get_filters(x_gemini_api_key: str | None = Header(default=None)):
    """Trả về cây bộ lọc {lop: {chuong: [bai, ...]}} cho dropdown (không bắt buộc API key)."""
    global _filters_cache
    if _filters_cache is None:
        if not DB_DIR.exists():
            raise HTTPException(
                status_code=500,
                detail=f"Không tìm thấy thư mục Vector DB tại '{DB_DIR}'.",
            )
        _filters_cache = get_filter_options_from_db(DB_DIR)
    return {"filters": _filters_cache}


@app.post("/api/chat")
def chat_rag(req: ChatRequest, x_gemini_api_key: str | None = Header(default=None)):
    engine = _get_engine(x_gemini_api_key)
    img_bytes: bytes | None = None
    if req.image_base64:
        b64_payload = req.image_base64.split(",", 1)[-1].strip()
        try:
            img_bytes = base64.b64decode(b64_payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Ảnh đính kèm không hợp lệ: {exc}") from exc
        if len(img_bytes) > 12 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Ảnh đính kèm vượt quá giới hạn 12 MB.")

    if not req.question.strip() and img_bytes is None:
        raise HTTPException(status_code=400, detail="Vui lòng nhập câu hỏi hoặc tải lên một ảnh Sinh học.")

    try:
        res = engine.ask(
            question=req.question.strip(),
            top_k=req.top_k,
            lop=req.lop,
            chuong=req.chuong or None,
            bai=req.bai or None,
            history=[m.model_dump() for m in req.history],
            image_bytes=img_bytes,
        )
        res["sources"] = _attach_image_urls(res.get("sources", []))
        return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Lỗi xử lý câu hỏi RAG: {exc}") from exc


@app.post("/api/quiz")
def generate_quiz(req: QuizRequest, x_gemini_api_key: str | None = Header(default=None)):
    engine = _get_engine(x_gemini_api_key)
    try:
        res = engine.generate_quiz(
            lop=req.lop,
            bai=req.bai or None,
            topic=req.topic or None,
            num_questions=req.num_questions,
            question_types=req.question_types,
            muc_do=req.muc_do or None,
        )
        res["sources"] = _attach_image_urls(res.get("sources", []))
        for q in res.get("questions", []):
            q["image_url"] = _to_image_url(q.get("duong_dan_anh", ""))
        return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Lỗi tạo bài kiểm tra: {exc}") from exc


@app.post("/api/study-helper")
def study_helper(req: StudyHelperRequest, x_gemini_api_key: str | None = Header(default=None)):
    engine = _get_engine(x_gemini_api_key)
    try:
        res = engine.summarize_lesson(lop=req.lop, bai=req.bai)
        res["sources"] = _attach_image_urls(res.get("sources", []))
        return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Lỗi tóm tắt bài học: {exc}") from exc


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
