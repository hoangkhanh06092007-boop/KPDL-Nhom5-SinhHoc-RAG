"""
Bước B4: Lõi xử lý RAG đa phương thức cho SGK Sinh học 6–12 (Kết nối tri thức).

Chức năng chính:
  1. Truy xuất Top-K đoạn kiến thức liên quan nhất từ ChromaDB (`sgk_sinh_kntt`),
     hỗ trợ lọc metadata theo `lop`, `chuong`, `bai`, `loai_du_lieu` (đã hợp nhất
     các biến thể tên bài như "Bài 2" và "Bài 2: Gene...").
  2. Trả lời câu hỏi bám sát SGK bằng `gemini-3.5-flash-lite` (tự động chuyển
     mô hình dự phòng `gemini-3.5-flash` nếu gặp lỗi 503/429), trích dẫn rõ
     `Lớp`, `Bài`, `Trang` và trả kèm đường dẫn ảnh minh hoạ + 3 câu hỏi gợi ý.
  3. Từ chối lịch sự khi câu hỏi nằm ngoài phạm vi Sinh học 6–12 (KNTT).
  4. Tạo bộ câu hỏi kiểm tra 3 dạng (`Trắc nghiệm nhiều lựa chọn`, `Đúng/Sai`,
     `Trả lời ngắn`) kèm đáp án và giải thích chuẩn SGK.
  5. Tóm tắt nhanh trọng tâm bài học hỗ trợ học sinh & giáo viên.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import chromadb
from PIL import Image
from google import genai
from google.genai import types


DEFAULT_EMBED_MODEL = "gemini-embedding-001"
DEFAULT_LLM_MODEL = "gemini-3.5-flash-lite"
FALLBACK_LLM_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
]
DEFAULT_COLLECTION = "sgk_sinh_kntt"
DEFAULT_EMBED_DIM = 768

_FAST_HTTP_OPTS = types.HttpOptions(
    timeout=25000,
    retry_options=types.HttpRetryOptions(attempts=1),
)
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}
_CHROMA_LOCK = threading.Lock()
_SHARED_COLLECTIONS: dict[tuple[str, str], Any] = {}


def get_shared_collection(db_dir: str | Path, collection_name: str = DEFAULT_COLLECTION):
    """Dùng chung 1 kết nối ChromaDB duy nhất theo thread-safe để tránh lỗi khóa SQLite khi gọi đồng thời."""
    key = (str(Path(db_dir).resolve()), collection_name)
    with _CHROMA_LOCK:
        if key not in _SHARED_COLLECTIONS:
            client = chromadb.PersistentClient(path=key[0])
            _SHARED_COLLECTIONS[key] = client.get_collection(name=collection_name)
        return _SHARED_COLLECTIONS[key]


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm > 0 else vec


def _repair_latex_escapes(json_str: str) -> str:
    """Bảo vệ lệnh LaTeX bị viết 1 dấu gạch chéo trong JSON (như \\text, \\times, \\to, \\rightarrow, \\frac, \\beta)."""
    return re.sub(
        r'(?<!\\)\\(text|times|to|rightarrow|leftarrow|leftrightarrow|frac|beta|alpha|gamma|delta|Delta|mu|rho|tau|nu|ne|neq|approx|le|ge|pm|cdot|sqrt|mathrm|mathbf)\b',
        r'\\\\\1',
        json_str,
    )


def _extract_json_block(text: str) -> Any:
    """Trích xuất JSON sạch từ câu trả lời của LLM và bảo toàn công thức LaTeX."""
    cleaned = (text or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if m:
        cleaned = m.group(1).strip()
    repaired = _repair_latex_escapes(cleaned)
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        obj_match = re.search(r"\{[\s\S]*\}", repaired)
        if obj_match:
            return json.loads(obj_match.group(0))
        raise


def _natural_sort_key(label: str):
    """Sắp xếp tự nhiên theo số (Chương 1, Chương 2, ..., Chương 10 / Bài 1, Bài 2, ...)."""
    s = (label or "").strip()
    is_review = 1 if s.lower().startswith("ôn tập") else 0
    m = re.search(r"(\d+)", s)
    return (is_review, int(m.group(1)) if m else 9999, s.lower())


def _chuong_base_key(chuong: str) -> str:
    """Rút khóa nhận diện chương ('Chương 5: Tiến hoá' / 'Chương 5: Bằng chứng...' -> 'chương 5')."""
    s = (chuong or "").strip()
    m = re.match(r"^(chương\s*\d+|chủ\s*đề\s*\d+)\b", s, flags=re.IGNORECASE)
    if m:
        return re.sub(r"\s+", " ", m.group(1).lower())
    return s.lower()


def _bai_base_key(bai: str) -> str:
    """Rút khóa nhận diện bài học ('Bài 2: Gene...' -> 'bài 2') để gom bí danh."""
    s = (bai or "").strip()
    m = re.match(r"^(bài\s*\d+)\b", s, flags=re.IGNORECASE)
    if m:
        return re.sub(r"\s+", " ", m.group(1).lower())
    return s.lower()


def _sanitize_image_path(raw_path: Any) -> str:
    val = str(raw_path or "").strip()
    if not val:
        return ""
    if val.lower() in {"không", "khong", "none", "null", "n/a", "khong co", "không có"}:
        return ""
    return val


def build_filter_tree_and_aliases(
    collection,
) -> tuple[
    dict[int, dict[str, list[str]]],
    dict[tuple[int | None, str], list[str]],
    dict[tuple[int | None, str], list[str]],
]:
    """Xây cây bộ lọc sạch (gộp trùng cả Chương N và Bài N, loại bỏ mục rỗng) và bảng ánh xạ bí danh."""
    res = collection.get(include=["metadatas"])
    raw_bai_by_lop: dict[tuple[int, str], set[str]] = {}
    raw_ch_by_lop: dict[tuple[int, str], set[str]] = {}
    tree_keys: dict[int, dict[str, set[str]]] = {}

    for m in res.get("metadatas") or []:
        lop = int(m.get("lop", 0) or 0)
        chuong = re.sub(r"\s+", " ", str(m.get("chuong", "") or "")).strip()
        bai = re.sub(r"\s+", " ", str(m.get("bai", "") or "")).strip()
        if lop <= 0:
            continue
        tree_keys.setdefault(lop, {})
        ckey = _chuong_base_key(chuong) if chuong else ""
        bkey = _bai_base_key(bai) if bai else ""
        if ckey:
            raw_ch_by_lop.setdefault((lop, ckey), set()).add(chuong)
            tree_keys[lop].setdefault(ckey, set())
        if bkey:
            raw_bai_by_lop.setdefault((lop, bkey), set()).add(bai)
            if ckey:
                tree_keys[lop][ckey].add(bkey)

    canon_ch: dict[tuple[int, str], str] = {}
    ch_aliases: dict[tuple[int | None, str], list[str]] = {}
    for (lop, ckey), variants in raw_ch_by_lop.items():
        sorted_vars = sorted(variants, key=lambda x: (-len(x), x))
        canon_ch[(lop, ckey)] = sorted_vars[0]
        all_vars = sorted(variants)
        for v in variants:
            ch_aliases[(lop, v.lower())] = all_vars
        ch_aliases[(lop, ckey)] = all_vars

    canon_bai: dict[tuple[int, str], str] = {}
    bai_aliases: dict[tuple[int | None, str], list[str]] = {}
    for (lop, bkey), variants in raw_bai_by_lop.items():
        sorted_vars = sorted(variants, key=lambda x: (-len(x), x))
        canon_bai[(lop, bkey)] = sorted_vars[0]
        all_vars = sorted(variants)
        for v in variants:
            bai_aliases[(lop, v.lower())] = all_vars
        bai_aliases[(lop, bkey)] = all_vars

    filters: dict[int, dict[str, list[str]]] = {}
    for lop in sorted(tree_keys.keys()):
        ch_map = tree_keys[lop]
        filters[lop] = {}
        sorted_ckeys = sorted(ch_map.keys(), key=lambda ck: _natural_sort_key(canon_ch.get((lop, ck), ck)))
        for ck in sorted_ckeys:
            ch_label = canon_ch.get((lop, ck), "").strip()
            if not ch_label:
                continue
            bais = [
                canon_bai[(lop, bk)].strip()
                for bk in ch_map[ck]
                if (lop, bk) in canon_bai and canon_bai[(lop, bk)].strip()
            ]
            filters[lop][ch_label] = sorted(set(bais), key=_natural_sort_key)

    return filters, bai_aliases, ch_aliases


def get_filter_options_from_db(
    db_dir: str | Path, collection_name: str = DEFAULT_COLLECTION
) -> dict[int, dict[str, list[str]]]:
    """Đọc cây bộ lọc trực tiếp từ ChromaDB mà không cần GEMINI_API_KEY."""
    col = get_shared_collection(db_dir, collection_name)
    filters, _, _ = build_filter_tree_and_aliases(col)
    return filters


class BiologyRAGEngine:
    def __init__(
        self,
        db_dir: str | Path,
        api_key: str | None = None,
        collection_name: str = DEFAULT_COLLECTION,
        embed_model: str = DEFAULT_EMBED_MODEL,
        llm_model: str = DEFAULT_LLM_MODEL,
        embed_dim: int = DEFAULT_EMBED_DIM,
        min_similarity: float = 0.48,
    ):
        self.db_dir = Path(db_dir)
        self.api_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
        if not self.api_key:
            raise EnvironmentError("Chưa thiết lập biến môi trường GEMINI_API_KEY.")

        self.embed_model = embed_model
        self.llm_model = llm_model
        self.embed_dim = embed_dim
        self.min_similarity = min_similarity

        self.genai_client = genai.Client(api_key=self.api_key, http_options=_FAST_HTTP_OPTS)
        self.collection = get_shared_collection(self.db_dir, collection_name)
        self._filters_cache, self._bai_aliases, self._ch_aliases = build_filter_tree_and_aliases(self.collection)

    def embed_query(self, query: str, max_retries: int = 3) -> list[float]:
        for attempt in range(1, max_retries + 1):
            try:
                cfg = types.EmbedContentConfig(
                    task_type="RETRIEVAL_QUERY",
                    output_dimensionality=self.embed_dim,
                )
                resp = self.genai_client.models.embed_content(
                    model=self.embed_model,
                    contents=[query],
                    config=cfg,
                )
                return l2_normalize(list(resp.embeddings[0].values))
            except Exception as e:
                err_str = str(e)
                m = re.search(r"retry in (\d+(?:\.\d+)?)s", err_str, re.IGNORECASE)
                wait_sec = (
                    min(15, int(math.ceil(float(m.group(1)))) + 1)
                    if ("429" in err_str and m)
                    else min(10, 2 * attempt)
                )
                if attempt == max_retries:
                    raise
                time.sleep(wait_sec)
        raise RuntimeError("Không thể tạo embedding cho câu hỏi.")

    def _generate_content(
        self,
        contents: Any,
        system_instruction: str,
        temperature: float = 0.2,
        json_mode: bool = False,
        max_retries: int = 1,
    ) -> str:
        ordered = [self.llm_model] + [m for m in FALLBACK_LLM_MODELS if m != self.llm_model]
        now = time.time()
        candidates = (
            [m for m in ordered if _MODEL_COOLDOWN_UNTIL.get(m, 0) <= now]
            + [m for m in ordered if _MODEL_COOLDOWN_UNTIL.get(m, 0) > now]
        )

        last_err: Exception | None = None
        for idx, model_name in enumerate(candidates):
            for attempt in range(1, max_retries + 1):
                try:
                    cfg_kwargs: dict[str, Any] = {
                        "system_instruction": system_instruction,
                        "temperature": temperature,
                    }
                    if json_mode:
                        cfg_kwargs["response_mime_type"] = "application/json"

                    resp = self.genai_client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    )
                    _MODEL_COOLDOWN_UNTIL.pop(model_name, None)
                    return (resp.text or "").strip()
                except Exception as e:
                    last_err = e
                    err_str = str(e)
                    is_transient = any(
                        code in err_str
                        for code in [
                            "503",
                            "UNAVAILABLE",
                            "429",
                            "RESOURCE_EXHAUSTED",
                            "timed out",
                            "Timeout",
                            "DEADLINE_EXCEEDED",
                        ]
                    )
                    if is_transient:
                        _MODEL_COOLDOWN_UNTIL[model_name] = time.time() + 90.0
                        if attempt < max_retries:
                            time.sleep(2 * attempt)
                    elif "404" in err_str or "NOT_FOUND" in err_str:
                        _MODEL_COOLDOWN_UNTIL[model_name] = time.time() + 600.0
                        break
                    else:
                        raise
            if idx < len(candidates) - 1:
                print(f"  [{model_name} tạm bận] Tự động chuyển dự phòng sang {candidates[idx + 1]}...")

        raise RuntimeError(f"Máy chủ Gemini đang quá tải, vui lòng thử lại sau ít giây ({last_err}).")

    def _generate_text(
        self,
        prompt: str,
        system_instruction: str,
        temperature: float = 0.2,
        json_mode: bool = False,
        max_retries: int = 1,
    ) -> str:
        return self._generate_content(
            contents=prompt,
            system_instruction=system_instruction,
            temperature=temperature,
            json_mode=json_mode,
            max_retries=max_retries,
        )

    @staticmethod
    def _prepare_pil_image(image_bytes: bytes, max_side: int = 1280) -> Image.Image:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            if max(rgb.size) > max_side:
                rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            return rgb

    def _expand_bai_variants(self, lop: int | None, bai: str) -> list[str]:
        raw = (bai or "").strip()
        if not raw:
            return []
        bkey = _bai_base_key(raw)
        if lop is not None:
            found = self._bai_aliases.get((int(lop), raw.lower())) or self._bai_aliases.get((int(lop), bkey))
            if found:
                return found
        else:
            collected: set[str] = set()
            for (l_key, k_str), vals in self._bai_aliases.items():
                if k_str in (raw.lower(), bkey):
                    collected.update(vals)
            if collected:
                return sorted(collected)
        return [raw]

    def _expand_ch_variants(self, lop: int | None, chuong: str) -> list[str]:
        raw = (chuong or "").strip()
        if not raw:
            return []
        ckey = _chuong_base_key(raw)
        if lop is not None:
            found = self._ch_aliases.get((int(lop), raw.lower())) or self._ch_aliases.get((int(lop), ckey))
            if found:
                return found
        return [raw]

    def _build_where_filter(
        self,
        lop: int | None = None,
        chuong: str | None = None,
        bai: str | None = None,
        loai_du_lieu: str | None = None,
    ) -> dict[str, Any] | None:
        clauses: list[dict[str, Any]] = []
        if lop is not None:
            clauses.append({"lop": int(lop)})
        if chuong:
            ch_vars = self._expand_ch_variants(lop, chuong)
            if len(ch_vars) == 1:
                clauses.append({"chuong": ch_vars[0]})
            elif len(ch_vars) > 1:
                clauses.append({"chuong": {"$in": ch_vars}})
        if bai:
            variants = self._expand_bai_variants(lop, bai)
            if len(variants) == 1:
                clauses.append({"bai": variants[0]})
            elif len(variants) > 1:
                clauses.append({"bai": {"$in": variants}})
        if loai_du_lieu:
            clauses.append({"loai_du_lieu": loai_du_lieu})

        if not clauses:
            return None
        if len(clauses) == 1:
            return clauses[0]
        return {"$and": clauses}

    def retrieve(
        self,
        query: str,
        top_k: int = 5,
        lop: int | None = None,
        chuong: str | None = None,
        bai: str | None = None,
        loai_du_lieu: str | None = None,
    ) -> list[dict[str, Any]]:
        q_vec = self.embed_query(query)
        where_filter = self._build_where_filter(
            lop=lop, chuong=chuong, bai=bai, loai_du_lieu=loai_du_lieu
        )
        res = self.collection.query(
            query_embeddings=[q_vec],
            n_results=top_k,
            where=where_filter,
            include=["documents", "metadatas", "distances"],
        )

        items: list[dict[str, Any]] = []
        ids = res["ids"][0] if res.get("ids") else []
        docs = res["documents"][0] if res.get("documents") else []
        metas = res["metadatas"][0] if res.get("metadatas") else []
        dists = res["distances"][0] if res.get("distances") else []

        for cid, doc, meta, dist in zip(ids, docs, metas, dists):
            sim = round(1.0 - float(dist), 4)
            items.append(
                {
                    "chunk_id": cid,
                    "similarity": sim,
                    "lop": meta.get("lop", 0),
                    "chuong": meta.get("chuong", ""),
                    "bai": meta.get("bai", ""),
                    "trang": meta.get("trang", ""),
                    "loai_du_lieu": meta.get("loai_du_lieu", ""),
                    "dang_cau_hoi": meta.get("dang_cau_hoi", ""),
                    "muc_do": meta.get("muc_do", ""),
                    "duong_dan_anh": _sanitize_image_path(meta.get("duong_dan_anh", "")),
                    "link_anh_drive": meta.get("link_anh_drive", ""),
                    "nguon": meta.get("nguon", ""),
                    "text": doc,
                    "snippet": doc.replace("\n", " ")[:260],
                }
            )
        return items

    def ask(
        self,
        question: str,
        top_k: int = 5,
        lop: int | None = None,
        chuong: str | None = None,
        bai: str | None = None,
        history: list[dict[str, str]] | None = None,
        image_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        pil_img = self._prepare_pil_image(image_bytes) if image_bytes else None
        visual_summary = ""
        retrieval_query = (question or "").strip()

        if pil_img is not None:
            # Nhịp 1 (Đa phương thức): Nhận diện nội dung Sinh học trong ảnh tải lên để tạo câu truy vấn SGK
            vision_sys = (
                "Bạn là chuyên gia Sinh học phổ thông lớp 6–12 (SGK Kết nối tri thức). "
                "Hãy quan sát ảnh người dùng gửi lên và trả về đúng JSON: "
                '{"is_biology": bool, "visual_summary": str, "search_query": str}. '
                "Trong đó `is_biology` = true nếu ảnh liên quan tới Sinh học/KHTN hoặc đề bài Sinh học; "
                "`visual_summary` tóm tắt ngắn gọn cấu trúc, nhãn chữ, câu hỏi hoặc hiện tượng trong ảnh; "
                "`search_query` là 1 câu truy vấn tiếng Việt súc tích để tìm đúng bài học trong SGK."
            )
            vision_prompt = (
                f"Câu hỏi kèm theo của người dùng: {retrieval_query or 'Hãy phân tích hình ảnh sinh học này.'}"
            )
            raw_v = self._generate_content(
                contents=[vision_prompt, pil_img],
                system_instruction=vision_sys,
                temperature=0.1,
                json_mode=True,
            )
            try:
                parsed_v = _extract_json_block(raw_v)
                is_bio_img = bool(parsed_v.get("is_biology", True))
                visual_summary = str(parsed_v.get("visual_summary", "")).strip()
                sq = str(parsed_v.get("search_query", "")).strip()
            except Exception:
                is_bio_img = True
                visual_summary = raw_v[:400]
                sq = ""

            if not is_bio_img:
                return {
                    "answer": (
                        "Xin lỗi, hình ảnh bạn tải lên dường như không thuộc phạm vi môn **Sinh học 10–12** "
                        "hoặc **KHTN 6–9 (Phân môn Sinh học) — bộ Kết nối tri thức**. "
                        "Bạn hãy tải sơ đồ, hình minh hoạ hoặc bài tập Sinh học để mình hỗ trợ nhé!"
                    ),
                    "is_out_of_scope": True,
                    "max_similarity": 0.0,
                    "sources": [],
                    "follow_ups": [
                        "Quá trình phiên mã ở Sinh học 12 diễn ra như thế nào?",
                        "Cấu tạo và chức năng của tế bào ở KHTN 6 gồm những thành phần nào?",
                        "Các quy luật di truyền của Mendel ở KHTN 9 có nội dung gì?",
                    ],
                }

            combined_q = " ".join(p for p in [retrieval_query, sq, visual_summary[:220]] if p).strip()
            retrieval_query = combined_q or "Kiến thức Sinh học SGK"

        sources = self.retrieve(
            query=retrieval_query, top_k=top_k, lop=lop, chuong=chuong, bai=bai
        )
        max_sim = max((s["similarity"] for s in sources), default=0.0)

        min_sim_threshold = 0.36 if pil_img is not None else self.min_similarity
        if not sources or max_sim < min_sim_threshold:
            return {
                "answer": (
                    "Xin lỗi, câu hỏi này nằm ngoài phạm vi kiến thức **SGK Sinh học 10–12** "
                    "và **KHTN 6–9 (Phân môn Sinh học) — bộ Kết nối tri thức với cuộc sống** "
                    "mà hệ thống đang hỗ trợ. Bạn hãy đặt câu hỏi liên quan đến bài học Sinh học lớp 6–12 nhé!"
                ),
                "is_out_of_scope": True,
                "max_similarity": max_sim,
                "sources": [],
                "follow_ups": [
                    "Quá trình phiên mã ở Sinh học 12 diễn ra như thế nào?",
                    "Cấu tạo và chức năng của tế bào ở KHTN 6 gồm những thành phần nào?",
                    "Các quy luật di truyền của Mendel ở KHTN 9 có nội dung gì?",
                ],
            }

        context_blocks = []
        for idx, s in enumerate(sources, start=1):
            book_label = f"KHTN {s['lop']} (Sinh học)" if int(s["lop"]) <= 9 else f"Sinh học {s['lop']}"
            header = f"[Nguồn {idx} | SGK {book_label} | {s['chuong']} | {s['bai']} | Trang {s['trang']}]"
            context_blocks.append(f"{header}\n{s['text']}")
        context_text = "\n\n---\n\n".join(context_blocks)

        hist_text = ""
        if history:
            recent = history[-4:]
            hist_lines = [
                f"{'Học sinh' if h.get('role') == 'user' else 'Trợ lý'}: {h.get('content', '')}"
                for h in recent
            ]
            hist_text = "Lịch sử hội thoại gần nhất:\n" + "\n".join(hist_lines) + "\n\n"

        system_instruction = (
            "Bạn là trợ lý học tập môn Sinh học (SGK KHTN 6–9 phân môn Sinh học và SGK Sinh học 10–12, "
            "bộ Kết nối tri thức với cuộc sống).\n"
            "QUY TẮC BẮT BUỘC:\n"
            "1. Chỉ trả lời dựa trên hình ảnh người dùng gửi kèm (nếu có) và các đoạn [Nguồn ...] được cung cấp. KHÔNG tự bịa kiến thức ngoài SGK.\n"
            "2. Nếu câu hỏi KHÔNG liên quan đến môn Sinh học 6–12 (ví dụ: Lịch sử, Địa lý, Toán học thuần tuý, "
            "thời tiết, tin tức, bóng đá, lập trình...) hoặc các đoạn [Nguồn] không đủ thông tin để trả lời, "
            "bắt buộc đặt `is_out_of_scope = true` và từ chối lịch sự, nhắc người dùng hỏi về Sinh học 6–12.\n"
            "3. Khi trả lời hợp lệ (`is_out_of_scope = false`), trình bày rõ ràng bằng tiếng Việt dễ hiểu, "
            "có thể dùng Markdown và công thức ngắn (ưu tiên viết rõ như `5' → 3'`, `7-Methylguanine`, hạn chế lệnh LaTeX phức tạp như `\\text{}`), "
            "và BẮT BUỘC trích dẫn nguồn ngay trong câu trả lời theo dạng: "
            "`[SGK Sinh học 12 – Bài 2, Trang 12]` hoặc `[SGK KHTN 6 – Bài 18, Trang 64]`.\n"
            "4. Đề xuất đúng 3 câu hỏi gợi ý tiếp theo liên quan trực tiếp đến bài học vừa trả lời.\n"
            "5. Trả về đúng định dạng JSON với 3 trường: "
            '`{"is_out_of_scope": bool, "answer": str, "follow_ups": [str, str, str]}`.'
        )

        visual_note = f"Phân tích sơ bộ hình ảnh đính kèm: {visual_summary}\n\n" if visual_summary else ""
        user_q_display = (question or "").strip() or "Hãy phân tích hình ảnh sinh học này và giải thích kiến thức SGK liên quan."
        prompt = (
            f"{hist_text}"
            f"{visual_note}"
            f"Các đoạn trích từ SGK:\n{context_text}\n\n"
            f"Câu hỏi của người dùng: {user_q_display}\n\n"
            "Hãy trả về kết quả JSON theo đúng quy tắc."
        )

        contents_payload: Any = [prompt, pil_img] if pil_img is not None else prompt
        raw = self._generate_content(
            contents=contents_payload,
            system_instruction=system_instruction,
            temperature=0.2,
            json_mode=True,
        )

        try:
            parsed = _extract_json_block(raw)
            is_oos = bool(parsed.get("is_out_of_scope", False))
            answer = str(parsed.get("answer", "")).strip()
            follow_ups = [str(x).strip() for x in parsed.get("follow_ups", []) if str(x).strip()][:3]
        except Exception:
            is_oos = False
            answer = raw
            follow_ups = []

        return {
            "answer": answer,
            "is_out_of_scope": is_oos,
            "max_similarity": max_sim,
            "sources": [] if is_oos else sources,
            "follow_ups": follow_ups,
        }

    def generate_quiz(
        self,
        lop: int,
        bai: str | None = None,
        topic: str | None = None,
        num_questions: int = 3,
        question_types: list[str] | None = None,
        muc_do: str | None = None,
    ) -> dict[str, Any]:
        q_types = question_types or [
            "Trắc nghiệm nhiều lựa chọn",
            "Đúng/Sai",
            "Trả lời ngắn",
        ]
        search_query = topic or (f"Sinh học lớp {lop} {bai}" if bai else f"Kiến thức trọng tâm Sinh học lớp {lop}")
        sources = self.retrieve(query=search_query, top_k=6, lop=lop, bai=bai)
        if not sources:
            sources = self.retrieve(query=search_query, top_k=6, lop=lop)

        context_blocks = [
            f"[Nguồn {i+1} | Lớp {s['lop']} | {s['bai']} | Trang {s['trang']} | Ảnh: {s['duong_dan_anh'] or ''}]\n{s['text']}"
            for i, s in enumerate(sources)
        ]
        context_text = "\n\n---\n\n".join(context_blocks)

        system_instruction = (
            "Bạn là giáo viên Sinh học biên soạn câu hỏi kiểm tra bám sát SGK Kết nối tri thức.\n"
            "Hãy tạo đúng số lượng câu hỏi được yêu cầu, CHỈ dựa trên các [Nguồn] cung cấp.\n"
            "Quy định 3 dạng câu hỏi (dùng đúng tên trong trường `dang_cau_hoi`):\n"
            "- `Trắc nghiệm nhiều lựa chọn`: `cac_phuong_an` có đúng 4 phương án dạng `[\"A. ...\", \"B. ...\", \"C. ...\", \"D. ...\"]`, `dap_an_dung` là chữ cái `A`/`B`/`C`/`D` kèm nội dung.\n"
            "- `Đúng/Sai`: `cac_phuong_an` gồm đúng `[\"Đúng\", \"Sai\"]`, `dap_an_dung` là `\"Đúng\"` hoặc `\"Sai\"`.\n"
            "- `Trả lời ngắn`: `cac_phuong_an` là `[]`, `dap_an_dung` là cụm từ/con số ngắn gọn chính xác.\n"
            "Trường `nguon_tham_khao`: BẮT BUỘC ghi rõ tên sách, bài và số trang cụ thể theo dạng `SGK Sinh học 12 – Bài 2, Trang 11` (tuyệt đối KHÔNG ghi chung chung kiểu `Nguồn 1`, `Nguồn 2`).\n"
            "Trường `duong_dan_anh`: chỉ điền đúng đường dẫn ảnh xuất hiện trong [Nguồn] nếu câu hỏi khai thác hình đó, nếu không thì để chuỗi rỗng `\"\"`.\n"
            "Trả về JSON dạng: "
            '`{"questions": [{"dang_cau_hoi": str, "muc_do": str, "cau_hoi": str, "cac_phuong_an": [str], '
            '"dap_an_dung": str, "giai_thich": str, "nguon_tham_khao": str, "duong_dan_anh": str}]}`.'
        )

        prompt = (
            f"Tạo đúng {num_questions} câu hỏi Sinh học Lớp {lop}"
            f"{f' ({bai})' if bai else ''}.\n"
            f"- Các dạng câu hỏi cần phủ: {', '.join(q_types)}.\n"
            f"- Mức độ ưu tiên: {muc_do or 'Phân bổ đều Nhận biết, Thông hiểu, Vận dụng'}.\n\n"
            f"Ngữ liệu SGK:\n{context_text}"
        )

        raw = self._generate_text(
            prompt=prompt,
            system_instruction=system_instruction,
            temperature=0.3,
            json_mode=True,
        )
        try:
            parsed = _extract_json_block(raw)
            questions = parsed.get("questions", [])
        except Exception:
            questions = []

        valid_imgs = {s["duong_dan_anh"] for s in sources if s.get("duong_dan_anh")}
        cleaned_questions = []
        for q in questions:
            item = dict(q)
            img_p = _sanitize_image_path(item.get("duong_dan_anh", ""))
            if img_p and valid_imgs and img_p not in valid_imgs:
                # Chấp nhận nếu khớp phần tên file
                base_lower = os.path.basename(img_p).lower()
                matched = next((v for v in valid_imgs if os.path.basename(v).lower() == base_lower), "")
                img_p = matched
            item["duong_dan_anh"] = img_p
            cleaned_questions.append(item)

        return {
            "lop": lop,
            "bai": bai or "Tổng hợp",
            "questions": cleaned_questions,
            "sources": sources,
        }

    def summarize_lesson(self, lop: int, bai: str) -> dict[str, Any]:
        sources = self.retrieve(
            query=f"Tóm tắt kiến thức trọng tâm {bai} lớp {lop}",
            top_k=6,
            lop=lop,
            bai=bai,
            loai_du_lieu="ly_thuyet",
        )
        if not sources:
            sources = self.retrieve(query=f"{bai} lớp {lop}", top_k=6, lop=lop, bai=bai)

        context_text = "\n\n---\n\n".join(
            f"[Trang {s['trang']}]\n{s['text']}" for s in sources
        )
        system_instruction = (
            "Bạn là giáo viên Sinh học. Hãy tóm tắt trọng tâm bài học thành các ý ngắn gọn, "
            "rõ ràng bằng Markdown (gồm: 1. Khái niệm cốt lõi, 2. Cơ chế / Quá trình chính, "
            "3. Điểm dễ nhầm lẫn & mẹo ghi nhớ), bám sát ngữ liệu SGK và ghi rõ số trang tham khảo."
        )
        answer = self._generate_text(
            prompt=f"Tóm tắt bài học Lớp {lop} - {bai}:\n\n{context_text}",
            system_instruction=system_instruction,
            temperature=0.2,
            json_mode=False,
        )
        return {"lop": lop, "bai": bai, "summary": answer, "sources": sources}

    def get_filter_options(self) -> dict[int, dict[str, list[str]]]:
        """Trả về cây bộ lọc {lop: {chuong: [bai, ...]}} phục vụ dropdown trên Web App."""
        return self._filters_cache


def run_demo(db_dir: Path):
    engine = BiologyRAGEngine(db_dir=db_dir)
    print(f"✅ Đã kết nối ChromaDB ({engine.collection.count()} vector).\n")
    r1 = engine.ask("Quá trình phiên mã diễn ra như thế nào?", lop=12)
    print("Trả lời:", r1["answer"][:300])


def main():
    parser = argparse.ArgumentParser(description="Kiểm thử lõi RAG SGK Sinh học 6–12 (Phần B4)")
    parser.add_argument("--db-dir", type=Path, required=True, help="Thư mục chroma_db")
    parser.add_argument("--demo", action="store_true", help="Chạy kiểm thử chuẩn B4")
    parser.add_argument("--ask", type=str, default=None, help="Đặt 1 câu hỏi bất kỳ")
    parser.add_argument("--lop", type=int, default=None, help="Lọc theo lớp (6..12)")
    args = parser.parse_args()

    if args.demo:
        run_demo(args.db_dir)
    elif args.ask:
        engine = BiologyRAGEngine(db_dir=args.db_dir)
        res = engine.ask(args.ask, lop=args.lop)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
