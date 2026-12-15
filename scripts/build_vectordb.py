"""
Bước A2.c: Tạo Embedding tiếng Việt bằng Gemini Embedding API (`gemini-embedding-001`)
và lưu vào Vector Database (ChromaDB) có hỗ trợ lọc metadata theo `lop`, `chuong`, `bai`,
`loai_du_lieu`, `dang_cau_hoi`, `muc_do`.

Tính năng nổi bật:
  - Tự động bỏ qua các chunk_id đã nạp vào ChromaDB (checkpoint): nếu rớt mạng hoặc hết
    rate limit giữa chừng, chạy lại đúng lệnh cũ sẽ nạp nối tiếp phần còn lại.
  - Chuẩn hoá vector L2 khi giảm chiều về 768 (theo khuyến nghị chính thức của Google cho
    gemini-embedding-001) giúp tìm kiếm cosine chính xác và nhẹ ổ đĩa.
  - Tích hợp sẵn `--test-query` để kiểm thử truy vấn và lọc metadata ngay sau khi nạp.
"""

import argparse
import json
import math
import os
import time
from pathlib import Path

import chromadb
from google import genai
from google.genai import types


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm > 0 else vec


def embed_batch(
    client: genai.Client,
    texts: list[str],
    model_name: str,
    task_type: str,
    output_dim: int,
    max_retries: int = 5,
) -> list[list[float]]:
    for attempt in range(1, max_retries + 1):
        try:
            cfg = types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=output_dim,
            )
            resp = client.models.embed_content(
                model=model_name,
                contents=texts,
                config=cfg,
            )
            vectors = [l2_normalize(list(e.values)) for e in resp.embeddings]
            return vectors
        except Exception as e:
            wait_sec = min(60, 4 * (2 ** (attempt - 1)))
            print(f"  [Lỗi Embedding lần {attempt}/{max_retries}]: {e} -> Chờ {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError("Vượt quá số lần thử lại khi gọi Gemini Embedding API.")


def build_or_update_db(
    chunks_path: Path,
    db_dir: Path,
    collection_name: str,
    client: genai.Client,
    embed_model: str,
    output_dim: int,
    batch_size: int,
    sleep_sec: float,
):
    with open(chunks_path, encoding="utf-8") as f:
        chunks = [json.loads(line) for line in f if line.strip()]

    db_dir.mkdir(parents=True, exist_ok=True)
    chroma_client = chromadb.PersistentClient(path=str(db_dir))
    collection = chroma_client.get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )

    # Kiểm tra các ID đã tồn tại để chạy nối tiếp (checkpoint)
    existing_ids = set(collection.get(include=[])["ids"])
    pending = [c for c in chunks if c["chunk_id"] not in existing_ids]

    print(
        f"📦 Vector DB: {db_dir} (collection='{collection_name}')\n"
        f"   • Tổng chunk trong JSONL: {len(chunks)}\n"
        f"   • Đã nạp sẵn trong DB:    {len(existing_ids)}\n"
        f"   • Cần embedding thêm:     {len(pending)}"
    )

    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        texts = [c["text"] for c in batch]
        ids = [c["chunk_id"] for c in batch]
        metadatas = [
            {
                "loai_du_lieu": str(c.get("loai_du_lieu", "")),
                "mon": str(c.get("mon", "")),
                "bo_sach": str(c.get("bo_sach", "")),
                "lop": int(c.get("lop", 0)),
                "chuong": str(c.get("chuong", "")),
                "bai": str(c.get("bai", "")),
                "trang": str(c.get("trang", "")),
                "dang_cau_hoi": str(c.get("dang_cau_hoi", "")),
                "muc_do": str(c.get("muc_do", "")),
                "duong_dan_anh": str(c.get("duong_dan_anh", "")),
                "link_anh_drive": str(c.get("link_anh_drive", "")),
                "nguon": str(c.get("nguon", "")),
            }
            for c in batch
        ]

        vectors = embed_batch(
            client=client,
            texts=texts,
            model_name=embed_model,
            task_type="RETRIEVAL_DOCUMENT",
            output_dim=output_dim,
        )

        collection.upsert(
            ids=ids,
            documents=texts,
            embeddings=vectors,
            metadatas=metadatas,
        )
        done_so_far = min(start + batch_size, len(pending))
        print(f"  ✓ Đã nạp {done_so_far}/{len(pending)} chunk mới (Tổng DB: {collection.count()})")
        time.sleep(sleep_sec)

    print(f"✅ Hoàn tất xây dựng Vector DB! Tổng số vector đang lưu: {collection.count()}")
    return collection


def test_query(
    collection,
    client: genai.Client,
    embed_model: str,
    output_dim: int,
    query: str,
    lop_filter: int | None = None,
    top_k: int = 5,
):
    q_vec = embed_batch(
        client=client,
        texts=[query],
        model_name=embed_model,
        task_type="RETRIEVAL_QUERY",
        output_dim=output_dim,
    )[0]

    where_filter = {"lop": lop_filter} if lop_filter is not None else None
    res = collection.query(
        query_embeddings=[q_vec],
        n_results=top_k,
        where=where_filter,
        include=["documents", "metadatas", "distances"],
    )

    print(f"\n🔍 Kết quả test tìm kiếm: {query!r} (Lọc lớp: {lop_filter or 'Tất cả'})")
    for idx in range(len(res["ids"][0])):
        cid = res["ids"][0][idx]
        meta = res["metadatas"][0][idx]
        dist = res["distances"][0][idx]
        sim = 1.0 - dist
        snippet = res["documents"][0][idx].replace("\n", " ")[:180]
        print(
            f"  #{idx+1} [{cid}] (sim={sim:.3f}) | Lớp {meta['lop']} | {meta['bai']} | Trang {meta['trang']}\n"
            f"      {snippet}..."
        )


def main():
    parser = argparse.ArgumentParser(description="Tạo Gemini Embedding & nạp ChromaDB (Phần A2.c)")
    parser.add_argument("--chunks", type=Path, required=True, help="File chunks_all.jsonl từ build_chunks.py")
    parser.add_argument("--db-dir", type=Path, default=Path("chroma_db"), help="Thư mục lưu ChromaDB")
    parser.add_argument("--collection", type=str, default="sgk_sinh_kntt", help="Tên collection trong ChromaDB")
    parser.add_argument("--embed-model", type=str, default="gemini-embedding-001", help="Model Gemini Embedding")
    parser.add_argument("--dim", type=int, default=768, help="Số chiều vector (768 nhẹ & nhanh, tối đa 3072)")
    parser.add_argument("--batch-size", type=int, default=20, help="Số chunk mỗi lần gọi API")
    parser.add_argument("--sleep", type=float, default=1.0, help="Thời gian nghỉ giữa các batch (giây)")
    parser.add_argument("--test-query", type=str, default=None, help="Câu hỏi test thử truy vấn sau khi nạp")
    parser.add_argument("--test-lop", type=int, default=None, help="Lọc theo lớp khi chạy --test-query")
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError("Chưa thiết lập biến môi trường GEMINI_API_KEY.")

    client = genai.Client(api_key=api_key)
    collection = build_or_update_db(
        chunks_path=args.chunks,
        db_dir=args.db_dir,
        collection_name=args.collection,
        client=client,
        embed_model=args.embed_model,
        output_dim=args.dim,
        batch_size=args.batch_size,
        sleep_sec=args.sleep,
    )

    if args.test_query:
        test_query(
            collection=collection,
            client=client,
            embed_model=args.embed_model,
            output_dim=args.dim,
            query=args.test_query,
            lop_filter=args.test_lop,
        )


if __name__ == "__main__":
    main()