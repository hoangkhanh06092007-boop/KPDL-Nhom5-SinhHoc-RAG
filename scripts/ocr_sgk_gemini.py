"""
Script OCR tự động 7 cuốn SGK Sinh học & KHTN (Kết nối tri thức với cuộc sống)
bằng Gemini API (mặc định: gemini-3.5-flash-lite), xuất đồng thời:
  1. File Markdown (.md) theo từng lớp để nhóm dễ đọc và soát lỗi (đáp ứng A1.a).
  2. File JSONL (.jsonl) chuẩn Unicode NFC kèm metadata (Môn, Bộ sách, Lớp, Chương, Bài, Trang)
     để đưa thẳng vào bước chia chunk & tạo Vector DB (đáp ứng A2.a, A2.b).

Bản nâng cấp (v2):
  - Tự động phát hiện và bỏ qua các trang trắng (0 ký tự) trong checkpoint cũ để chạy bù.
  - Chống trang trắng khi gọi API: nếu Gemini trả kết quả rỗng (do nghẽn hoặc bộ lọc lặp văn bản),
    tự động thử lại bằng prompt dự phòng để đảm bảo không sót trang nào.
  - Nhận diện chuẩn hơn tiêu đề Chương / Bài (kể cả khi in đậm **BÀI ...** hoặc xuống dòng)
    và tự động cập nhật lại metadata Chương/Bài theo đúng thứ tự trang khi xuất file cuối.
  - Tự động retry khi gặp lỗi 429 (Rate Limit) hoặc 503 (High Demand).
"""

import argparse
import io
import json
import os
import re
import time
import unicodedata
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=FutureWarning)
try:
    import pymupdf as fitz  # PyMuPDF mới
except ImportError:
    import fitz  # Fallback bản cũ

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

OCR_PROMPT = """Bạn là chuyên gia số hoá tài liệu học tập Sinh học tiếng Việt.
Hãy trích xuất TOÀN BỘ nội dung chữ từ trang tài liệu này sang định dạng Markdown sạch, chính xác tuyệt đối tiếng Việt (UTF-8).

Quy tắc bắt buộc:
1. Giữ nguyên cấu trúc tiêu đề: Chương (`#`), Bài (`##`), Mục (`###`). Nếu tên Bài nằm trên 2 dòng (ví dụ "BÀI 20" rồi xuống dòng tên bài), hãy ghép lại trên cùng 1 dòng tiêu đề `## BÀI 20. <Tên bài>`.
2. Chuyển mọi bảng biểu thành bảng Markdown chuẩn (`| ... |`).
3. Giữ nguyên công thức, ký hiệu sinh học/hoá học (ví dụ: CO2, H2O, ATP, 3' -> 5', C6H12O6) hoặc LaTeX đơn giản nếu là biểu thức toán.
4. Nếu trang có hình ảnh/sơ đồ/đồ thị: ghi chú ngắn gọn chú thích hình (ví dụ: `[Hình 12.3: Cấu trúc kháng thể]`), KHÔNG bịa thêm nội dung không có trên trang.
5. Bỏ qua chữ watermark, chỉ trả về nội dung Markdown của trang.
6. Ở dòng đầu tiên, ghi rõ số trang in trên sách (nếu nhìn thấy) theo dạng `<!-- TRANG_SACH: <số> -->`, nếu không thấy ghi `<!-- TRANG_SACH: N/A -->`."""

OCR_PROMPT_FALLBACK = """Hãy đóng vai trợ lý học tập và chuyển đổi nội dung hình ảnh trang tài liệu Sinh học này thành ghi chú Markdown đầy đủ bằng tiếng Việt (UTF-8) để sinh viên ôn tập.
Yêu cầu:
- Ghi số trang in ở dòng đầu theo mẫu `<!-- TRANG_SACH: <số hoặc N/A> -->`.
- Giữ đầy đủ các tiêu đề Chương (`#`), Bài (`##`), Mục (`###`), định nghĩa, công thức, câu hỏi luyện tập, bảng biểu (dạng Markdown table) và chú thích hình ảnh có trong trang.
- Nếu trang chỉ có hình bìa/ảnh minh hoạ không có chữ, hãy mô tả ngắn gọn nội dung trang trong 1–2 câu (không được trả về rỗng)."""


