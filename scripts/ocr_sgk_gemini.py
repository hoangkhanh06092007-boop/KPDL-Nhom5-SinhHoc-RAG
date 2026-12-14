"""
Script OCR tự động 7 cuốn SGK Sinh học & KHTN (Kết nối tri thức với cuộc sống)
bằng Gemini API (mặc định: gemini-3.5-flash-lite), xuất đồng thời:
  1. File Markdown (.md) theo từng lớp để nhóm dễ đọc và soát lỗi (đáp ứng A1.a).
  2. File JSONL (.jsonl) chuẩn Unicode NFC kèm metadata (Môn, Bộ sách, Lớp, Chương, Bài, Trang)
     để đưa thẳng vào bước chia chunk & tạo Vector DB (đáp ứng A2.a, A2.b).

Bản nâng cấp (v3 — Xử lý triệt để FinishReason.RECITATION):
  - Tự động phát hiện và bỏ qua các trang trắng (<10 ký tự) trong checkpoint cũ để chạy bù.
  - Khi gặp bộ lọc FinishReason.RECITATION (Gemini chặn chép nguyên văn trang sách):
    tự động chuyển ngay sang chế độ viết lại thành ghi chú ôn tập có cấu trúc (giữ đủ 100%
    kiến thức, công thức, bảng biểu, số liệu và chú thích hình) để vượt qua bộ lọc.
  - Không bao giờ dừng/crash giữa chừng nếu gặp 1 trang quá khó: ghi chú rõ và chạy tiếp
    tới hết cuốn sách để hoàn thiện toàn bộ file .md và .jsonl.
  - Nhận diện chuẩn tiêu đề Chương / Bài (kể cả khi in đậm **BÀI ...** hoặc xuống dòng)
    và quét cập nhật lại metadata Chương/Bài cho cả cuốn khi xuất file cuối.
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
    import pymupdf as fitz
except ImportError:
    import fitz

from google import genai
from google.genai import types
from PIL import Image


# ==============================================================================
# CẤU HÌNH 7 CUỐN SGK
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

# Prompt chuyên vượt bộ lọc RECITATION: viết lại bằng lời văn mới dạng ghi chú ôn tập
# nhưng giữ nguyên 100% kiến thức, thuật ngữ, số liệu, công thức, bảng và câu hỏi.
OCR_PROMPT_PARAPHRASE = """Hãy đóng vai giáo viên Sinh học đọc trang hình ảnh này và biên soạn lại thành **ghi chú ôn tập chi tiết bằng lời văn diễn giải của chính bạn** (KHÔNG chép nguyên văn câu chữ gốc để tránh trùng lặp bản quyền).

