/* ==========================================================================
   BioCore Web App — Frontend Logic (Calls FastAPI Backend /api/*)
   ========================================================================== */

(() => {
  "use strict";

  const STORAGE_KEYS = {
    sessions: "biocore_rag_sessions_v1",
    theme: "biocore_rag_theme_v1",
    apiKey: "biocore_rag_apikey_v1",
  };

  // Global app state
  const state = {
    filters: {}, // { "12": { "Chương 1": ["Bài 1: ...", ...] } }
    sessions: [],
    currentSessionId: null,
    isSendingChat: false,
    pendingImage: null, // { dataUrl, thumbUrl, mime, name }
    currentQuiz: null,
    quizSubmitted: false,
    health: null,
  };

  // DOM refs
  const $ = (id) => document.getElementById(id);

  // ========================================================================
  // HELPERS: API, MARKDOWN + KATEX, TOAST, LIGHTBOX
  // ========================================================================
  function getApiHeaders() {
    const headers = { "Content-Type": "application/json" };
    const customKey = (localStorage.getItem(STORAGE_KEYS.apiKey) || "").trim();
    if (customKey) {
      headers["X-Gemini-Api-Key"] = customKey;
    }
    return headers;
  }

  async function apiRequest(path, options = {}) {
    const resp = await fetch(path, {
      ...options,
      headers: { ...getApiHeaders(), ...(options.headers || {}) },
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Lỗi máy chủ (${resp.status})`);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /**
   * Render Markdown + KaTeX an toàn (bảo vệ biểu thức $...$ / $$...$$ khỏi bị marked làm hỏng dấu gạch chéo)
   */
  function renderMarkdownInto(el, rawText) {
    // Tự vá lỗi \t -> tab trong LaTeX cũ (ví dụ "\text{}" bị biến thành "<TAB>ext{}")
    const src = String(rawText || "").replace(/\t(ext|imes|o)\b/g, "\\t$1");
    const mathPlaceholders = [];
    const protectedText = src.replace(/(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$)/g, (match) => {
      const idx = mathPlaceholders.length;
      mathPlaceholders.push(match);
      return `@@BIOMATH_${idx}@@`;
    });

    let htmlStr = window.marked
      ? window.marked.parse(protectedText, { breaks: true, gfm: true })
      : escapeHtml(protectedText).replace(/\n/g, "<br>");

    htmlStr = htmlStr.replace(/@@BIOMATH_(\d+)@@/g, (_, idx) => escapeHtml(mathPlaceholders[Number(idx)] || ""));
    el.innerHTML = htmlStr;

    if (typeof window.renderMathInElement === "function") {
      try {
        window.renderMathInElement(el, {
          delimiters: [
            { left: "$$", right: "$$", display: true },
            { left: "$", right: "$", display: false },
            { left: "\\(", right: "\\)", display: false },
            { left: "\\[", right: "\\]", display: true },
          ],
          throwOnError: false,
        });
      } catch (_) {}
    }
  }

  let toastTimer = null;
  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("show"), 2600);
  }

  function openLightbox(imgUrl, caption, driveUrl = "") {
    if (!imgUrl) return;
    $("lightboxImg").src = imgUrl;
    $("lightboxCaption").textContent = caption || "Hình minh hoạ SGK";
    const driveLink = $("lightboxDrive");
    if (driveUrl) {
      driveLink.href = driveUrl;
      driveLink.style.display = "inline";
    } else {
      driveLink.style.display = "none";
    }
    $("lightbox").classList.add("open");
    $("lightbox").setAttribute("aria-hidden", "false");
  }

  function closeLightbox() {
    $("lightbox").classList.remove("open");
    $("lightbox").setAttribute("aria-hidden", "true");
    $("lightboxImg").src = "";
  }

  // ========================================================================
  // THEME & NAVIGATION
  // ========================================================================
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(STORAGE_KEYS.theme, theme);
    $("iconSun").style.display = theme === "dark" ? "block" : "none";
    $("iconMoon").style.display = theme === "light" ? "block" : "none";
  }

  function switchTab(tabName) {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      const isActive = btn.dataset.tab === tabName;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", String(isActive));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
    closeMobileSidebar();
  }

  function openMobileSidebar() {
    $("sidebar").classList.add("open");
    $("sidebarOverlay").classList.add("open");
  }

  function closeMobileSidebar() {
    $("sidebar").classList.remove("open");
    $("sidebarOverlay").classList.remove("open");
  }

  // ========================================================================
  // HEALTH & FILTERS (/api/health, /api/filters)
  // ========================================================================
  async function loadHealth() {
    const pill = $("statusBadge");
    const txt = $("statusText");
    try {
      const h = await apiRequest("/api/health");
      state.health = h;
      if (h.chroma_db_found && h.vector_count > 0) {
        pill.className = "status-pill ok";
        txt.textContent = `${h.vector_count.toLocaleString("vi-VN")} đoạn SGK`;
      } else {
        pill.className = "status-pill err";
        txt.textContent = "Thiếu chroma_db";
      }
      renderSettingsHealth();
    } catch (err) {
      pill.className = "status-pill err";
      txt.textContent = "Mất kết nối API";
    }
  }

  function renderSettingsHealth() {
    const box = $("settingsHealthInfo");
    const h = state.health;
    if (!h) {
      box.textContent = "Chưa kết nối được Backend FastAPI.";
      return;
    }
    const hasCustom = Boolean((localStorage.getItem(STORAGE_KEYS.apiKey) || "").trim());
    box.innerHTML = `
      <div>• Vector DB (ChromaDB): <strong>${h.chroma_db_found ? `Sẵn sàng (${h.vector_count.toLocaleString("vi-VN")} đoạn)` : "Chưa tìm thấy"}</strong></div>
      <div>• Thư mục ảnh SGK: <strong>${h.image_dir_found ? "Đã kết nối (/images)" : "Chưa tìm thấy"}</strong></div>
      <div>• Khóa API đang dùng: <strong>${hasCustom ? "Khóa tuỳ chọn trên trình duyệt" : h.api_key_configured ? "Khóa mặc định (.env)" : "Chưa cấu hình"}</strong></div>
    `;
  }

  function naturalLessonSort(a, b) {
    const isRevA = a.toLowerCase().startsWith("ôn tập") ? 1 : 0;
    const isRevB = b.toLowerCase().startsWith("ôn tập") ? 1 : 0;
    if (isRevA !== isRevB) return isRevA - isRevB;
    const numA = parseInt((a.match(/\d+/) || ["9999"])[0], 10);
    const numB = parseInt((b.match(/\d+/) || ["9999"])[0], 10);
    if (numA !== numB) return numA - numB;
    return a.localeCompare(b, "vi");
  }

  function getLessonsForGrade(lop) {
    const chMap = state.filters[String(lop)] || {};
    const list = [];
    Object.keys(chMap).forEach((ch) => {
      (chMap[ch] || []).forEach((bai) => {
        const clean = String(bai || "").trim();
        if (clean && !list.includes(clean)) list.push(clean);
      });
    });
    return list.sort(naturalLessonSort);
  }

  async function loadFilters() {
    try {
      const data = await apiRequest("/api/filters");
      state.filters = data.filters || {};
      const grades = Object.keys(state.filters)
        .map(Number)
        .sort((a, b) => a - b);

      // Tab 1: Chat
      const chatLop = $("chatLop");
      chatLop.innerHTML = '<option value="">Tất cả lớp (6–12)</option>';
      grades.forEach((g) => {
        const opt = document.createElement("option");
        opt.value = String(g);
        opt.textContent = g <= 9 ? `KHTN Lớp ${g}` : `Sinh học Lớp ${g}`;
        chatLop.appendChild(opt);
      });

      // Tab 2: Quiz & Tab 3: Study Helper
      const quizLop = $("quizLop");
      const studyLop = $("studyLop");
      quizLop.innerHTML = "";
      studyLop.innerHTML = "";
      grades.forEach((g) => {
        const label = g <= 9 ? `KHTN Lớp ${g}` : `Sinh học Lớp ${g}`;
        quizLop.add(new Option(label, String(g)));
        studyLop.add(new Option(label, String(g)));
      });

      const defaultGrade = grades.includes(12) ? "12" : String(grades[grades.length - 1] || "");
      if (defaultGrade) {
        quizLop.value = defaultGrade;
        studyLop.value = defaultGrade;
        populateQuizLessons(defaultGrade);
        populateStudyLessons(defaultGrade);
      }
    } catch (err) {
      showToast(`Không tải được bộ lọc: ${err.message}`);
    }
  }

  function syncChatFilterControls() {
    const lop = $("chatLop").value;
    const chSel = $("chatChuong");
    const baiSel = $("chatBai");
    const clearBtn = $("btnClearFilter");

    if (!lop) {
      chSel.innerHTML = '<option value="">Tất cả chương</option>';
      chSel.disabled = true;
      baiSel.innerHTML = '<option value="">Tất cả bài</option>';
      baiSel.disabled = true;
      clearBtn.style.display = "none";
      return;
    }

    clearBtn.style.display = "inline-flex";
    const chMap = state.filters[lop] || {};
    const prevCh = chSel.value;
    chSel.innerHTML = '<option value="">Tất cả chương</option>';
    Object.keys(chMap).forEach((ch) => {
      chSel.add(new Option(ch, ch));
    });
    chSel.disabled = false;
    if (prevCh && chMap[prevCh]) {
      chSel.value = prevCh;
    }
    syncChatBaiControl();
  }

  function syncChatBaiControl() {
    const lop = $("chatLop").value;
    const ch = $("chatChuong").value;
    const baiSel = $("chatBai");
    if (!lop) {
      baiSel.innerHTML = '<option value="">Tất cả bài</option>';
      baiSel.disabled = true;
      return;
    }
    const bais = ch ? (state.filters[lop]?.[ch] || []) : getLessonsForGrade(lop);
    const prevBai = baiSel.value;
    baiSel.innerHTML = '<option value="">Tất cả bài</option>';
    bais.forEach((b) => baiSel.add(new Option(b, b)));
    baiSel.disabled = false;
    if (prevBai && bais.includes(prevBai)) {
      baiSel.value = prevBai;
    }
  }

  function populateQuizLessons(lop) {
    const sel = $("quizBai");
    sel.innerHTML = '<option value="">Tổng hợp cả lớp</option>';
    getLessonsForGrade(lop).forEach((b) => sel.add(new Option(b, b)));
  }

  function populateStudyLessons(lop) {
    const sel = $("studyBai");
    sel.innerHTML = "";
    const lessons = getLessonsForGrade(lop);
    lessons.forEach((b) => sel.add(new Option(b, b)));
  }

  // ========================================================================
  // TAB 1: CHAT SESSIONS, RENDERING, SEND & FEEDBACK
  // ========================================================================
  function loadSessions() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_KEYS.sessions) || "[]");
      state.sessions = Array.isArray(raw) ? raw : [];
    } catch {
      state.sessions = [];
    }
    if (state.sessions.length === 0) {
      createNewSession(false);
    } else {
      state.currentSessionId = state.sessions[0].id;
    }
  }

  function saveSessions() {
    try {
      localStorage.setItem(STORAGE_KEYS.sessions, JSON.stringify(state.sessions.slice(0, 25)));
    } catch (_) {}
  }

  function getCurrentSession() {
    return state.sessions.find((s) => s.id === state.currentSessionId) || state.sessions[0];
  }

  function createNewSession(switchToChatTab = true) {
    const id = `c_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    state.sessions.unshift({
      id,
      title: "Cuộc trò chuyện mới",
      messages: [],
      createdAt: Date.now(),
    });
    state.currentSessionId = id;
    saveSessions();
    renderHistoryList();
    renderChatMessages();
    if (switchToChatTab) switchTab("chat");
    $("chatInput").focus();
  }

  function deleteSession(id, e) {
    e.stopPropagation();
    state.sessions = state.sessions.filter((s) => s.id !== id);
    if (state.sessions.length === 0) {
      createNewSession(false);
      return;
    }
    if (state.currentSessionId === id) {
      state.currentSessionId = state.sessions[0].id;
    }
    saveSessions();
    renderHistoryList();
    renderChatMessages();
  }

  function renderHistoryList() {
    const list = $("chatHistoryList");
    list.innerHTML = "";
    const nonEmpty = state.sessions.filter((s) => s.messages.length > 0 || s.id === state.currentSessionId);
    nonEmpty.forEach((s) => {
      const item = document.createElement("div");
      item.className = `history-item${s.id === state.currentSessionId ? " active" : ""}`;
      item.innerHTML = `
        <span class="history-title">${escapeHtml(s.title)}</span>
        <button class="history-del" title="Xóa cuộc trò chuyện" aria-label="Xóa">×</button>
      `;
      item.addEventListener("click", () => {
        state.currentSessionId = s.id;
        renderHistoryList();
        renderChatMessages();
        switchTab("chat");
      });
      item.querySelector(".history-del").addEventListener("click", (e) => deleteSession(s.id, e));
      list.appendChild(item);
    });
  }

  function buildSourcesHtml(sources) {
    if (!Array.isArray(sources) || sources.length === 0) return "";
    const cards = sources
      .map((s) => {
        const book = Number(s.lop) <= 9 ? `KHTN ${s.lop}` : `Sinh học ${s.lop}`;
        const simPct = Math.round(Math.max(0, Math.min(1, Number(s.similarity || 0))) * 100);
        const pageStr = s.trang ? `Trang ${s.trang}` : "";
        const title = [book, s.bai, pageStr].filter(Boolean).join(" · ");
        const imgTag = s.image_url
          ? `<img class="source-thumb" src="${escapeHtml(s.image_url)}" alt="${escapeHtml(title)}" loading="lazy" data-caption="${escapeHtml(title)}" data-drive="${escapeHtml(s.link_anh_drive || "")}" />`
          : "";
        return `
          <div class="source-card">
            <div class="source-meta">
              <span>${escapeHtml(title)}</span>
              ${simPct ? `<span class="sim-tag">${simPct}%</span>` : ""}
            </div>
            ${imgTag}
            <div class="source-snippet">${escapeHtml(s.snippet || "")}</div>
          </div>
        `;
      })
      .join("");

    const imgCount = sources.filter((s) => s.image_url).length;
    const summaryLabel = `📚 Nguồn SGK trích dẫn (${sources.length}${imgCount ? ` · ${imgCount} hình minh hoạ` : ""})`;
    return `
      <div class="sources-wrap">
        <details class="sources-details" ${imgCount > 0 ? "open" : ""}>
          <summary>${summaryLabel}</summary>
          <div class="sources-grid">${cards}</div>
        </details>
      </div>
    `;
  }

  function bindLightboxThumbs(container) {
    container.querySelectorAll(".source-thumb, .q-image, .user-upload-img").forEach((img) => {
      img.addEventListener("click", () => {
        openLightbox(img.src, img.dataset.caption || img.alt, img.dataset.drive || "");
      });
      img.addEventListener("error", () => {
        img.style.display = "none";
      });
    });
  }

  function resizeDataUrl(dataUrl, maxSide, quality = 0.82) {
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => {
        let { width, height } = img;
        if (Math.max(width, height) > maxSide) {
          const scale = maxSide / Math.max(width, height);
          width = Math.round(width * scale);
          height = Math.round(height * scale);
        }
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, width, height);
        resolve(canvas.toDataURL("image/jpeg", quality));
      };
      img.onerror = () => resolve(dataUrl);
      img.src = dataUrl;
    });
  }

  async function attachImageFile(file) {
    if (!file || !file.type.startsWith("image/")) {
      showToast("Vui lòng chọn tệp hình ảnh (PNG, JPG, WEBP).");
      return;
    }
    if (file.size > 12 * 1024 * 1024) {
      showToast("Ảnh vượt quá 12 MB, vui lòng chọn ảnh nhẹ hơn.");
      return;
    }
    const reader = new FileReader();
    reader.onload = async () => {
      const rawUrl = String(reader.result || "");
      const sendUrl = await resizeDataUrl(rawUrl, 1280, 0.88);
      const thumbUrl = await resizeDataUrl(rawUrl, 360, 0.72);
      state.pendingImage = {
        dataUrl: sendUrl,
        thumbUrl,
        mime: "image/jpeg",
        name: file.name || "anh_dan_vao.png",
      };
      $("composerPreviewImg").src = thumbUrl;
      $("composerPreviewName").textContent = state.pendingImage.name;
      $("composerPreview").style.display = "inline-flex";
      $("chatInput").focus();
    };
    reader.readAsDataURL(file);
  }

  function clearPendingImage() {
    state.pendingImage = null;
    $("chatImageInput").value = "";
    $("composerPreviewImg").src = "";
    $("composerPreview").style.display = "none";
  }

  function renderChatMessages() {
    const sess = getCurrentSession();
    const wrap = $("chatMessages");
    const empty = $("chatEmptyState");
    wrap.innerHTML = "";

    if (!sess || sess.messages.length === 0) {
      empty.style.display = "block";
      return;
    }
    empty.style.display = "none";

    sess.messages.forEach((m, idx) => {
      const row = document.createElement("div");
      row.className = `msg-row ${m.role}`;

      if (m.role === "user") {
        const imgHtml = m.image_thumb
          ? `<img class="user-upload-img" src="${escapeHtml(m.image_thumb)}" alt="${escapeHtml(m.image_name || "Ảnh tải lên")}" data-caption="${escapeHtml(m.image_name || "Ảnh bạn đã tải lên")}" />`
          : "";
        const txtHtml = m.content ? `<div>${escapeHtml(m.content)}</div>` : "";
        row.innerHTML = `<div class="msg-bubble-user">${imgHtml}${txtHtml}</div>`;
        bindLightboxThumbs(row);
      } else {
        const card = document.createElement("div");
        card.className = `msg-assistant${m.is_out_of_scope ? " oos" : ""}`;

        const body = document.createElement("div");
        body.className = "md-body";
        renderMarkdownInto(body, m.content);
        card.appendChild(body);

        if (m.sources && m.sources.length > 0) {
          const srcDiv = document.createElement("div");
          srcDiv.innerHTML = buildSourcesHtml(m.sources);
          card.appendChild(srcDiv.firstElementChild);
        }

        const footer = document.createElement("div");
        footer.className = "msg-footer";

        // Follow-up suggestions (3 nút bấm tự gửi câu hỏi tiếp theo)
        if (m.follow_ups && m.follow_ups.length > 0) {
          const fRow = document.createElement("div");
          fRow.className = "followups-row";
          m.follow_ups.slice(0, 3).forEach((qText) => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "followup-chip";
            btn.textContent = `↪ ${qText}`;
            btn.addEventListener("click", () => sendChatQuestion(qText));
            fRow.appendChild(btn);
          });
          footer.appendChild(fRow);
        }

        // Feedback buttons 👍 / 👎
        const prevQuestion = idx > 0 && sess.messages[idx - 1].role === "user" ? sess.messages[idx - 1].content : "";
        const fbRow = document.createElement("div");
        fbRow.className = "feedback-row";

        const btnUp = document.createElement("button");
        btnUp.type = "button";
        btnUp.className = `fb-btn${m.rating === "up" ? " active-up" : ""}`;
        btnUp.innerHTML = "👍 <span>Hữu ích</span>";
        btnUp.addEventListener("click", () => submitFeedback(m, prevQuestion, "up", btnUp, btnDown));

        const btnDown = document.createElement("button");
        btnDown.type = "button";
        btnDown.className = `fb-btn${m.rating === "down" ? " active-down" : ""}`;
        btnDown.innerHTML = "👎 <span>Chưa ổn</span>";
        btnDown.addEventListener("click", () => submitFeedback(m, prevQuestion, "down", btnUp, btnDown));

        fbRow.appendChild(btnUp);
        fbRow.appendChild(btnDown);
        footer.appendChild(fbRow);

        card.appendChild(footer);
        bindLightboxThumbs(card);
        row.appendChild(card);
      }

      wrap.appendChild(row);
    });

    const sc = $("chatScroll");
    sc.scrollTop = sc.scrollHeight;
  }

  async function submitFeedback(msgObj, question, rating, btnUp, btnDown) {
    let comment = "";
    if (rating === "down" && msgObj.rating !== "down") {
      comment = window.prompt("Góp ý ngắn để nhóm cải thiện câu trả lời (có thể bỏ trống):", "") || "";
    }
    try {
      await apiRequest("/api/feedback", {
        method: "POST",
        body: JSON.stringify({
          question: question || "",
          answer: msgObj.content || "",
          rating,
          comment,
        }),
      });
      msgObj.rating = rating;
      saveSessions();
      btnUp.classList.toggle("active-up", rating === "up");
      btnDown.classList.toggle("active-down", rating === "down");
      showToast(rating === "up" ? "Cảm ơn đánh giá hữu ích của bạn!" : "Đã ghi nhận góp ý của bạn.");
    } catch (err) {
      showToast(`Không lưu được đánh giá: ${err.message}`);
    }
  }

  async function sendChatQuestion(forcedText = null) {
    if (state.isSendingChat) return;
    const input = $("chatInput");
    const question = (forcedText !== null ? forcedText : input.value).trim();
    const attachedImg = forcedText === null ? state.pendingImage : null;
    if (!question && !attachedImg) return;

    const sess = getCurrentSession();
    const historyPayload = sess.messages.slice(-6).map((m) => ({
      role: m.role,
      content: m.content,
    }));

    const displayQuestion = question || "Phân tích hình ảnh sinh học này giúp mình";
    if (sess.messages.length === 0) {
      const titleBase = question || `Ảnh: ${attachedImg?.name || "Sinh học"}`;
      sess.title = titleBase.length > 34 ? `${titleBase.slice(0, 34)}...` : titleBase;
    }

    sess.messages.push({
      role: "user",
      content: displayQuestion,
      image_thumb: attachedImg ? attachedImg.thumbUrl : null,
      image_name: attachedImg ? attachedImg.name : null,
    });
    saveSessions();
    if (forcedText === null) {
      input.value = "";
      input.style.height = "auto";
      clearPendingImage();
    }
    renderHistoryList();
    renderChatMessages();

    // Typing placeholder
    state.isSendingChat = true;
    $("btnSendChat").disabled = true;
    const wrap = $("chatMessages");
    const typingRow = document.createElement("div");
    typingRow.className = "msg-row assistant";
    typingRow.innerHTML = `
      <div class="msg-assistant">
        <div class="typing-indicator">
          <span>${attachedImg ? "Đang phân tích hình ảnh & tra cứu SGK" : "Đang tra cứu SGK và tổng hợp câu trả lời"}</span>
          <span class="typing-dots"><span></span><span></span><span></span></span>
        </div>
      </div>
    `;
    wrap.appendChild(typingRow);
    $("chatScroll").scrollTop = $("chatScroll").scrollHeight;

    const lopVal = $("chatLop").value ? Number($("chatLop").value) : null;
    const chuongVal = $("chatChuong").value || null;
    const baiVal = $("chatBai").value || null;

    try {
      const payload = {
        question,
        lop: lopVal,
        chuong: chuongVal,
        bai: baiVal,
        top_k: 5,
        history: historyPayload,
      };
      if (attachedImg) {
        payload.image_base64 = attachedImg.dataUrl;
        payload.image_mime = attachedImg.mime;
      }
      const res = await apiRequest("/api/chat", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      sess.messages.push({
        role: "assistant",
        content: res.answer || "Không nhận được phản hồi.",
        is_out_of_scope: Boolean(res.is_out_of_scope),
        sources: res.sources || [],
        follow_ups: res.follow_ups || [],
        rating: null,
      });
      saveSessions();
    } catch (err) {
      sess.messages.push({
        role: "assistant",
        content: `⚠️ **Không thể xử lý yêu cầu:** ${err.message}`,
        is_out_of_scope: true,
        sources: [],
        follow_ups: [],
        rating: null,
      });
      saveSessions();
    } finally {
      state.isSendingChat = false;
      $("btnSendChat").disabled = false;
      renderChatMessages();
    }
  }

  // ========================================================================
  // TAB 2: INTERACTIVE 3-TYPE QUIZ (/api/quiz)
  // ========================================================================
  function normalizeShortAnswer(s) {
    return String(s || "")
      .toLowerCase()
      .normalize("NFC")
      .replace(/[.,;:!?()'"`]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function extractMcqLetter(str) {
    const m = String(str || "").trim().match(/^([A-Da-d])(?:[\.\:\)\s]|$)/);
    return m ? m[1].toUpperCase() : "";
  }

  function detectQuestionKind(q) {
    const t = String(q.dang_cau_hoi || "").toLowerCase();
    const opts = Array.isArray(q.cac_phuong_an) ? q.cac_phuong_an : [];
    if (t.includes("ngắn") || opts.length === 0) return "short";
    if (t.includes("đúng") || t.includes("sai")) return "tf";
    return "mcq";
  }

  async function handleGenerateQuiz(e) {
    e.preventDefault();
    const lop = Number($("quizLop").value);
    const bai = $("quizBai").value || null;
    const num_questions = Number($("quizCount").value) || 6;
    const muc_do = $("quizLevel").value || null;
    const question_types = Array.from(document.querySelectorAll('input[name="qtype"]:checked')).map((el) => el.value);

    if (question_types.length === 0) {
      showToast("Hãy chọn ít nhất 1 dạng câu hỏi.");
      return;
    }

    $("btnGenQuiz").disabled = true;
    $("quizLoading").style.display = "flex";
    $("quizScoreBanner").style.display = "none";
    $("quizContainer").innerHTML = "";
    $("btnPrintQuiz").style.display = "none";

    try {
      const res = await apiRequest("/api/quiz", {
        method: "POST",
        body: JSON.stringify({
          lop,
          bai,
          num_questions,
          question_types,
          muc_do,
        }),
      });
      state.currentQuiz = res;
      state.quizSubmitted = false;
      renderQuizQuestions();
    } catch (err) {
      $("quizContainer").innerHTML = `<div class="quiz-card wrong">⚠️ ${escapeHtml(err.message)}</div>`;
    } finally {
      $("btnGenQuiz").disabled = false;
      $("quizLoading").style.display = "none";
    }
  }

  function renderQuizQuestions() {
    const quiz = state.currentQuiz;
    const container = $("quizContainer");
    container.innerHTML = "";
    $("quizScoreBanner").style.display = "none";

    if (!quiz || !Array.isArray(quiz.questions) || quiz.questions.length === 0) {
      container.innerHTML = '<div class="quiz-card">Không tạo được câu hỏi cho bài này. Bạn hãy thử lại hoặc chọn "Tổng hợp cả lớp".</div>';
      return;
    }

    $("btnPrintQuiz").style.display = "inline-flex";

    quiz.questions.forEach((q, idx) => {
      const kind = detectQuestionKind(q);
      const card = document.createElement("div");
      card.className = "quiz-card";
      card.dataset.qidx = String(idx);

      const head = document.createElement("div");
      head.className = "quiz-head";
      head.innerHTML = `
        <span class="q-badge">Câu ${idx + 1}</span>
        <span class="q-badge-muted">${escapeHtml(q.dang_cau_hoi || "Trắc nghiệm")}</span>
        ${q.muc_do ? `<span class="q-badge-muted">${escapeHtml(q.muc_do)}</span>` : ""}
      `;
      card.appendChild(head);

      const stem = document.createElement("div");
      stem.className = "q-stem md-body";
      renderMarkdownInto(stem, q.cau_hoi || "");
      card.appendChild(stem);

      if (q.image_url) {
        const img = document.createElement("img");
        img.className = "q-image";
        img.src = q.image_url;
        img.alt = `Hình minh hoạ Câu ${idx + 1}`;
        img.dataset.caption = `Câu ${idx + 1} — ${q.nguon_tham_khao || ""}`;
        card.appendChild(img);
      }

      if (kind === "short") {
        const input = document.createElement("input");
        input.type = "text";
        input.className = "bio-input";
        input.name = `quiz_ans_${idx}`;
        input.placeholder = "Nhập câu trả lời ngắn của bạn...";
        card.appendChild(input);
      } else {
        const opts = Array.isArray(q.cac_phuong_an) && q.cac_phuong_an.length > 0
          ? q.cac_phuong_an
          : ["Đúng", "Sai"];
        const isBinaryTf = kind === "tf" && opts.length === 2;
        const optWrap = document.createElement("div");
        optWrap.className = `q-options${isBinaryTf ? " tf-grid" : ""}`;

        opts.forEach((optText, oi) => {
          const lbl = document.createElement("label");
          lbl.className = "q-opt";
          lbl.dataset.optValue = String(optText);

          const radio = document.createElement("input");
          radio.type = "radio";
          radio.name = `quiz_ans_${idx}`;
          radio.value = String(optText);
          radio.id = `q_${idx}_o_${oi}`;

          const span = document.createElement("span");
          span.className = "md-body";
          renderMarkdownInto(span, String(optText));

          lbl.appendChild(radio);
          lbl.appendChild(span);
          optWrap.appendChild(lbl);
        });
        card.appendChild(optWrap);
      }

      const explain = document.createElement("div");
      explain.className = "q-explain";
      explain.style.display = "none";
      card.appendChild(explain);

      bindLightboxThumbs(card);
      container.appendChild(card);
    });

    const submitWrap = document.createElement("div");
    submitWrap.className = "quiz-submit-wrap no-print";
    submitWrap.innerHTML = `
      <button type="button" id="btnSubmitQuiz" class="btn-primary">Nộp bài & Chấm điểm</button>
    `;
    container.appendChild(submitWrap);
    $("btnSubmitQuiz").addEventListener("click", gradeQuiz);
  }

  function isAnswerCorrect(q, userVal, kind) {
    const gt = String(q.dap_an_dung || "").trim();
    const uv = String(userVal || "").trim();
    if (!uv) return false;

    if (kind === "mcq") {
      const gtLtr = extractMcqLetter(gt);
      const uLtr = extractMcqLetter(uv);
      if (gtLtr && uLtr) return gtLtr === uLtr;
      return normalizeShortAnswer(uv) === normalizeShortAnswer(gt) ||
        normalizeShortAnswer(uv).includes(normalizeShortAnswer(gt));
    }

    if (kind === "tf") {
      const uNorm = normalizeShortAnswer(uv);
      const gNorm = normalizeShortAnswer(gt);
      if (gNorm.startsWith("đúng") || gNorm === "dung") return uNorm.startsWith("đúng") || uNorm === "dung";
      if (gNorm.startsWith("sai")) return uNorm.startsWith("sai");
      return uNorm === gNorm;
    }

    // Short answer: đối chiếu mềm (không phân biệt hoa/thường, dấu câu thừa)
    const uNorm = normalizeShortAnswer(uv);
    const gNorm = normalizeShortAnswer(gt);
    return uNorm === gNorm || (uNorm.length >= 2 && gNorm.includes(uNorm)) || (gNorm.length >= 2 && uNorm.includes(gNorm));
  }

  function gradeQuiz() {
    if (!state.currentQuiz || state.quizSubmitted) return;
    state.quizSubmitted = true;

    const questions = state.currentQuiz.questions;
    let correctCount = 0;

    questions.forEach((q, idx) => {
      const card = document.querySelector(`.quiz-card[data-qidx="${idx}"]`);
      if (!card) return;
      const kind = detectQuestionKind(q);

      let userVal = "";
      if (kind === "short") {
        const inp = card.querySelector(`input[name="quiz_ans_${idx}"]`);
        userVal = inp ? inp.value.trim() : "";
        if (inp) inp.disabled = true;
      } else {
        const checked = card.querySelector(`input[name="quiz_ans_${idx}"]:checked`);
        userVal = checked ? checked.value : "";
        card.querySelectorAll(`input[name="quiz_ans_${idx}"]`).forEach((r) => (r.disabled = true));
      }

      const ok = isAnswerCorrect(q, userVal, kind);
      if (ok) correctCount += 1;

      card.classList.add(ok ? "correct" : "wrong");

      // Tô xanh đáp án đúng & tô đỏ lựa chọn sai
      if (kind !== "short") {
        card.querySelectorAll(".q-opt").forEach((lbl) => {
          const val = lbl.dataset.optValue || "";
          const optIsGt = isAnswerCorrect(q, val, kind);
          if (optIsGt) lbl.classList.add("opt-correct");
          else if (val === userVal && !ok) lbl.classList.add("opt-wrong");
        });
      }

      const exp = card.querySelector(".q-explain");
      exp.style.display = "block";
      exp.innerHTML = `
        <div class="ans-line">${ok ? "✅ Chính xác" : "❌ Chưa đúng"} · Đáp án chuẩn: ${escapeHtml(q.dap_an_dung || "")}</div>
        <div class="exp-body md-body"></div>
        ${q.nguon_tham_khao ? `<div class="ref-line">📚 Nguồn: ${escapeHtml(q.nguon_tham_khao)}</div>` : ""}
      `;
      renderMarkdownInto(exp.querySelector(".exp-body"), q.giai_thich || "");
    });

    const total = questions.length;
    const score10 = total > 0 ? ((correctCount / total) * 10).toFixed(1) : "0.0";
    const banner = $("quizScoreBanner");
    banner.style.display = "flex";
    banner.innerHTML = `
      <div>
        <div class="score-main">Kết quả: ${correctCount} / ${total} câu đúng (${score10} / 10 điểm)</div>
        <div class="panel-sub">Lớp ${state.currentQuiz.lop} · ${escapeHtml(state.currentQuiz.bai || "Tổng hợp")}</div>
      </div>
      <button type="button" id="btnRetryNewQuiz" class="btn-outline no-print">Làm đề khác</button>
    `;
    $("btnRetryNewQuiz").addEventListener("click", () => $("quizForm").requestSubmit());

    const submitBtn = $("btnSubmitQuiz");
    if (submitBtn) submitBtn.style.display = "none";
    banner.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // ========================================================================
  // TAB 3: STUDY HELPER (/api/study-helper)
  // ========================================================================
  async function handleStudyHelper(e) {
    e.preventDefault();
    const lop = Number($("studyLop").value);
    const bai = $("studyBai").value;
    if (!lop || !bai) return;

    $("btnGenStudy").disabled = true;
    $("studyLoading").style.display = "flex";
    $("studyResult").style.display = "none";
    $("btnPrintStudy").style.display = "none";

    try {
      const res = await apiRequest("/api/study-helper", {
        method: "POST",
        body: JSON.stringify({ lop, bai }),
      });

      const box = $("studyResult");
      box.style.display = "block";
      const book = lop <= 9 ? `SGK KHTN ${lop}` : `SGK Sinh học ${lop}`;
      box.innerHTML = `
        <div class="study-header-meta">
          <span class="q-badge">${escapeHtml(book)}</span>
          <span class="q-badge-muted">${escapeHtml(res.bai || bai)}</span>
        </div>
        <div id="studyMdBody" class="md-body"></div>
        ${buildSourcesHtml(res.sources || [])}
      `;
      renderMarkdownInto($("studyMdBody"), res.summary || "");
      bindLightboxThumbs(box);
      $("btnPrintStudy").style.display = "inline-flex";
    } catch (err) {
      $("studyResult").style.display = "block";
      $("studyResult").innerHTML = `<div class="md-body">⚠️ ${escapeHtml(err.message)}</div>`;
    } finally {
      $("btnGenStudy").disabled = false;
      $("studyLoading").style.display = "none";
    }
  }

  // ========================================================================
  // SETTINGS MODAL
  // ========================================================================
  function openSettings() {
    $("inputApiKey").value = localStorage.getItem(STORAGE_KEYS.apiKey) || "";
    renderSettingsHealth();
    $("settingsModal").classList.add("open");
    $("settingsModal").setAttribute("aria-hidden", "false");
  }

  function closeSettings() {
    $("settingsModal").classList.remove("open");
    $("settingsModal").setAttribute("aria-hidden", "true");
  }

  // ========================================================================
  // INIT & EVENT LISTENERS
  // ========================================================================
  function init() {
    // Theme
    const savedTheme = localStorage.getItem(STORAGE_KEYS.theme) || "dark";
    applyTheme(savedTheme);

    $("btnThemeToggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    // Nav tabs
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Mobile sidebar
    $("btnMobileMenu").addEventListener("click", openMobileSidebar);
    $("sidebarOverlay").addEventListener("click", closeMobileSidebar);

    // Chat controls
    $("btnNewChat").addEventListener("click", () => createNewSession(true));
    $("chatLop").addEventListener("change", syncChatFilterControls);
    $("chatChuong").addEventListener("change", syncChatBaiControl);
    $("btnClearFilter").addEventListener("click", () => {
      $("chatLop").value = "";
      syncChatFilterControls();
    });

    // Auto-grow textarea & Enter to send
    const chatInput = $("chatInput");
    chatInput.addEventListener("input", () => {
      chatInput.style.height = "auto";
      chatInput.style.height = `${Math.min(chatInput.scrollHeight, 140)}px`;
    });
    chatInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChatQuestion();
      }
    });
    $("chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      sendChatQuestion();
    });

    // Image upload, Ctrl+V paste, and drag-and-drop
    $("btnAttachImage").addEventListener("click", () => $("chatImageInput").click());
    $("chatImageInput").addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if (f) attachImageFile(f);
    });
    $("btnRemoveImage").addEventListener("click", clearPendingImage);

    chatInput.addEventListener("paste", (e) => {
      const items = e.clipboardData?.items || [];
      for (const it of items) {
        if (it.type && it.type.startsWith("image/")) {
          const f = it.getAsFile();
          if (f) {
            e.preventDefault();
            attachImageFile(f);
            break;
          }
        }
      }
    });

    const composerEl = $("chatForm");
    composerEl.addEventListener("dragover", (e) => {
      e.preventDefault();
      composerEl.classList.add("drag-over");
    });
    composerEl.addEventListener("dragleave", () => composerEl.classList.remove("drag-over"));
    composerEl.addEventListener("drop", (e) => {
      e.preventDefault();
      composerEl.classList.remove("drag-over");
      const f = e.dataTransfer?.files?.[0];
      if (f) attachImageFile(f);
    });

    // Starter chips
    document.querySelectorAll(".starter-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const q = chip.dataset.q || chip.textContent.trim();
        const lop = chip.dataset.lop || "";
        if (lop && state.filters[lop]) {
          $("chatLop").value = lop;
          syncChatFilterControls();
        }
        sendChatQuestion(q);
      });
    });

    // Quiz & Study forms
    $("quizLop").addEventListener("change", (e) => populateQuizLessons(e.target.value));
    $("studyLop").addEventListener("change", (e) => populateStudyLessons(e.target.value));
    $("quizForm").addEventListener("submit", handleGenerateQuiz);
    $("studyForm").addEventListener("submit", handleStudyHelper);
    $("btnPrintQuiz").addEventListener("click", () => window.print());
    $("btnPrintStudy").addEventListener("click", () => window.print());

    // Lightbox events
    $("btnCloseLightbox").addEventListener("click", closeLightbox);
    $("lightbox").addEventListener("click", (e) => {
      if (e.target === $("lightbox")) closeLightbox();
    });

    // Settings events
    $("btnSettings").addEventListener("click", openSettings);
    $("btnMobileSettings").addEventListener("click", openSettings);
    $("btnCloseSettings").addEventListener("click", closeSettings);
    $("settingsModal").addEventListener("click", (e) => {
      if (e.target === $("settingsModal")) closeSettings();
    });
    $("btnSaveApiKey").addEventListener("click", () => {
      const val = $("inputApiKey").value.trim();
      if (val) localStorage.setItem(STORAGE_KEYS.apiKey, val);
      else localStorage.removeItem(STORAGE_KEYS.apiKey);
      closeSettings();
      loadHealth();
      showToast("Đã lưu cài đặt API Key.");
    });
    $("btnClearApiKey").addEventListener("click", () => {
      localStorage.removeItem(STORAGE_KEYS.apiKey);
      $("inputApiKey").value = "";
      loadHealth();
      showToast("Đã chuyển về API Key mặc định (.env).");
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeLightbox();
        closeSettings();
      }
    });

    // Load local chat sessions & backend data
    loadSessions();
    renderHistoryList();
    renderChatMessages();
    loadHealth();
    loadFilters();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
