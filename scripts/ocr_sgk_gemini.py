"""
Script OCR tự động 7 cuốn SGK Sinh học & KHTN (Kết nối tri thức với cuộc sống)
bằng Gemini API (gemini-2.5-flash), xuất đồng thời:
  1. File Markdown (.md) theo từng lớp để nhóm dễ đọc và soát lỗi (đáp ứng A1.a).
  2. File JSONL (.jsonl) chuẩn Unicode NFC kèm metadata (Môn, Bộ sách, Lớp, Chương, Bài, Trang)
     để đưa thẳng vào bước chia chunk & tạo Vector DB (đáp ứng A2.a, A2.b).

Tính năng:
  - Hỗ trợ OCR đúng khoảng trang Sinh học cho KHTN 6–9 (tiết kiệm thời gian & token).
  - Tự động lưu tiến độ (checkpoint) sau mỗi trang: nếu bị ngắt hoặc hết rate limit,
    chạy lại lệnh cũ sẽ tự động tiếp tục từ trang chưa làm.
  - Tự động retry khi gặp lỗi 429 (Rate Limit) hoặc lỗi mạng tạm thời.
"""

import argparse
import io
import json
import os
import re
import time
import unicodedata
from pathlib import Path

import fitz  # PyMuPDF
from google import genai
from google.genai import types
from PIL import Image


# ==============================================================================
# CẤU HÌNH 7 CUỐN SGK (CHỈNH LẠI TÊN FILE NẾU CẦN)
# page_start, page_end là số thứ tự trang trong file PDF (1-indexed).
# Đặt None nếu muốn OCR toàn bộ cuốn sách.
# ==============================================================================
BOOKS_CONFIG = [
    {
        "lop": 6,
        "mon": "Khoa học tự nhiên (Sinh học)",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK KHTN 6.pdf",
        "nguon": "SGK Khoa học tự nhiên 6 - Kết nối tri thức",
        # Phần Sinh học KHTN 6: Chương V (Tế bào) -> hết Chương VII (Đa dạng thế giới sống)
        # Có thể chỉnh lại khoảng trang PDF thực tế sau khi mở xem mục lục file PDF
        "page_start": None,
        "page_end": None,
        "notes": "Chỉ cần giữ các bài thuộc Chương I (dụng cụ quan sát) và Chương V, VI, VII.",
    },
    {
        "lop": 7,
        "mon": "Khoa học tự nhiên (Sinh học)",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK KHTN 7.pdf",
        "nguon": "SGK Khoa học tự nhiên 7 - Kết nối tri thức",
        "page_start": None,
        "page_end": None,
        "notes": "Phần Sinh học bắt đầu từ Chương VII (Bài 21) đến hết Chương X (Bài 42).",
    },
    {
        "lop": 8,
        "mon": "Khoa học tự nhiên (Sinh học)",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK KHTN 8.pdf",
        "nguon": "SGK Khoa học tự nhiên 8 - Kết nối tri thức",
        "page_start": None,
        "page_end": None,
        "notes": "Phần Sinh học gồm Chương 7 (Sinh học cơ thể người) và Chương 8 (Sinh vật và môi trường).",
    },
    {
        "lop": 9,
        "mon": "Khoa học tự nhiên (Sinh học)",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK KHTN 9.pdf",
        "nguon": "SGK Khoa học tự nhiên 9 - Kết nối tri thức",
        "page_start": None,
        "page_end": None,
        "notes": "Phần Sinh học gồm Chương 11–14 (Bài 36 đến Bài 51).",
    },
    {
        "lop": 10,
        "mon": "Sinh học",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK SINH HOC 10.pdf",
        "nguon": "SGK Sinh học 10 - Kết nối tri thức",
        "page_start": None,
        "page_end": None,
        "notes": "OCR toàn bộ cuốn sách.",
    },
    {
        "lop": 11,
        "mon": "Sinh học",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK SINH HOC 11.pdf",
        "nguon": "SGK Sinh học 11 - Kết nối tri thức",
        "page_start": None,
        "page_end": None,
        "notes": "OCR toàn bộ cuốn sách.",
    },
    {
        "lop": 12,
        "mon": "Sinh học",
        "bo_sach": "Kết nối tri thức với cuộc sống",
        "filename": "SGK SINH HOC 12.pdf",
        "nguon": "SGK Sinh học 12 - Kết nối tri thức",
        "page_start": None,
        "page_end": None,
        "notes": "OCR toàn bộ cuốn sách.",
    },
]

