"""
Bước B4: Lõi xử lý RAG đa phương thức cho SGK Sinh học 6–12 (Kết nối tri thức).

Chức năng chính:
  1. Truy xuất Top-K đoạn kiến thức liên quan nhất từ ChromaDB (`sgk_sinh_kntt`),
     hỗ trợ lọc metadata theo `lop`, `chuong`, `bai`, `loai_du_lieu`.
  2. Trả lời câu hỏi bám sát SGK bằng `gemini-3.5-flash-lite`, trích dẫn rõ
     `Lớp`, `Bài`, `Trang` và trả kèm đường dẫn ảnh minh hoạ + 3 câu hỏi gợi ý.
  3. Từ chối lịch sự khi câu hỏi nằm ngoài phạm vi Sinh học 6–12 (KNTT).
  4. Tạo bộ câu hỏi kiểm tra 3 dạng (`Trắc nghiệm nhiều lựa chọn`, `Đúng/Sai`,
     `Trả lời ngắn`) kèm đáp án và giải thích chuẩn SGK.
  5. Tóm tắt nhanh trọng tâm bài học hỗ trợ học sinh & giáo viên.

Module này vừa chạy kiểm thử trực tiếp trên Colab (`--demo`), vừa được import
trực tiếp vào `server.py` (FastAPI) cho Web App HTML ở Bước 4.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

import chromadb
from google import genai
from google.genai import types


DEFAULT_EMBED_MODEL = "gemini-embedding-001"
DEFAULT_LLM_MODEL = "gemini-3.5-flash-lite"
DEFAULT_COLLECTION = "sgk_sinh_kntt"
DEFAULT_EMBED_DIM = 768


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm > 0 else vec


def _extract_json_block(text: str) -> Any:
    """Trích xuất JSON sạch từ câu trả lời của LLM (kể cả khi bọc trong ```json ... ```)."""
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if m:
        cleaned = m.group(1).strip()
    return json.loads(cleaned)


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
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key:
            raise EnvironmentError("Chưa thiết lập biến môi trường GEMINI_API_KEY.")

        self.embed_model = embed_model
        self.llm_model = llm_model
        self.embed_dim = embed_dim
        self.min_similarity = min_similarity

        self.genai_client = genai.Client(api_key=self.api_key)
        self.chroma_client = chromadb.PersistentClient(path=str(self.db_dir))
        self.collection = self.chroma_client.get_collection(name=collection_name)

    def embed_query(self, query: str, max_retries: int = 5) -> list[float]:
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
                    int(math.ceil(float(m.group(1)))) + 2
                    if ("429" in err_str and m)
                    else min(60, 4 * attempt)
                )
                if attempt == max_retries:
                    raise
                time.sleep(wait_sec)
        raise RuntimeError("Không thể tạo embedding cho câu hỏi.")

    def _generate_text(
        self,
        prompt: str,
        system_instruction: str,
        temperature: float = 0.2,
        json_mode: bool = False,
        max_retries: int = 5,
    ) -> str:
        for attempt in range(1, max_retries + 1):
            try:
                cfg_kwargs: dict[str, Any] = {
                    "system_instruction": system_instruction,
                    "temperature": temperature,
                }
                if json_mode:
                    cfg_kwargs["response_mime_type"] = "application/json"

                resp = self.genai_client.models.generate_content(
                    model=self.llm_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                return (resp.text or "").strip()
            except Exception as e:
                err_str = str(e)
                wait_sec = min(60, 5 * attempt)
                if attempt == max_retries:
                    raise
                print(f"  [Lỗi LLM lần {attempt}/{max_retries}]: chờ {wait_sec}s... ({err_str[:120]})")
                time.sleep(wait_sec)
        raise RuntimeError("Không thể sinh câu trả lời từ Gemini.")

    @staticmethod
    def _build_where_filter(
        lop: int | None = None,
        chuong: str | None = None,
        bai: str | None = None,
        loai_du_lieu: str | None = None,
    ) -> dict[str, Any] | None:
        clauses: list[dict[str, Any]] = []
        if lop is not None:
            clauses.append({"lop": int(lop)})
        if chuong:
            clauses.append({"chuong": chuong})
        if bai:
            clauses.append({"bai": bai})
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
                    "duong_dan_anh": meta.get("duong_dan_anh", ""),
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
    ) -> dict[str, Any]:
        sources = self.retrieve(
            query=question, top_k=top_k, lop=lop, chuong=chuong, bai=bai
        )
        max_sim = max((s["similarity"] for s in sources), default=0.0)

        if not sources or max_sim < self.min_similarity:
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
            "1. Chỉ trả lời dựa trên các đoạn [Nguồn ...] được cung cấp. KHÔNG tự bịa kiến thức ngoài SGK.\n"
            "2. Nếu câu hỏi KHÔNG liên quan đến môn Sinh học 6–12 (ví dụ: Lịch sử, Địa lý, Toán học thuần tuý, "
            "thời tiết, tin tức, bóng đá, lập trình...) hoặc các đoạn [Nguồn] không đủ thông tin để trả lời, "
            "bắt buộc đặt `is_out_of_scope = true` và từ chối lịch sự, nhắc người dùng hỏi về Sinh học 6–12.\n"
            "3. Khi trả lời hợp lệ (`is_out_of_scope = false`), trình bày rõ ràng bằng tiếng Việt dễ hiểu, "
            "và BẮT BUỘC trích dẫn nguồn ngay trong câu trả lời theo dạng: `[SGK Sinh học 12 – Bài 2, Trang 12]` "
            "hoặc `[SGK KHTN 6 – Bài 18, Trang 64]`.\n"
            "4. Đề xuất đúng 3 câu hỏi gợi ý tiếp theo liên quan trực tiếp đến bài học vừa trả lời.\n"
            "5. Trả về đúng định dạng JSON với 3 trường: "
            '`{"is_out_of_scope": bool, "answer": str, "follow_ups": [str, str, str]}`.'
        )

        prompt = (
            f"{hist_text}"
            f"Các đoạn trích từ SGK:\n{context_text}\n\n"
            f"Câu hỏi của người dùng: {question}\n\n"
            "Hãy trả về kết quả JSON theo đúng quy tắc."
        )

        raw = self._generate_text(
            prompt=prompt,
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
            f"[Nguồn {i+1} | Lớp {s['lop']} | {s['bai']} | Trang {s['trang']} | Ảnh: {s['duong_dan_anh'] or 'Không'}]\n{s['text']}"
            for i, s in enumerate(sources)
        ]
        context_text = "\n\n---\n\n".join(context_blocks)

        system_instruction = (
            "Bạn là giáo viên Sinh học biên soạn câu hỏi kiểm tra bám sát SGK Kết nối tri thức.\n"
            "Hãy tạo đúng số lượng câu hỏi được yêu cầu, CHỈ dựa trên các [Nguồn] cung cấp.\n"
            "Quy định 3 dạng câu hỏi:\n"
            "- `Trắc nghiệm nhiều lựa chọn`: có đúng 4 phương án A, B, C, D trong `cac_phuong_an`.\n"
            "- `Đúng/Sai`: `cac_phuong_an` gồm `[\"Đúng\", \"Sai\"]` (hoặc 4 mệnh đề nhỏ a, b, c, d kèm đáp án rõ ràng).\n"
            "- `Trả lời ngắn`: `cac_phuong_an` là danh sách rỗng `[]`, `dap_an_dung` ngắn gọn chính xác.\n"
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
            temperature=0.35,
            json_mode=True,
        )
        try:
            parsed = _extract_json_block(raw)
            questions = parsed.get("questions", [])
        except Exception:
            questions = []

        return {
            "lop": lop,
            "bai": bai or "Tổng hợp",
            "questions": questions,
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
            "dễ nhớ cho học sinh ôn thi (gồm: Khái niệm cốt lõi, Cơ chế/Quá trình chính, "
            "Điểm hay nhầm lẫn), bám sát ngữ liệu SGK và ghi rõ số trang tham khảo."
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
        res = self.collection.get(include=["metadatas"])
        tree: dict[int, dict[str, set[str]]] = {}
        for m in res.get("metadatas") or []:
            lop = int(m.get("lop", 0) or 0)
            chuong = str(m.get("chuong", "")).strip()
            bai = str(m.get("bai", "")).strip()
            if lop <= 0:
                continue
            tree.setdefault(lop, {})
            if chuong:
                tree[lop].setdefault(chuong, set())
                if bai:
                    tree[lop][chuong].add(bai)

        def bai_sort_key(b: str):
            m = re.search(r"(\d+)", b)
            return (int(m.group(1)) if m else 999, b)

        return {
            lop: {ch: sorted(bais, key=bai_sort_key) for ch, bais in sorted(chs.items())}
            for lop, chs in sorted(tree.items())
        }


def run_demo(db_dir: Path):
    engine = BiologyRAGEngine(db_dir=db_dir)
    print(f"✅ Đã kết nối ChromaDB ({engine.collection.count()} vector).\n")

    print("=" * 70)
    print("🧪 TEST 1: Hỏi đáp trong SGK (Lớp 12)")
    r1 = engine.ask("Quá trình phiên mã diễn ra như thế nào?", lop=12)
    print(f"Out of scope: {r1['is_out_of_scope']} | Max sim: {r1['max_similarity']}")
    print("Trả lời:\n", r1["answer"])
    print("Nguồn top-3:")
    for s in r1["sources"][:3]:
        print(f"  - [{s['similarity']}] Lớp {s['lop']} | {s['bai']} | Trang {s['trang']} | Ảnh: {s['duong_dan_anh']}")
    print("Gợi ý tiếp theo:", r1["follow_ups"])

    print("\n" + "=" * 70)
    print("🧪 TEST 2: Từ chối câu hỏi ngoài phạm vi Sinh học 6–12")
    r2 = engine.ask("Thủ đô của nước Pháp là gì và đội nào vô địch World Cup 2022?")
    print(f"Out of scope: {r2['is_out_of_scope']} | Max sim: {r2['max_similarity']}")
    print("Trả lời:\n", r2["answer"])

    print("\n" + "=" * 70)
    print("🧪 TEST 3: Sinh 3 câu hỏi kiểm tra đủ 3 dạng (Lớp 12 - Bài 2)")
    r3 = engine.generate_quiz(lop=12, bai="Bài 2", num_questions=3)
    for idx, q in enumerate(r3["questions"], start=1):
        print(f"  Câu {idx} [{q.get('dang_cau_hoi')} | {q.get('muc_do')}]: {q.get('cau_hoi')}")
        if q.get("cac_phuong_an"):
            print("    Phương án:", q.get("cac_phuong_an"))
        print("    Đáp án:", q.get("dap_an_dung"))
        print("    Nguồn:", q.get("nguon_tham_khao"))


def main():
    parser = argparse.ArgumentParser(description="Kiểm thử lõi RAG SGK Sinh học 6–12 (Phần B4)")
    parser.add_argument("--db-dir", type=Path, required=True, help="Thư mục chroma_db")
    parser.add_argument("--demo", action="store_true", help="Chạy 3 kịch bản test chuẩn B4")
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