# Hướng dẫn bàn giao xây dựng Web App HTML (Phần B5 — Nhóm 5)

Tài liệu này dành cho thành viên phụ trách xây dựng giao diện **Web App HTML/CSS/JS** (có thể dùng Antigravity). Toàn bộ phần AI, Vector DB (`chroma_db`) và lõi RAG (`scripts/rag_engine.py`) đã được nối sẵn vào **`server.py`** — bạn chỉ cần chạy Backend và tập trung thiết kế giao diện trong thư mục `web/`.

---

## 1. Cài đặt & chạy Backend trên máy cá nhân

### Bước 1: Tải mã nguồn & dữ liệu
1. Clone repo GitHub về máy:
   ```bash
   git clone https://github.com/hoangkhanh06092007-boop/KPDL-Nhom5-SinhHoc-RAG.git
   cd KPDL-Nhom5-SinhHoc-RAG
   ```
2. Tải **2 thư mục dữ liệu** từ Google Drive nhóm và đặt vào thư mục `data/` đúng cấu trúc sau:
   ```text
   KPDL-Nhom5-SinhHoc-RAG/
   ├── data/
   │   ├── chroma_db/     <-- Tải từ Drive: OCR_SGK_Output/chroma_db
   │   └── Image/         <-- Tải từ Drive: KPDL Sinh học Nhóm 5/Image
   ├── scripts/
   │   └── rag_engine.py
   ├── web/               <-- Bạn code HTML/CSS/JS tại đây (index.html, style.css, app.js)
   ├── server.py
   ├── requirements.txt
   └── .env               <-- Tự tạo ở Bước 2
   ```

### Bước 2: Tạo file `.env` (chứa API key)
Tạo file tên `.env` ở thư mục gốc dự án với nội dung:
```env
GEMINI_API_KEY=dien_api_key_cua_ban_vao_day
```
> **Lưu ý bảo mật:** Tuyệt đối **KHÔNG** đẩy file `.env` và thư mục `data/` lên GitHub! Hãy đảm bảo `.gitignore` đã có 2 dòng `.env` và `data/`.

### Bước 3: Cài thư viện & khởi động server
```bash
pip install -r requirements.txt
uvicorn server:app --reload --port 8000
```
- Mở trình duyệt tại `http://localhost:8000` để xem trang web (`web/index.html`).
- Mở `http://localhost:8000/docs` để xem tài liệu Swagger và bấm **Try it out** kiểm thử trực tiếp từng API.

---

## 2. Danh sách API Backend đã mở sẵn cho JavaScript (`fetch`)

### 1) `GET /api/filters` — Lấy cây bộ lọc Lớp → Chương → Bài
Dùng để đổ dữ liệu vào dropdown chọn lọc trên giao diện.
- **Response mẫu:**
  ```json
  {
    "filters": {
      "12": {
        "Chương 1: Cơ sở phân tử của sự di truyền và biến dị": ["Bài 1", "Bài 2", "..."]
      }
    }
  }
  ```

### 2) `POST /api/chat` — Hỏi đáp RAG có trích dẫn & ảnh SGK
- **Request:**
  ```json
  {
    "question": "Quá trình phiên mã diễn ra như thế nào?",
    "lop": 12,
    "chuong": null,
    "bai": null,
    "top_k": 5,
    "history": [
      {"role": "user", "content": "..."},
      {"role": "assistant", "content": "..."}
    ]
  }
  ```
- **Response:**
  ```json
  {
    "answer": "Quá trình phiên mã gồm 3 bước... [SGK Sinh học 12 – Bài 2, Trang 11]",
    "is_out_of_scope": false,
    "max_similarity": 0.7269,
    "sources": [
      {
        "chunk_id": "...",
        "similarity": 0.7269,
        "lop": 12,
        "chuong": "...",
        "bai": "Bài 2",
        "trang": "11",
        "duong_dan_anh": "Image/Lớp 12/STT12012.PNG",
        "image_url": "/images/L%E1%BB%9Bp%2012/STT12012.PNG",
        "link_anh_drive": "https://drive.google.com/...",
        "snippet": "..."
      }
    ],
    "follow_ups": ["Câu hỏi gợi ý 1?", "Câu hỏi gợi ý 2?", "Câu hỏi gợi ý 3?"]
  }
  ```