def normalize_nfc(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def strip_page_comment(md_text: str) -> str:
    return re.sub(r"<!--\s*TRANG_SACH:.*?-->\s*", "", md_text).strip()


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
        # Từ lần thử thứ 3 trở đi dùng prompt dự phòng + temperature 0.15 để tránh trả về rỗng
        use_fallback = attempt >= 3
        prompt_to_use = OCR_PROMPT_FALLBACK if use_fallback else OCR_PROMPT
        temp = 0.15 if use_fallback else 0.0

        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
                    prompt_to_use,
                ],
                config=types.GenerateContentConfig(
                    temperature=temp,
                ),
            )
            raw_text = normalize_nfc(resp.text or "")
            body_text = strip_page_comment(raw_text)

            if len(body_text) >= 10:
                return raw_text

            # Kiểm tra lý do trả về rỗng (ví dụ RECITATION / SAFETY)
            reason = ""
            if getattr(resp, "candidates", None):
                reason = str(getattr(resp.candidates[0], "finish_reason", ""))
            wait_sec = min(30, 3 * attempt)
            print(
                f"    [Trang rỗng lần {attempt}/{max_retries}] finish_reason={reason or 'EMPTY'} "
                f"-> Thử lại sau {wait_sec}s..."
            )
            time.sleep(wait_sec)
        except Exception as e:
            wait_sec = min(60, 4 * (2 ** (attempt - 1)))
            print(f"    [Lỗi lần {attempt}/{max_retries}]: {e} -> Chờ {wait_sec}s...")
            time.sleep(wait_sec)

    raise RuntimeError("Vượt quá số lần thử lại khi gọi Gemini API (hoặc API liên tục trả trang rỗng).")


def extract_book_page_number(md_text: str, fallback_pdf_page: int) -> str:
    m = re.search(r"<!--\s*TRANG_SACH:\s*([^\s>]+)\s*-->", md_text)
    if m and m.group(1).upper() != "N/A":
        return m.group(1)
    return str(fallback_pdf_page)


def _clean_heading_line(line: str) -> str:
    s = line.strip()
    s = re.sub(r"^[#>*\-\s]+", "", s)
    s = re.sub(r"[*_`]+$", "", s)
    return s.strip()