OCR_PROMPT = """Bạn là chuyên gia số hoá sách giáo khoa Sinh học Việt Nam.
Hãy trích xuất TOÀN BỘ nội dung chữ từ trang sách giáo khoa này sang định dạng Markdown sạch, chính xác tuyệt đối tiếng Việt (UTF-8).

Quy tắc bắt buộc:
1. Giữ nguyên cấu trúc tiêu đề: Chương (`#`), Bài (`##`), Mục (`###`).
2. Chuyển mọi bảng biểu thành bảng Markdown chuẩn (`| ... |`).
3. Giữ nguyên công thức, ký hiệu sinh học/hoá học (ví dụ: CO2, H2O, ATP, 3' -> 5', C6H12O6) hoặc LaTeX đơn giản nếu là biểu thức toán.
4. Nếu trang có hình ảnh/sơ đồ/đồ thị: ghi chú ngắn gọn chú thích hình (ví dụ: `[Hình 12.3: Cấu trúc kháng thể]`), KHÔNG bịa thêm nội dung không có trên trang.
5. Bỏ qua chữ watermark, số trang trang trí ở góc nếu trùng lặp, chỉ trả về nội dung Markdown của trang sách.
6. Ở dòng đầu tiên, ghi rõ số trang in trên sách (nếu nhìn thấy) theo dạng `<!-- TRANG_SACH: <số> -->`, nếu không thấy ghi `<!-- TRANG_SACH: N/A -->`."""