- **Lưu ý hiển thị:** Dùng `marked.js` + `KaTeX` (CDN) để hiển thị đẹp Markdown và công thức LaTeX (như `$5'\rightarrow 3'$`). Nếu `source.image_url` khác rỗng, hiển thị thẻ `<img src="${source.image_url}">` và cho phép bấm vào phóng to (lightbox).

### 3) `POST /api/quiz` — Tạo bài kiểm tra tương tác 3 dạng
- **Request:**
  ```json
  {
    "lop": 12,
    "bai": "Bài 2",
    "num_questions": 6,
    "question_types": ["Trắc nghiệm nhiều lựa chọn", "Đúng/Sai", "Trả lời ngắn"],
    "muc_do": null
  }
  ```
- **Response:** Trả về danh sách `questions`, mỗi câu có `dang_cau_hoi`, `muc_do`, `cau_hoi`, `cac_phuong_an`, `dap_an_dung`, `giai_thich`, `nguon_tham_khao`, `image_url`.

### 4) `POST /api/study-helper` — Tóm tắt trọng tâm bài học (hỗ trợ HS/GV)
- **Request:** `{"lop": 12, "bai": "Bài 2"}`
- **Response:** `{"lop": 12, "bai": "Bài 2", "summary": "...", "sources": [...]}`

### 5) `POST /api/feedback` — Lưu đánh giá câu trả lời 👍 / 👎
- **Request:** `{"question": "...", "answer": "...", "rating": "up", "comment": ""}`
- **Response:** `{"status": "saved"}` (lưu vào `data/feedback.jsonl`).

*(Tuỳ chọn bảo mật cho giảng viên chấm bài: giao diện có thể thêm 1 ô cài đặt nhập `GEMINI_API_KEY` tuỳ chọn gửi qua header `X-Gemini-Api-Key`, nếu để trống sẽ dùng key trong `.env`.)*

---

## 3. Checklist giao diện bắt buộc (để đạt trọn 2,0 điểm Phần B5)
- [ ] **Responsive:** Hiển thị gọn đẹp trên cả màn hình máy tính và điện thoại.
- [ ] **Tab Hỏi đáp SGK (Chat):**
  - [ ] Bộ lọc theo Lớp → Chương → Bài (gọi `/api/filters`).
  - [ ] Lưu lịch sử trò chuyện (có nút Tạo cuộc trò chuyện mới).
  - [ ] Hiển thị câu trả lời có Markdown + công thức LaTeX (`marked.js` + `KaTeX`).
  - [ ] Hiển thị danh sách nguồn trích dẫn (Lớp, Bài, Trang, đoạn trích) và **phóng to ảnh SGK** khi bấm vào.
  - [ ] Hiển thị 3 nút **câu hỏi gợi ý tiếp theo** (bấm vào tự gửi hỏi luôn).
  - [ ] Nút đánh giá câu trả lời 👍 / 👎 (gọi `/api/feedback`).
- [ ] **Tab Luyện tập / Kiểm tra:**
  - [ ] Cho chọn Lớp, Bài, Số câu, Dạng câu hỏi, Mức độ.
  - [ ] Làm bài tương tác trực tiếp đủ **3 dạng** (`Trắc nghiệm nhiều lựa chọn`, `Đúng/Sai`, `Trả lời ngắn`).
  - [ ] Bấm Nộp bài → tự chấm điểm, tô xanh/đỏ và hiện giải thích + nguồn SGK.
- [ ] **Tab Hỗ trợ Học sinh / Giáo viên:**
  - [ ] Tóm tắt nhanh trọng tâm bài học (gọi `/api/study-helper`).
  - [ ] Nút In / Tải nhanh phiếu ôn tập hoặc đề kiểm tra (`window.print()`).