def detect_chapter_lesson(md_text: str, prev_chuong: str, prev_bai: str) -> tuple[str, str]:
    chuong, bai = prev_chuong, prev_bai
    lines = md_text.splitlines()

    for idx, line in enumerate(lines):
        s = _clean_heading_line(line)
        if not s:
            continue

        # Tránh nhận nhầm dòng trong Mục lục (thường có số trang ở cuối hoặc dấu chấm ...)
        if "..." in s or re.search(r"\s\d{1,3}$", s):
            continue

        if re.match(r"^(Chương|PHẦN)\s+[0-9IVX]+(\b|[\.:])", s, re.IGNORECASE):
            # Nếu dòng chỉ có "CHƯƠNG 4" thì ghép thêm dòng tiêu đề ngay sau
            if re.match(r"^(Chương|PHẦN)\s+[0-9IVX]+[\.:]?\s*$", s, re.IGNORECASE):
                for nxt in lines[idx + 1 : idx + 3]:
                    nxt_s = _clean_heading_line(nxt)
                    if nxt_s and not re.match(r"^(Bài|Mục)\s+\d+", nxt_s, re.IGNORECASE):
                        s = f"{s.rstrip('.:')}. {nxt_s}"
                        break
            chuong = s

        elif re.match(r"^Bài\s+\d+(\b|[\.:])", s, re.IGNORECASE):
            # Nếu dòng chỉ có "BÀI 20" thì ghép thêm dòng tên bài ngay sau
            if re.match(r"^Bài\s+\d+[\.:]?\s*$", s, re.IGNORECASE):
                for nxt in lines[idx + 1 : idx + 3]:
                    nxt_s = _clean_heading_line(nxt)
                    if nxt_s and len(nxt_s) <= 120:
                        s = f"{s.rstrip('.:')}. {nxt_s}"
                        break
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

    # Đọc checkpoint các trang PDF đã hoàn thành (TỰ ĐỘNG BỎ QUA TRANG TRẮNG ĐỂ CHẠY BÙ)
    done_pages: dict[int, dict] = {}
    blank_count = 0
    if jsonl_path.exists():
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                page_num = int(rec["pdf_page"])
                if len(rec.get("noi_dung", "").strip()) >= 10:
                    done_pages[page_num] = rec
                else:
                    blank_count += 1

    print(
        f"\n📘 Bắt đầu OCR Lớp {lop}: {cfg['filename']} "
        f"(PDF trang {p_start}..{p_end}/{total_pages}, "
        f"đã có nội dung {len(done_pages)} trang"
        + (f", cần chạy bù {blank_count} trang trắng" if blank_count else "")
        + ")"
    )

    cur_chuong = ""
    cur_bai = ""

    for pdf_page in range(1, total_pages + 1):
        if pdf_page < p_start or pdf_page > p_end:
            continue

        if pdf_page in done_pages:
            rec = done_pages[pdf_page]
            cur_chuong, cur_bai = detect_chapter_lesson(
                rec.get("noi_dung", ""), cur_chuong, cur_bai
            )
            continue

        page_obj = doc[pdf_page - 1]
        png_bytes = render_page_png_bytes(page_obj, dpi=dpi)
        md_text = ocr_single_page(client, model_name, png_bytes)

        book_page = extract_book_page_number(md_text, pdf_page)
        clean_md = strip_page_comment(md_text)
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

    # Quét lại Chương/Bài tuần tự trên toàn bộ các trang đã sắp xếp để đảm bảo metadata chính xác
    ordered = [done_pages[k] for k in sorted(done_pages.keys())]
    cur_chuong, cur_bai = "", ""
    for rec in ordered:
        # Bỏ qua 5 trang đầu (bìa, mục lục) khi bắt nhãn Chương/Bài chính
        if rec["pdf_page"] > 5:
            cur_chuong, cur_bai = detect_chapter_lesson(rec["noi_dung"], cur_chuong, cur_bai)
            rec["chuong"] = cur_chuong
            rec["bai"] = cur_bai

    with open(jsonl_path, "w", encoding="utf-8") as fj, open(md_path, "w", encoding="utf-8") as fm:
        fm.write(f"# {cfg['nguon']}\n\n")
        for rec in ordered:
            fj.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fm.write(f"---\n\n### Trang {rec['trang']} (PDF #{rec['pdf_page']}) — {rec['chuong']} | {rec['bai']}\n\n")
            fm.write(rec["noi_dung"] + "\n\n")

    print(f"✅ Hoàn thành Lớp {lop}: {md_path.name} & {jsonl_path.name} ({len(ordered)} trang có nội dung)")


def main():
    parser = argparse.ArgumentParser(description="OCR 7 cuốn SGK Sinh học bằng Gemini API (v2)")
    parser.add_argument("--pdf-dir", type=Path, required=True, help="Thư mục chứa 7 file PDF SGK")
    parser.add_argument("--out-dir", type=Path, default=Path("ocr_output"), help="Thư mục lưu kết quả .md và .jsonl")
    parser.add_argument("--lop", type=int, choices=[6, 7, 8, 9, 10, 11, 12], help="Chỉ chạy riêng 1 khối lớp")
    parser.add_argument("--start-page", type=int, default=None, help="Trang PDF bắt đầu (khi chạy riêng 1 lớp)")
    parser.add_argument("--end-page", type=int, default=None, help="Trang PDF kết thúc (khi chạy riêng 1 lớp)")
    parser.add_argument("--model", type=str, default="gemini-3.5-flash-lite", help="Tên model Gemini")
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
