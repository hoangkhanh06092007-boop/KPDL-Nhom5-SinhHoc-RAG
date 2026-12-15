"""
Bước B4: Đánh giá định lượng hệ thống RAG trên >= 50 câu hỏi kiểm thử phủ đủ 7 lớp (6–12).

Chỉ số đánh giá (theo đúng yêu cầu học phần):
  - Hit Rate@1, Hit Rate@3, Hit Rate@5 (tỷ lệ truy xuất đúng Bài & Lớp SGK trong Top-K)
  - MRR@5 (Mean Reciprocal Rank — xếp hạng trung bình nghịch đảo)
  - Tỷ lệ từ chối đúng trên bộ câu hỏi ngoài phạm vi (Out-of-Scope Refusal Rate)

Phương pháp đánh giá khách quan (chống rò rỉ dữ liệu):
  - Lấy mẫu phân tầng 10 câu hỏi/lớp (tổng 70 câu hỏi trải đều 7 lớp 6–12, 3 dạng câu hỏi,
    3 mức độ) từ file Excel chuẩn hoá 811 mẫu.
  - Truy vấn CHỈ trên tập chunk lý thuyết SGK (`loai_du_lieu == 'ly_thuyet'`) để đảm bảo
    không tự khớp lại chính câu hỏi đó (zero data leakage).
  - Kiểm tra cả 2 chế độ:
      (1) Tìm kiếm có lọc theo Lớp (`lop_filter`) — mô phỏng học sinh chọn lớp trên Web App.
      (2) Tìm kiếm toàn kho 7 lớp (không lọc) — đánh giá độ chính xác thuần của Embedding.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import re
import time
from collections import defaultdict
from pathlib import Path

import chromadb
import openpyxl
from google import genai
from google.genai import types


OUT_OF_SCOPE_QUERIES = [
    "Thủ đô của nước Pháp là gì và tháp Eiffel cao bao nhiêu mét?",
    "Hãy giải phương trình bậc hai x^2 - 5x + 6 = 0.",
    "Chiến thắng Điện Biên Phủ diễn ra vào ngày tháng năm nào?",
    "Cách nấu phở bò Hà Nội ngon tại nhà như thế nào?",
    "Giá vàng SJC hôm nay tại TP. Hồ Chí Minh là bao nhiêu?",
]


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm > 0 else vec


def normalize_bai(bai_str: str) -> str:
    m = re.search(r"bài\s*(\d+)", str(bai_str or "").lower())
    return f"bài {int(m.group(1))}" if m else str(bai_str or "").strip().lower()


def load_stratified_queries(qa_excel: Path, per_grade: int = 10, seed: int = 42) -> list[dict]:
    wb = openpyxl.load_workbook(str(qa_excel), data_only=True)
    ws = wb["TongHop_811Mau"] if "TongHop_811Mau" in wb.sheetnames else wb.active
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    idx = {h: i + 1 for i, h in enumerate(headers)}

    by_grade: dict[int, list[dict]] = defaultdict(list)
    for r in range(2, ws.max_row + 1):
        lop_raw = ws.cell(r, idx["Lớp"]).value
        q_text = str(ws.cell(r, idx["Câu hỏi"]).value or "").strip()
        bai = str(ws.cell(r, idx["Bài"]).value or "").strip()
        trang = str(ws.cell(r, idx["Trang"]).value or "").strip()
        dang = str(ws.cell(r, idx["Dạng câu hỏi"]).value or "").strip()
        muc_do = str(ws.cell(r, idx["Mức độ"]).value or "").strip()
        if not lop_raw or not q_text or not bai:
            continue
        lop = int(str(lop_raw).strip())
        by_grade[lop].append(
            {
                "lop": lop,
                "bai": bai,
                "bai_norm": normalize_bai(bai),
                "trang": trang,
                "dang_cau_hoi": dang,
                "muc_do": muc_do,
                "query": q_text,
            }
        )

    rng = random.Random(seed)
    selected: list[dict] = []
    for lop in sorted(by_grade.keys()):
        pool = by_grade[lop]
        rng.shuffle(pool)
        # Ưu tiên lấy đa dạng các Bài khác nhau trong mỗi lớp
        picked: list[dict] = []
        seen_bai = set()
        for item in pool:
            if item["bai_norm"] not in seen_bai:
                picked.append(item)
                seen_bai.add(item["bai_norm"])
            if len(picked) >= per_grade:
                break
        if len(picked) < per_grade:
            for item in pool:
                if item not in picked:
                    picked.append(item)
                if len(picked) >= per_grade:
                    break
        selected.extend(picked[:per_grade])
    return selected


def embed_queries_batch(
    client: genai.Client,
    texts: list[str],
    model_name: str = "gemini-embedding-001",
    dim: int = 768,
    batch_size: int = 15,
    sleep_sec: float = 4.0,
) -> list[list[float]]:
    all_vecs: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        for attempt in range(1, 6):
            try:
                cfg = types.EmbedContentConfig(
                    task_type="RETRIEVAL_QUERY",
                    output_dimensionality=dim,
                )
                resp = client.models.embed_content(
                    model=model_name,
                    contents=batch,
                    config=cfg,
                )
                all_vecs.extend(l2_normalize(list(e.values)) for e in resp.embeddings)
                break
            except Exception as e:
                err_str = str(e)
                m = re.search(r"retry in (\d+(?:\.\d+)?)s", err_str, re.IGNORECASE)
                wait_sec = int(math.ceil(float(m.group(1)))) + 3 if ("429" in err_str and m) else 65
                print(f"  [Chờ rate limit lần {attempt}/5]: {wait_sec}s...")
                time.sleep(wait_sec)
        if start + batch_size < len(texts):
            time.sleep(sleep_sec)
    return all_vecs


def evaluate_mode(collection, queries: list[dict], q_vecs: list[list[float]], use_lop_filter: bool):
    details = []
    per_grade = defaultdict(lambda: {"n": 0, "hit1": 0, "hit3": 0, "hit5": 0, "mrr": 0.0})

    for q, vec in zip(queries, q_vecs):
        if use_lop_filter:
            where = {"$and": [{"loai_du_lieu": "ly_thuyet"}, {"lop": q["lop"]}]}
        else:
            where = {"loai_du_lieu": "ly_thuyet"}

        res = collection.query(
            query_embeddings=[vec],
            n_results=5,
            where=where,
            include=["metadatas", "distances"],
        )
        metas = res["metadatas"][0] if res.get("metadatas") else []
        dists = res["distances"][0] if res.get("distances") else []

        rank = None
        top_preds = []
        for idx, (m, d) in enumerate(zip(metas, dists), start=1):
            p_lop = int(m.get("lop", 0) or 0)
            p_bai = normalize_bai(m.get("bai", ""))
            sim = round(1.0 - float(d), 4)
            top_preds.append(f"L{p_lop}-{m.get('bai', '')}(tr.{m.get('trang', '')},sim={sim})")
            if rank is None and p_lop == q["lop"] and p_bai == q["bai_norm"]:
                rank = idx

        hit1 = 1 if rank == 1 else 0
        hit3 = 1 if (rank is not None and rank <= 3) else 0
        hit5 = 1 if (rank is not None and rank <= 5) else 0
        rr = (1.0 / rank) if rank is not None else 0.0

        g = per_grade[q["lop"]]
        g["n"] += 1
        g["hit1"] += hit1
        g["hit3"] += hit3
        g["hit5"] += hit5
        g["mrr"] += rr

        details.append(
            {
                "mode": "loc_theo_lop" if use_lop_filter else "toan_kho_7_lop",
                "lop": q["lop"],
                "bai_dung": q["bai"],
                "trang_dung": q["trang"],
                "dang_cau_hoi": q["dang_cau_hoi"],
                "muc_do": q["muc_do"],
                "query": q["query"],
                "rank": rank or 0,
                "hit_at_5": hit5,
                "rr": round(rr, 4),
                "top_5_predictions": " | ".join(top_preds),
            }
        )

    n = len(queries)
    summary = {
        "total_queries": n,
        "hit_rate_at_1": round(sum(d["rank"] == 1 for d in details) / n, 4),
        "hit_rate_at_3": round(sum(1 <= d["rank"] <= 3 for d in details) / n, 4),
        "hit_rate_at_5": round(sum(d["hit_at_5"] for d in details) / n, 4),
        "mrr_at_5": round(sum(d["rr"] for d in details) / n, 4),
        "by_grade": {
            str(lop): {
                "n": g["n"],
                "hit_rate_at_1": round(g["hit1"] / g["n"], 4),
                "hit_rate_at_3": round(g["hit3"] / g["n"], 4),
                "hit_rate_at_5": round(g["hit5"] / g["n"], 4),
                "mrr_at_5": round(g["mrr"] / g["n"], 4),
            }
            for lop, g in sorted(per_grade.items())
        },
    }
    return summary, details


def main():
    parser = argparse.ArgumentParser(description="Đánh giá Hit Rate@5 và MRR hệ thống RAG (Phần B4)")
    parser.add_argument("--db-dir", type=Path, required=True, help="Thư mục chroma_db")
    parser.add_argument("--qa-excel", type=Path, required=True, help="File Excel 811 câu hỏi chuẩn hoá")
    parser.add_argument("--out-dir", type=Path, default=Path("eval_output"), help="Thư mục lưu kết quả JSON & CSV")
    parser.add_argument("--per-grade", type=int, default=10, help="Số câu kiểm thử mỗi lớp (10 x 7 = 70 câu >= 50)")
    parser.add_argument("--collection", type=str, default="sgk_sinh_kntt", help="Tên collection")
    parser.add_argument("--embed-model", type=str, default="gemini-embedding-001", help="Model embedding")
    parser.add_argument("--min-sim", type=float, default=0.48, help="Ngưỡng từ chối câu hỏi ngoài phạm vi")
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError("Chưa thiết lập biến môi trường GEMINI_API_KEY.")

    queries = load_stratified_queries(args.qa_excel, per_grade=args.per_grade)
    print(f"📋 Đã lấy mẫu phân tầng {len(queries)} câu hỏi kiểm thử phủ đủ 7 lớp (6–12).")

    client = genai.Client(api_key=api_key)
    print("⏳ Đang tạo vector cho bộ câu hỏi kiểm thử...")
    q_vecs = embed_queries_batch(client, [q["query"] for q in queries], model_name=args.embed_model)
    oos_vecs = embed_queries_batch(client, OUT_OF_SCOPE_QUERIES, model_name=args.embed_model)

    chroma_client = chromadb.PersistentClient(path=str(args.db_dir))
    collection = chroma_client.get_collection(name=args.collection)

    sum_filtered, det_filtered = evaluate_mode(collection, queries, q_vecs, use_lop_filter=True)
    sum_global, det_global = evaluate_mode(collection, queries, q_vecs, use_lop_filter=False)

    # Kiểm tra ngưỡng từ chối ngoài phạm vi
    oos_results = []
    for oos_q, vec in zip(OUT_OF_SCOPE_QUERIES, oos_vecs):
        res = collection.query(query_embeddings=[vec], n_results=1, include=["distances"])
        max_sim = round(1.0 - float(res["distances"][0][0]), 4)
        oos_results.append({"query": oos_q, "max_sim": max_sim, "rejected_by_threshold": max_sim < args.min_sim})

    report = {
        "embed_model": args.embed_model,
        "total_vectors_in_db": collection.count(),
        "eval_queries_count": len(queries),
        "mode_1_loc_theo_lop": sum_filtered,
        "mode_2_toan_kho_7_lop": sum_global,
        "out_of_scope_check": {
            "min_sim_threshold": args.min_sim,
            "samples": oos_results,
        },
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / "eval_rag_report.json"
    csv_path = args.out_dir / "eval_rag_details.csv"

    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(det_filtered[0].keys()))
        writer.writeheader()
        writer.writerows(det_filtered + det_global)

    print("\n" + "=" * 72)
    print(f"📊 KẾT QUẢ ĐÁNH GIÁ RAG ({len(queries)} CÂU HỎI — CHỈ TRUY XUẤT LÝ THUYẾT SGK)")
    print("=" * 72)
    for title, s in [
        ("1. Có lọc theo Lớp (thực tế người dùng chọn lớp trên Web App)", sum_filtered),
        ("2. Tìm toàn kho 7 lớp (không lọc metadata)", sum_global),
    ]:
        print(f"\n▶ {title}:")
        print(
            f"   • Hit Rate@1: {s['hit_rate_at_1']*100:.2f}% | "
            f"Hit Rate@3: {s['hit_rate_at_3']*100:.2f}% | "
            f"Hit Rate@5: {s['hit_rate_at_5']*100:.2f}% | "
            f"MRR@5: {s['mrr_at_5']:.4f}"
        )
        for lop, g in s["by_grade"].items():
            print(
                f"     - Lớp {int(lop):>2d} ({g['n']} câu): "
                f"Hit@5 = {g['hit_rate_at_5']*100:5.1f}% | MRR@5 = {g['mrr_at_5']:.3f}"
            )

    print(f"\n✅ Đã lưu báo cáo chi tiết tại:\n   • {json_path}\n   • {csv_path}")


if __name__ == "__main__":
    main()