def normalize_nfc(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def render_page_png_bytes(page: fitz.Page, dpi: int = 180) -> bytes:
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def ocr_single_page(
    client: genai.Client,
    model_name: str,
    png_bytes: bytes,
    max_retries: int = 5,
) -> str:
    for attempt in range(1, max_retries + 1):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
                    OCR_PROMPT,
                ],
                config=types.GenerateContentConfig(
                    temperature=0.0,
                ),
            )
            return normalize_nfc(resp.text or "")
        except Exception as e:
            wait_sec = min(60, 4 * (2 ** (attempt - 1)))
            print(f"    [Lỗi lần {attempt}/{max_retries}]: {e} -> Chờ {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError("Vượt quá số lần thử lại khi gọi Gemini API.")


def extract_book_page_number(md_text: str, fallback_pdf_page: int) -> str:
    m = re.search(r"<!--\s*TRANG_SACH:\s*([^\s>]+)\s*-->", md_text)
    if m and m.group(1).upper() != "N/A":
        return m.group(1)
    return str(fallback_pdf_page)


def detect_chapter_lesson(md_text: str, prev_chuong: str, prev_bai: str) -> tuple[str, str]:
    chuong, bai = prev_chuong, prev_bai
    for line in md_text.splitlines():
        s = line.strip().lstrip("#").strip()
        if re.match(r"^(Chương|PHẦN)\s+[0-9IVX]+", s, re.IGNORECASE):
            chuong = s
        elif re.match(r"^Bài\s+\d+", s, re.IGNORECASE):
            bai = s
    return chuong, bai


def process_book(
    client: genai.Client,
    model_name: str,
    cfg: dict,
    pdf_dir: Path,
    out_dir: Path,
    dpi: int,
    sleep_sec: float,
    start_override: int | None = None,
    end_override: int | None = None,
):
    pdf_path = pdf_dir / cfg["filename"]
    if not pdf_path.exists():
        print(f"⚠️ Bỏ qua Lớp {cfg['lop']}: không tìm thấy file {pdf_path}")
        return

    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)

    p_start = start_override or cfg["page_start"] or 1
    p_end = end_override or cfg["page_end"] or total_pages
    p_start = max(1, p_start)
    p_end = min(total_pages, p_end)

    lop = cfg["lop"]
    jsonl_path = out_dir / f"SGK_Lop_{lop}_OCR.jsonl"
    md_path = out_dir / f"SGK_Lop_{lop}_OCR.md"

    # Đọc checkpoint các trang PDF đã hoàn thành
    done_pages = {}
    if jsonl_path.exists():
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    done_pages[int(rec["pdf_page"])] = rec

    print(
        f"\n📘 Bắt đầu OCR Lớp {lop}: {cfg['filename']} "
        f"(PDF trang {p_start}..{p_end}/{total_pages}, đã xong {len(done_pages)} trang)"
    )

    cur_chuong = ""
    cur_bai = ""

    for pdf_page in range(1, total_pages + 1):
        if pdf_page < p_start or pdf_page > p_end:
            continue

        if pdf_page in done_pages:
            rec = done_pages[pdf_page]
            cur_chuong = rec.get("chuong", cur_chuong)
            cur_bai = rec.get("bai", cur_bai)
            continue

        page_obj = doc[pdf_page - 1]
        png_bytes = render_page_png_bytes(page_obj, dpi=dpi)
        md_text = ocr_single_page(client, model_name, png_bytes)

        book_page = extract_book_page_number(md_text, pdf_page)
        clean_md = re.sub(r"<!--\s*TRANG_SACH:.*?-->\s*", "", md_text).strip()
        cur_chuong, cur_bai = detect_chapter_lesson(clean_md, cur_chuong, cur_bai)

        record = {
            "mon": cfg["mon"],
            "bo_sach": cfg["bo_sach"],
            "lop": lop,
            "chuong": cur_chuong,
            "bai": cur_bai,
            "trang": book_page,
            "pdf_page": pdf_page,
            "nguon": cfg["nguon"],
            "noi_dung": clean_md,
        }
        done_pages[pdf_page] = record

        # Ghi checkpoint ngay lập tức
        with open(jsonl_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        print(f"  ✓ Lớp {lop} | PDF tr.{pdf_page}/{p_end} (Sách tr.{book_page}) | {cur_bai or 'Chưa gắn bài'}")
        time.sleep(sleep_sec)

    # Xuất lại file Markdown & JSONL sắp xếp đúng thứ tự trang
    ordered = [done_pages[k] for k in sorted(done_pages.keys())]
    with open(jsonl_path, "w", encoding="utf-8") as fj, open(md_path, "w", encoding="utf-8") as fm:
        fm.write(f"# {cfg['nguon']}\n\n")
        for rec in ordered:
            fj.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fm.write(f"---\n\n### Trang {rec['trang']} (PDF #{rec['pdf_page']}) — {rec['chuong']} | {rec['bai']}\n\n")
            fm.write(rec["noi_dung"] + "\n\n")

    print(f"✅ Hoàn thành Lớp {lop}: {md_path.name} & {jsonl_path.name} ({len(ordered)} trang)")


def main():
    parser = argparse.ArgumentParser(description="OCR 7 cuốn SGK Sinh học bằng Gemini API")
    parser.add_argument("--pdf-dir", type=Path, required=True, help="Thư mục chứa 7 file PDF SGK")
    parser.add_argument("--out-dir", type=Path, default=Path("ocr_output"), help="Thư mục lưu kết quả .md và .jsonl")
    parser.add_argument("--lop", type=int, choices=[6, 7, 8, 9, 10, 11, 12], help="Chỉ chạy riêng 1 khối lớp")
    parser.add_argument("--start-page", type=int, default=None, help="Trang PDF bắt đầu (khi chạy riêng 1 lớp)")
    parser.add_argument("--end-page", type=int, default=None, help="Trang PDF kết thúc (khi chạy riêng 1 lớp)")
    parser.add_argument("--model", type=str, default="gemini-2.5-flash", help="Tên model Gemini")
    parser.add_argument("--dpi", type=int, default=180, help="Độ phân giải ảnh render từ PDF (mặc định 180)")
    parser.add_argument("--sleep", type=float, default=1.2, help="Thời gian nghỉ giữa các trang (giây)")
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError("Chưa thiết lập biến môi trường GEMINI_API_KEY.")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    client = genai.Client(api_key=api_key)

    selected = [c for c in BOOKS_CONFIG if (args.lop is None or c["lop"] == args.lop)]
    for cfg in selected:
        process_book(
            client=client,
            model_name=args.model,
            cfg=cfg,
            pdf_dir=args.pdf_dir,
            out_dir=args.out_dir,
            dpi=args.dpi,
            sleep_sec=args.sleep,
            start_override=args.start_page if args.lop else None,
            end_override=args.end_page if args.lop else None,
        )


if __name__ == "__main__":
    main()
