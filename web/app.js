/* Tuteur GANDAL — interface sans dépendance externe (fonctionne sans Internet). */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const state = {
    token: localStorage.getItem("tuteur.token"),
    username: localStorage.getItem("tuteur.username"),
    config: { max_upload_mb: 40, extensions: ["pdf", "pptx", "docx", "txt", "md"], allow_registration: true },
    courses: [],
    currentId: null,
    pollTimer: null,
    streaming: false,
    controller: null,
    askingCourse: null,
    stopping: false,
    mode: "login",
    pendingDelete: null,
  };

  const STATUS = {
    queued: { cls: "pill-off", label: () => "En attente" },
    processing: { cls: "pill-busy", label: (c) => `Lecture · ${c.progress} %` },
    ready: { cls: "pill-ok", label: () => "Prêt" },
    error: { cls: "pill-err", label: () => "Erreur" },
  };
  const UNITS = { pdf: "pages", pptx: "diapos", docx: "parties", txt: "parties", md: "parties" };
  const SUGGESTIONS = [
    "Résume ce cours en quelques points.",
    "Quelles sont les notions les plus importantes ?",
    "Explique-moi la première définition du cours.",
    "Pose-moi trois questions pour m'entraîner.",
  ];

  // ---------- API ---------------------------------------------------------
  async function api(path, options = {}) {
    const headers = Object.assign({}, options.headers || {});
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    if (options.json !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.json);
    }
    let res;
    try {
      res = await fetch(path, { ...options, headers });
    } catch (e) {
      throw new Error("Le serveur du tuteur ne répond pas. Vérifiez votre connexion au réseau GANDAL.");
    }
    if (res.status === 401 && state.token) {
      signOut(true);
      throw new Error("Votre session a expiré : reconnectez-vous.");
    }
    const isJson = (res.headers.get("content-type") || "").includes("application/json");
    const data = isJson ? await res.json() : null;
    if (!res.ok) throw new Error((data && data.detail) || `Erreur ${res.status}. Réessayez dans un instant.`);
    return data;
  }

  // ---------- utilitaires ------------------------------------------------
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtSize = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1).replace(".", ",")} Mo` : `${Math.max(1, Math.round(b / 1024))} Ko`);
  const icon = (id, cls = "icon") => `<svg class="${cls}"><use href="#i-${id}"/></svg>`;
  let toastTimer = null;
  function toast(text, isError = false) {
    const el = $("#toast");
    el.textContent = text;
    el.classList.toggle("is-error", isError);
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 6000 : 3500);
  }
  function pill(course) {
    const st = STATUS[course.status] || STATUS.queued;
    return `<span class="pill ${st.cls}">${esc(st.label(course))}</span>`;
  }

  // ---------- mise en forme des réponses ---------------------------------
  const CITE_RE = /\[((?:p\.|diapo|partie)\s*\d+(?:\s*(?:[,;]|et|à|-|–)\s*(?:(?:p\.|diapo|partie)\s*)?\d+)*)\]/gi;

  function inline(text) {
    let s = esc(text);
    s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(CITE_RE, (_, inner) => `<button type="button" class="cite" data-cite="${inner}">${inner}</button>`);
    return s;
  }

  function renderMarkdown(src) {
    const lines = src.replace(/\r/g, "").split("\n");
    const out = [];
    let para = [];
    let list = null;
    const flushPara = () => { if (para.length) { out.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; } };
    const flushList = () => { if (list) { out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join("")}</${list.tag}>`); list = null; } };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (/^```/.test(line.trim())) {
        flushPara(); flushList();
        const code = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i].trim())) code.push(lines[i++]);
        out.push(`<pre><code>${esc(code.join("\n"))}</code></pre>`);
        continue;
      }
      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) { flushPara(); flushList(); out.push(`<h${heading[1].length <= 2 ? 3 : 4}>${inline(heading[2])}</h${heading[1].length <= 2 ? 3 : 4}>`); continue; }
      const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
      const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (bullet || ordered) {
        flushPara();
        const tag = bullet ? "ul" : "ol";
        if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
        list.items.push((bullet || ordered)[1]);
        continue;
      }
      if (!line.trim()) { flushPara(); flushList(); continue; }
      if (list && /^\s{2,}/.test(line)) { list.items[list.items.length - 1] += " " + line.trim(); continue; }
      flushList();
      para.push(line);
    }
    flushPara(); flushList();
    return out.join("");
  }

  // ---------- connexion ----------------------------------------------------
  function setMode(mode) {
    state.mode = mode;
    const reg = mode === "register";
    $("#tab-login").classList.toggle("is-active", !reg);
    $("#tab-register").classList.toggle("is-active", reg);
    $("#tab-login").setAttribute("aria-selected", String(!reg));
    $("#tab-register").setAttribute("aria-selected", String(reg));
    $("#login-submit").textContent = reg ? "Créer mon compte" : "Se connecter";
    $("#login-password").autocomplete = reg ? "new-password" : "current-password";
    $("#login-error").hidden = true;
  }

  async function submitLogin(ev) {
    ev.preventDefault();
    const username = $("#login-username").value.trim();
    const password = $("#login-password").value;
    const errorEl = $("#login-error");
    errorEl.hidden = true;
    if (username.length < 3 || password.length < (state.mode === "register" ? 6 : 1)) {
      errorEl.textContent = state.mode === "register"
        ? "Choisissez un nom d'au moins 3 caractères et un mot de passe d'au moins 6 caractères."
        : "Indiquez votre nom d'utilisateur et votre mot de passe.";
      errorEl.hidden = false;
      return;
    }
    const btn = $("#login-submit");
    btn.disabled = true;
    try {
      const path = state.mode === "register" ? "/api/auth/register" : "/api/auth/login";
      const data = await api(path, { method: "POST", json: { username, password } });
      state.token = data.token;
      state.username = data.username;
      localStorage.setItem("tuteur.token", data.token);
      localStorage.setItem("tuteur.username", data.username);
      $("#login-password").value = "";
      await enterApp();
    } catch (e) {
      errorEl.textContent = e.message;
      errorEl.hidden = false;
    } finally {
      btn.disabled = false;
    }
  }

  function signOut(expired = false) {
    if (!expired && state.token) api("/api/auth/logout", { method: "POST" }).catch(() => {});
    state.token = null;
    state.courses = [];
    state.currentId = null;
    localStorage.removeItem("tuteur.token");
    clearTimeout(state.pollTimer);
    $("#app-view").hidden = true;
    $("#login-view").hidden = false;
    $("#login-username").value = state.username || "";
    $("#login-username").focus();
  }

  async function enterApp() {
    $("#login-view").hidden = true;
    $("#app-view").hidden = false;
    $("#user-name").textContent = state.username || "";
    $("#greeting").textContent = `Bonjour, ${state.username || ""}.`;
    $("#course-list").innerHTML = '<li class="skeleton"></li><li class="skeleton"></li>';
    checkHealth();
    await refreshCourses();
    const fromHash = (location.hash.match(/c=([a-f0-9]+)/) || [])[1];
    if (fromHash && state.courses.some((c) => c.id === fromHash)) selectCourse(fromHash);
    else showHome();
  }

  async function checkHealth() {
    try {
      const h = await fetch("/api/health").then((r) => r.json());
      const o = h.ollama || {};
      let msg = "";
      if (!o.reachable) msg = "Le serveur de modèles (Ollama) ne répond pas : le dépôt et les questions vont échouer. Prévenez l'équipe IA.";
      else if (!o.embed_model_ready) msg = `Le modèle de recherche « ${h.embed_model} » n'est pas installé sur le serveur.`;
      else if (!o.chat_model_ready) msg = `Le modèle de réponse « ${h.chat_model} » n'est pas installé sur le serveur.`;
      $("#health-text").textContent = msg;
      $("#health-banner").hidden = !msg;
    } catch (_) { /* le bandeau reste masqué */ }
  }

  // ---------- cours ---------------------------------------------------------
  async function refreshCourses() {
    try {
      state.courses = await api("/api/courses");
    } catch (e) {
      $("#course-list").innerHTML = `<li class="list-empty">${esc(e.message)}</li>`;
      return;
    }
    renderCourseList();
    renderHomeSummary();
    const current = state.courses.find((c) => c.id === state.currentId);
    if (current) updateCourseHeader(current);
    clearTimeout(state.pollTimer);
    if (state.courses.some((c) => c.status === "queued" || c.status === "processing")) {
      state.pollTimer = setTimeout(refreshCourses, 2000);
    }
  }

  function renderCourseList() {
    const list = $("#course-list");
    $("#course-count").textContent = state.courses.length ? `${state.courses.length}/${state.config.max_courses_per_user || 10}` : "";
    if (!state.courses.length) {
      list.innerHTML = '<li class="list-empty">Aucun cours pour l\'instant. Déposez un PDF, un PowerPoint ou un Word pour commencer.</li>';
      return;
    }
    list.innerHTML = state.courses.map((c) => {
      const unit = UNITS[c.ext] || "pages";
      const meta = c.status === "ready" ? `${c.pages} ${unit}` : c.ext.toUpperCase();
      return `<li><button type="button" class="course-item" data-id="${c.id}" aria-current="${c.id === state.currentId}">
        ${icon("file")}<span class="course-name" title="${esc(c.title)}">${esc(c.title)}</span>
        <span class="course-sub">${pill(c)}<span class="mono">${esc(meta)}</span></span>
      </button></li>`;
    }).join("");
  }

  function renderHomeSummary() {
    const ready = state.courses.filter((c) => c.status === "ready").length;
    const busy = state.courses.filter((c) => c.status === "queued" || c.status === "processing").length;
    let text;
    if (!state.courses.length) text = "Déposez un cours pour commencer : le tuteur répondra à vos questions en citant les pages.";
    else if (busy) text = `${ready} cours prêt${ready > 1 ? "s" : ""}, ${busy} en cours de lecture. Choisissez un cours à gauche pour poser vos questions.`;
    else text = `${ready} cours prêt${ready > 1 ? "s" : ""}. Choisissez un cours à gauche pour poser vos questions.`;
    $("#home-summary").textContent = text;
  }

  function showHome() {
    state.currentId = null;
    history.replaceState(null, "", location.pathname);
    $("#home").hidden = false;
    $("#course").hidden = true;
    renderCourseList();
  }

  async function selectCourse(id) {
    const course = state.courses.find((c) => c.id === id);
    if (!course) return showHome();
    const changed = state.currentId !== id;
    state.currentId = id;
    history.replaceState(null, "", `#c=${id}`);
    $("#home").hidden = true;
    $("#course").hidden = false;
    renderCourseList();
    if (changed) $("#thread").innerHTML = "";
    updateCourseHeader(course, changed);
  }

  function updateCourseHeader(course, forceThread = false) {
    $("#course-title").textContent = course.title;
    const unit = UNITS[course.ext] || "pages";
    const parts = [course.ext.toUpperCase(), fmtSize(course.size_bytes)];
    if (course.status === "ready") parts.splice(1, 0, `${course.pages} ${unit}`, `${course.chunks} passages`);
    $("#course-meta").textContent = parts.join(" · ");
    $("#course-status").innerHTML = pill(course);
    const busy = course.status === "queued" || course.status === "processing";
    $("#course-processing").hidden = !busy;
    if (busy) {
      const p = course.status === "queued" ? 0 : course.progress;
      $("#progress-bar").style.width = `${Math.max(3, p)}%`;
      $("#processing-text").innerHTML = course.status === "queued"
        ? "<strong>En attente de lecture.</strong> Un autre cours est en cours de traitement."
        : `<strong>Lecture du cours en cours… ${p} %</strong>`;
    }
    $("#course-error").hidden = course.status !== "error";
    if (course.status === "error") $("#course-error-text").textContent = course.error || "Erreur inconnue.";
    const ready = course.status === "ready";
    const wasHidden = $("#composer").hidden;
    $("#composer").hidden = !ready;
    if (ready && (forceThread || wasHidden)) loadMessages(course.id);
  }

  async function loadMessages(courseId) {
    const thread = $("#thread");
    try {
      const messages = await api(`/api/courses/${courseId}/messages`);
      if (state.currentId !== courseId || state.streaming) return;
      thread.innerHTML = "";
      if (!messages.length) return renderSuggestions();
      for (const m of messages) {
        if (m.role === "user") addUserMessage(m.content);
        else addBotMessage(m.content, m.sources);
      }
      scrollToBottom(true);
    } catch (e) {
      thread.innerHTML = `<p class="muted">${esc(e.message)}</p>`;
    }
  }

  function renderSuggestions() {
    $("#thread").innerHTML = `<div class="suggestions"><p>Le cours est prêt. Posez votre première question, ou partez d'une suggestion :</p>
      <div class="suggestion-list">${SUGGESTIONS.map((s) => `<button type="button" class="suggestion">${esc(s)}</button>`).join("")}</div></div>`;
  }

  // ---------- dépôt -----------------------------------------------------------
  async function uploadFile(file) {
    if (!file) return;
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    if (!state.config.extensions.includes(ext)) {
      return toast("Format non pris en charge. Déposez un PDF, un PowerPoint (.pptx), un Word (.docx) ou un fichier texte.", true);
    }
    if (file.size > state.config.max_upload_mb * 1048576) {
      return toast(`Fichier trop lourd : ${state.config.max_upload_mb} Mo au maximum.`, true);
    }
    const btn = $("#upload-btn");
    btn.disabled = true;
    btn.querySelector("span").textContent = "Envoi en cours…";
    try {
      const form = new FormData();
      form.append("file", file);
      const course = await api("/api/courses", { method: "POST", body: form });
      toast(course.status === "ready" ? "Ce cours était déjà dans votre liste." : "Cours reçu. Le tuteur le lit maintenant.");
      await refreshCourses();
      selectCourse(course.id);
    } catch (e) {
      toast(e.message, true);
    } finally {
      btn.disabled = false;
      btn.querySelector("span").textContent = "Déposer un cours";
      $("#file-input").value = "";
    }
  }

  // ---------- suppression -------------------------------------------------
  function askDelete() {
    const course = state.courses.find((c) => c.id === state.currentId);
    if (!course) return;
    state.pendingDelete = course.id;
    $("#dialog-text").textContent = `« ${course.title} » et toutes vos questions sur ce cours seront effacés. Cette action est définitive.`;
    $("#dialog-backdrop").hidden = false;
    $("#dialog-cancel").focus();
  }
  function closeDialog() {
    $("#dialog-backdrop").hidden = true;
    state.pendingDelete = null;
    $("#delete-btn").focus();
  }
  async function confirmDelete() {
    const id = state.pendingDelete;
    if (!id) return;
    $("#dialog-confirm").disabled = true;
    try {
      await api(`/api/courses/${id}`, { method: "DELETE" });
      $("#dialog-backdrop").hidden = true;
      state.pendingDelete = null;
      toast("Cours supprimé.");
      await refreshCourses();
      showHome();
    } catch (e) {
      toast(e.message, true);
    } finally {
      $("#dialog-confirm").disabled = false;
    }
  }

  // ---------- questions ------------------------------------------------------
  function addUserMessage(text) {
    const el = document.createElement("div");
    el.className = "msg-user";
    el.textContent = text;
    $("#thread").appendChild(el);
  }

  function addBotMessage(text = "", sources = []) {
    const wrap = document.createElement("div");
    wrap.className = "msg-bot";
    wrap.innerHTML = `<div class="msg-avatar" aria-hidden="true"><img src="img/gandal-symbole.png" alt=""></div>
      <div class="msg-body"><div class="answer"></div><div class="sources" hidden></div></div>`;
    wrap._sources = sources || [];
    $("#thread").appendChild(wrap);
    if (text) wrap.querySelector(".answer").innerHTML = renderMarkdown(text);
    renderSources(wrap);
    return wrap;
  }

  function renderSources(wrap) {
    const box = wrap.querySelector(".sources");
    const sources = wrap._sources || [];
    if (!sources.length) { box.hidden = true; return; }
    box.hidden = false;
    box.innerHTML = `<p class="sources-title">Passages du cours utilisés pour répondre</p>
      <div class="source-chips">${sources.map((s, i) => `<button type="button" class="source-chip" data-idx="${i}" aria-expanded="false">${icon("book")}${esc(s.label)}</button>`).join("")}</div>
      <div class="excerpt" hidden></div>`;
  }

  function toggleExcerpt(wrap, idx) {
    const s = (wrap._sources || [])[idx];
    const ex = wrap.querySelector(".excerpt");
    if (!s || !ex) return;
    const chips = wrap.querySelectorAll(".source-chip");
    const already = !ex.hidden && ex.dataset.idx === String(idx);
    chips.forEach((c) => c.setAttribute("aria-expanded", "false"));
    if (already) { ex.hidden = true; return; }
    chips[idx].setAttribute("aria-expanded", "true");
    ex.dataset.idx = String(idx);
    ex.innerHTML = `<p class="excerpt-head">Extrait · ${esc(s.label)}</p>${esc(s.text)}`;
    ex.hidden = false;
  }

  function citeToIndex(wrap, citeText) {
    const m = citeText.match(/(p\.|diapo|partie)\s*(\d+)/i);
    if (!m) return -1;
    const kind = { "p.": "page", diapo: "slide", partie: "section" }[m[1].toLowerCase()];
    return (wrap._sources || []).findIndex((s) => s.kind === kind && s.number === Number(m[2]));
  }

  function scrollToBottom(force = false) {
    const main = $("#main");
    const near = main.scrollHeight - main.scrollTop - main.clientHeight < 160;
    if (force || near) main.scrollTop = main.scrollHeight;
  }

  function setStreaming(on) {
    state.streaming = on;
    state.stopping = false;
    $("#question").disabled = on;
    $("#send").hidden = on;
    $("#stop").hidden = !on;
    $("#stop").disabled = false;
  }

  const thinking = (text) => `<span class="thinking"><span class="dots"><i></i><i></i><i></i></span>${esc(text)}</span>`;
  const note = (text, warn = false) => `<p class="answer-note${warn ? " is-warn" : ""}">${icon(warn ? "alert" : "info")}<span>${esc(text)}</span></p>`;

  async function stopAnswer() {
    if (!state.streaming || state.stopping) return;
    state.stopping = true;
    $("#stop").disabled = true;
    try {
      await api(`/api/courses/${state.askingCourse}/stop`, { method: "POST" });
    } catch (_) {
      // Serveur injoignable : on coupe la connexion, ce qui arrête aussi la réponse côté serveur.
      if (state.controller) state.controller.abort();
    }
  }

  async function ask(question) {
    const courseId = state.currentId;
    if (!question || state.streaming || !courseId) return;
    const suggestions = $("#thread .suggestions");
    if (suggestions) suggestions.remove();
    addUserMessage(question);
    const wrap = addBotMessage();
    const answerEl = wrap.querySelector(".answer");
    answerEl.innerHTML = thinking("Le tuteur cherche dans votre cours…");
    scrollToBottom(true);
    setStreaming(true);
    state.askingCourse = courseId;
    state.controller = new AbortController();

    let text = "";
    let frame = null;
    let notes = "";
    const paint = () => { frame = null; answerEl.innerHTML = renderMarkdown(text) + notes; scrollToBottom(); };

    try {
      const res = await fetch(`/api/courses/${courseId}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
        body: JSON.stringify({ question }),
        signal: state.controller.signal,
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `Erreur ${res.status}.`);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let cut;
        while ((cut = buffer.indexOf("\n\n")) >= 0) {
          const block = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          if (block.startsWith(":")) continue; // signal d'attente du serveur
          let event = "message", data = "";
          for (const line of block.split("\n")) {
            if (line.startsWith("event: ")) event = line.slice(7);
            else if (line.startsWith("data: ")) data += line.slice(6);
          }
          const payload = data ? JSON.parse(data) : null;
          if (event === "sources") {
            wrap._sources = payload || [];
            answerEl.innerHTML = thinking("Passages trouvés. Rédaction de la réponse…");
          } else if (event === "queue") {
            const n = payload.ahead;
            answerEl.innerHTML = thinking(n === 1
              ? "Passages trouvés. Une question d'un autre étudiant passe avant la vôtre…"
              : `Passages trouvés. ${n} questions passent avant la vôtre…`);
          } else if (event === "writing") {
            answerEl.innerHTML = thinking("Rédaction de la réponse…");
          } else if (event === "token") {
            text += payload;
            if (!frame) frame = requestAnimationFrame(paint);
          } else if (event === "replace") {
            text = payload.answer;
          } else if (event === "done") {
            if (payload.removed_citations) notes += note("Le tuteur avait cité des pages qu'il n'a pas consultées : ces renvois ont été retirés.");
            if (!payload.cited && !payload.refusal && text.trim()) notes += note("Cette réponse ne cite aucune page du cours : vérifiez-la avant de vous en servir.", true);
          } else if (event === "stopped") {
            text = text.trim() ? `${text}\n\n*Réponse arrêtée.*` : "*Réponse arrêtée avant la rédaction.*";
          } else if (event === "error") {
            throw new Error(payload && payload.detail ? payload.detail : "Erreur pendant la réponse.");
          }
        }
      }
      if (frame) cancelAnimationFrame(frame);
      paint();
      if (!text.trim()) answerEl.innerHTML = '<p class="muted">Le modèle n\'a renvoyé aucune réponse. Reformulez la question ou réessayez.</p>';
      renderSources(wrap);
    } catch (e) {
      if (frame) cancelAnimationFrame(frame);
      if (e.name === "AbortError") {
        answerEl.innerHTML = renderMarkdown(text.trim() ? `${text}\n\n*Réponse arrêtée.*` : "*Réponse arrêtée avant la rédaction.*");
      } else {
        answerEl.classList.add("is-error");
        answerEl.innerHTML = (text ? renderMarkdown(text) : "") + `<p>${icon("alert")} ${esc(e.message)}</p>`;
      }
      renderSources(wrap);
    } finally {
      state.controller = null;
      setStreaming(false);
      $("#question").focus();
      scrollToBottom();
    }
  }

  // ---------- événements -----------------------------------------------------
  function bind() {
    $("#tab-login").addEventListener("click", () => setMode("login"));
    $("#tab-register").addEventListener("click", () => setMode("register"));
    $("#login-form").addEventListener("submit", submitLogin);
    $("#logout").addEventListener("click", () => signOut(false));
    $(".brand").addEventListener("click", (e) => { e.preventDefault(); showHome(); });

    $("#upload-btn").addEventListener("click", () => $("#file-input").click());
    $("#dropzone").addEventListener("click", () => $("#file-input").click());
    $("#dropzone").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("#file-input").click(); } });
    $("#file-input").addEventListener("change", (e) => uploadFile(e.target.files[0]));

    const main = $("#main");
    let dragDepth = 0;
    main.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; main.classList.add("is-dragging"); });
    main.addEventListener("dragover", (e) => e.preventDefault());
    main.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) main.classList.remove("is-dragging"); });
    main.addEventListener("drop", (e) => {
      e.preventDefault(); dragDepth = 0; main.classList.remove("is-dragging");
      if (e.dataTransfer.files.length) uploadFile(e.dataTransfer.files[0]);
    });

    $("#course-list").addEventListener("click", (e) => {
      const item = e.target.closest(".course-item");
      if (item) selectCourse(item.dataset.id);
    });

    $("#delete-btn").addEventListener("click", askDelete);
    $("#dialog-cancel").addEventListener("click", closeDialog);
    $("#dialog-confirm").addEventListener("click", confirmDelete);
    $("#dialog-backdrop").addEventListener("click", (e) => { if (e.target.id === "dialog-backdrop") closeDialog(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#dialog-backdrop").hidden) closeDialog(); });

    const q = $("#question");
    const autosize = () => { q.style.height = "auto"; q.style.height = `${Math.min(q.scrollHeight, 200)}px`; };
    q.addEventListener("input", autosize);
    q.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); }
    });
    $("#stop").addEventListener("click", stopAnswer);
    $("#composer").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = q.value.trim();
      if (!text) return;
      q.value = ""; autosize();
      ask(text);
    });

    $("#thread").addEventListener("click", (e) => {
      const sug = e.target.closest(".suggestion");
      if (sug) return ask(sug.textContent);
      const wrap = e.target.closest(".msg-bot");
      if (!wrap) return;
      const chip = e.target.closest(".source-chip");
      if (chip) return toggleExcerpt(wrap, Number(chip.dataset.idx));
      const cite = e.target.closest(".cite");
      if (cite) {
        const idx = citeToIndex(wrap, cite.dataset.cite);
        if (idx >= 0) toggleExcerpt(wrap, idx);
        else toast("Cette page ne fait pas partie des passages transmis au tuteur.");
      }
    });
  }

  async function init() {
    bind();
    try {
      state.config = await fetch("/api/config").then((r) => r.json());
      $("#formats-hint").textContent = `PDF, PowerPoint, Word ou texte · ${state.config.max_upload_mb} Mo au maximum`;
      if (!state.config.allow_registration) $("#tab-register").hidden = true;
    } catch (_) { /* valeurs par défaut */ }
    if (state.token) {
      try {
        const me = await api("/api/me");
        state.username = me.username;
        return enterApp();
      } catch (_) { /* jeton périmé : retour à la connexion */ }
    }
    signOut(true);
  }

  init();
})();