Yêu cầu bắt buộc:
1. Dòng đầu tiên ghi số trang in (nếu có) theo đúng mẫu: `<!-- TRANG_SACH: <số hoặc N/A> -->`.
2. Giữ đúng tên tiêu đề Chương (`#`), Bài (`##`), Mục (`###`) xuất hiện trên trang.
3. Trình bày lại toàn bộ nội dung kiến thức bằng các gạch đầu dòng súc tích, rõ ràng nhưng KHÔNG bỏ sót bất kỳ định nghĩa, cơ chế sinh học, thuật ngữ, số liệu, công thức hay bảng so sánh (dạng bảng Markdown) nào có trong trang.
4. Tóm tắt lại nội dung chính của các hình ảnh/sơ đồ và các câu hỏi luyện tập xuất hiện trên trang (nếu có)."""


def normalize_nfc(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def strip_page_comment(md_text: str) -> str:
    return re.sub(r"<!--\s*TRANG_SACH:.*?-->\s*", "", md_text).strip()


def render_page_png_bytes(page: fitz.Page, dpi: int = 150) -> bytes:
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
    force_paraphrase: bool = False,
) -> tuple[str, bool]:
    """
    Trả về (markdown_text, is_paraphrased).
    Nếu gặp FinishReason.RECITATION, tự động chuyển ngay sang OCR_PROMPT_PARAPHRASE ở lần thử kế tiếp.
    Nếu vẫn thất bại sau max_retries, trả về chuỗi rỗng để caller xử lý mềm (không crash cả cuốn).
    """
    use_paraphrase = force_paraphrase

    for attempt in range(1, max_retries + 1):
        prompt_to_use = OCR_PROMPT_PARAPHRASE if use_paraphrase else OCR_PROMPT
        temp = 0.35 if use_paraphrase else 0.0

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
                return raw_text, use_paraphrase

            reason = ""
            if getattr(resp, "candidates", None):
                reason = str(getattr(resp.candidates[0], "finish_reason", ""))

            # Hễ thấy RECITATION là bật ngay chế độ diễn giải ôn tập cho lần thử tiếp theo
            if "RECITATION" in reason.upper():
                use_paraphrase = True

            wait_sec = min(20, 3 * attempt)
            mode_label = "diễn giải ôn tập" if use_paraphrase else "OCR chuẩn"
            print(
                f"    [Trang rỗng lần {attempt}/{max_retries}] {reason or 'EMPTY'} "
                f"-> Chuyển chế độ [{mode_label}], thử lại sau {wait_sec}s..."
            )
            time.sleep(wait_sec)
        except Exception as e:
            wait_sec = min(45, 4 * (2 ** (attempt - 1)))
            print(f"    [Lỗi lần {attempt}/{max_retries}]: {e} -> Chờ {wait_sec}s...")
            time.sleep(wait_sec)

    return "", use_paraphrase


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

        # Tránh nhận nhầm dòng trong Mục lục
        if "..." in s or re.search(r"\s\d{1,3}$", s):
            continue

        if re.match(r"^(Chương|PHẦN)\s+[0-9IVX]+(\b|[\.:])", s, re.IGNORECASE):
            if re.match(r"^(Chương|PHẦN)\s+[0-9IVX]+[\.:]?\s*$", s, re.IGNORECASE):
                for nxt in lines[idx + 1 : idx + 3]:
                    nxt_s = _clean_heading_line(nxt)
                    if nxt_s and not re.match(r"^(Bài|Mục)\s+\d+", nxt_s, re.IGNORECASE):
                        s = f"{s.rstrip('.:')}. {nxt_s}"
                        break
            chuong = s

        elif re.match(r"^Bài\s+\d+(\b|[\.:])", s, re.IGNORECASE):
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
    force_paraphrase: bool = False,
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

    # Đọc checkpoint các trang PDF đã có nội dung (tự bỏ qua trang trắng để chạy bù)
    done_pages: dict[int, dict] = {}
    blank_count = 0
    if jsonl_path.exists():
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                page_num = int(rec["pdf_page"])
                txt = rec.get("noi_dung", "").strip()
                if len(txt) >= 10 and not txt.startswith("[Cần kiểm tra thủ công"):
                    done_pages[page_num] = rec
                else:
                    blank_count += 1

    print(
        f"\n📘 Bắt đầu OCR Lớp {lop}: {cfg['filename']} "
        f"(PDF trang {p_start}..{p_end}/{total_pages}, "
        f"đã có nội dung {len(done_pages)} trang"
        + (f", cần chạy bù {blank_count} trang" if blank_count else "")
        + ")"
    )

    cur_chuong = ""
    cur_bai = ""
    failed_pages: list[int] = []

    for pdf_page in range(1, total_pages + 1):
        if pdf_page < p_start or pdf_page > p_end:
            continue

        if pdf_page in done_pages:
            rec = done_pages[pdf_page]
            if pdf_page > 5:
                cur_chuong, cur_bai = detect_chapter_lesson(
                    rec.get("noi_dung", ""), cur_chuong, cur_bai
                )
            continue

        page_obj = doc[pdf_page - 1]
        png_bytes = render_page_png_bytes(page_obj, dpi=dpi)
        md_text, was_paraphrased = ocr_single_page(
            client, model_name, png_bytes, force_paraphrase=force_paraphrase
        )

        if not md_text:
            # Không làm crash script: đánh dấu để soát thủ công sau và đi tiếp
            failed_pages.append(pdf_page)
            clean_md = f"[Cần kiểm tra thủ công: PDF trang {pdf_page} chưa trích xuất được tự động]"
            book_page = str(pdf_page)
            print(f"  ⚠️ Bỏ qua tạm PDF tr.{pdf_page} (sẽ liệt kê cuối phiên để soát lại)")
        else:
            book_page = extract_book_page_number(md_text, pdf_page)
            clean_md = strip_page_comment(md_text)
            if pdf_page > 5:
                cur_chuong, cur_bai = detect_chapter_lesson(clean_md, cur_chuong, cur_bai)
            tag = " [Ghi chú ôn tập]" if was_paraphrased else ""
            print(f"  ✓ Lớp {lop} | PDF tr.{pdf_page}/{p_end} (Sách tr.{book_page}){tag} | {cur_bai or 'Chưa gắn bài'}")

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

        with open(jsonl_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        time.sleep(sleep_sec)

    # Quét lại Chương/Bài tuần tự trên toàn bộ cuốn sách
    ordered = [done_pages[k] for k in sorted(done_pages.keys())]
    cur_chuong, cur_bai = "", ""
    for rec in ordered:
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

    print(f"✅ Hoàn thành Lớp {lop}: {md_path.name} & {jsonl_path.name} ({len(ordered)} trang)")
    if failed_pages:
        print(f"⚠️ Các trang PDF cần soát thủ công ({len(failed_pages)} trang): {failed_pages}")


def main():
    parser = argparse.ArgumentParser(description="OCR 7 cuốn SGK Sinh học bằng Gemini API (v3)")
    parser.add_argument("--pdf-dir", type=Path, required=True, help="Thư mục chứa 7 file PDF SGK")
    parser.add_argument("--out-dir", type=Path, default=Path("ocr_output"), help="Thư mục lưu kết quả .md và .jsonl")
    parser.add_argument("--lop", type=int, choices=[6, 7, 8, 9, 10, 11, 12], help="Chỉ chạy riêng 1 khối lớp")
    parser.add_argument("--start-page", type=int, default=None, help="Trang PDF bắt đầu (khi chạy riêng 1 lớp)")
    parser.add_argument("--end-page", type=int, default=None, help="Trang PDF kết thúc (khi chạy riêng 1 lớp)")
    parser.add_argument("--model", type=str, default="gemini-3.5-flash-lite", help="Tên model Gemini")
    parser.add_argument("--dpi", type=int, default=150, help="Độ phân giải ảnh render từ PDF (mặc định 150)")
    parser.add_argument("--sleep", type=float, default=1.2, help="Thời gian nghỉ giữa các trang (giây)")
    parser.add_argument(
        "--paraphrase",
        action="store_true",
        help="Bật sẵn chế độ ghi chú ôn tập ngay từ đầu (nhanh hơn khi chạy bù các trang bị RECITATION)",
    )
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
            force_paraphrase=args.paraphrase,
        )


if __name__ == "__main__":
    main()
