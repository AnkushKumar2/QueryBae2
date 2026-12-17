/* QueryBae frontend: three views (connect → index → work), no framework.
   All text from the server is inserted with textContent, never innerHTML. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const store = {
    get: () => { try { return sessionStorage.getItem("qb_sid"); } catch { return null; } },
    set: (v) => { try { v ? sessionStorage.setItem("qb_sid", v) : sessionStorage.removeItem("qb_sid"); } catch { /* storage blocked */ } },
  };
  const state = { sid: store.get(), poll: null, schema: [], busy: false, health: {} };

  /* ---------- tiny DOM helper ---------- */
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  async function api(path, opts = {}) {
    const headers = { "Content-Type": "application/json" };
    if (state.sid) headers["X-Session-Id"] = state.sid;
    let res;
    try {
      res = await fetch("/api" + path, { ...opts, headers });
    } catch {
      throw new Error("Can't reach the QueryBae server. Check your connection.");
    }
    let data = null;
    try { data = await res.json(); } catch { /* empty body */ }
    if (!res.ok) {
      const err = new Error((data && data.detail) || `Request failed (${res.status})`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function toast(msg) {
    const t = h("div", { class: "toast", role: "status" }, msg);
    document.body.append(t);
    setTimeout(() => t.remove(), 2200);
  }

  /* ---------- views ---------- */
  function show(name) {
    for (const v of ["connect", "index", "work"]) $("#view-" + v).hidden = v !== name;
    document.title = name === "work" ? "QueryBae · " + (state.dbName || "workspace") : "QueryBae";
  }

  /* ---------- connect ---------- */
  async function loadHealth() {
    try {
      state.health = await api("/health");
    } catch { return; }
    $("#demo-btn").hidden = !state.health.demo_available;
    if (!state.health.llm_configured) {
      const n = $("#health-note");
      n.hidden = false;
      n.textContent = "This server has no language model key (LLM_API_KEY), so questions won't work yet.";
    }
  }

  function setConnectError(msg) {
    const e = $("#connect-error");
    e.hidden = !msg;
    e.textContent = msg || "";
  }

  async function startSession(path, body) {
    setConnectError("");
    const btns = [$("#connect-btn"), $("#demo-btn")];
    btns.forEach((b) => (b.disabled = true));
    const label = $("#connect-btn").textContent;
    $("#connect-btn").textContent = "Connecting…";
    try {
      const out = await api(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
      state.sid = out.session_id;
      state.dbName = out.database;
      state.meta = out;
      store.set(state.sid);
      $("#connect-form").elements.password.value = "";
      beginIndexing();
    } catch (err) {
      setConnectError(err.message);
    } finally {
      btns.forEach((b) => (b.disabled = false));
      $("#connect-btn").textContent = label;
    }
  }

  $("#connect-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = ev.target.elements;
    if (!f.host.value.trim() || !f.database.value.trim() || !f.user.value.trim()) {
      setConnectError("Enter a host, database name and username.");
      return;
    }
    startSession("/connect", {
      host: f.host.value.trim(),
      port: Number(f.port.value) || 3306,
      database: f.database.value.trim(),
      user: f.user.value.trim(),
      password: f.password.value,
      ssl: f.ssl.checked,
      share_samples: f.share_samples.checked,
      notes: f.notes.value.trim(),
    });
  });
  $("#demo-btn").addEventListener("click", () => startSession("/connect/demo"));

  /* ---------- indexing ---------- */
  function beginIndexing() {
    show("index");
    $("#index-error").hidden = true;
    $("#index-title").textContent = "Learning your database";
    clearInterval(state.poll);
    tick();
    state.poll = setInterval(tick, 700);
  }

  function renderTiles(tables) {
    const ul = $("#index-tiles");
    const names = Object.keys(tables);
    if (ul.children.length !== names.length) {
      ul.replaceChildren(...names.map((n) => h("li", { class: "tile", "data-name": n }, h("span", {}, n), h("span", { class: "mark" }))));
    }
    for (const li of ul.children) {
      const s = tables[li.dataset.name] || "pending";
      li.className = "tile " + s;
      li.lastChild.textContent = s === "done" ? "indexed" : s === "basic" ? "names only" : s === "working" ? "reading…" : "";
    }
  }

  async function tick() {
    let st;
    try {
      st = await api("/status");
    } catch (err) {
      clearInterval(state.poll);
      if (err.status === 401) return expired();
      $("#index-error").hidden = false;
      $("#index-error").textContent = err.message;
      return;
    }
    $("#index-phase").textContent = st.phase;
    renderTiles(st.tables);
    const pct = st.total ? Math.round((st.done / st.total) * 100) : 0;
    const bar = $("#index-bar");
    bar.setAttribute("aria-valuenow", pct);
    bar.firstElementChild.style.width = (st.status === "done" ? 100 : pct) + "%";
    $("#index-count").textContent = st.total ? `${st.done} of ${st.total} tables` : "";

    if (st.status === "error") {
      clearInterval(state.poll);
      $("#index-title").textContent = "Couldn't index this database";
      $("#index-error").hidden = false;
      $("#index-error").textContent = st.error || "Something went wrong while indexing.";
    } else if (st.status === "done") {
      clearInterval(state.poll);
      state.schema = st.schema || [];
      state.suggestions = st.suggestions || [];
      state.dbName = st.database;
      const wait = st.reused || st.total > 12 ? 0 : 500;
      setTimeout(enterWorkspace, wait);
    }
  }

  function expired() {
    store.set(null);
    state.sid = null;
    show("connect");
    setConnectError("Your session expired. Connect again to continue.");
  }

  $("#index-cancel").addEventListener("click", disconnect);

  /* ---------- workspace ---------- */
  function enterWorkspace() {
    show("work");
    $("#db-chip").textContent = state.dbName + (state.meta && state.meta.host && state.meta.host !== "built-in" ? " @ " + state.meta.host : "");
    $("#table-count").textContent = state.schema.length;
    renderSidebar();
    renderSuggestions();
    $("#q").focus();
  }

  function renderSidebar() {
    const ul = $("#table-list");
    ul.replaceChildren(
      ...state.schema.map((t) => {
        const detail = h("div", { class: "table-detail", hidden: true },
          t.description ? h("p", {}, t.description) : null,
          h("ul", {}, t.columns.map((c) => h("li", {}, h("b", {}, c.name), " ", h("span", {}, c.type + (c.pk ? " · key" : ""))))),
        );
        const btn = h("button", { type: "button", "aria-expanded": "false",
          onclick: () => { detail.hidden = !detail.hidden; btn.setAttribute("aria-expanded", String(!detail.hidden)); } },
          h("span", {}, t.name), t.rows != null ? h("span", { class: "rows" }, compact(t.rows)) : null);
        return h("li", { class: "table-item", "data-name": t.name }, btn, detail);
      }),
    );
  }

  function markUsedTables(names) {
    document.querySelectorAll(".table-item").forEach((li) => li.classList.toggle("used", names.includes(li.dataset.name)));
  }

  function compact(n) {
    return n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : String(n);
  }

  function renderSuggestions() {
    const ul = $("#suggestions");
    ul.replaceChildren(...(state.suggestions || []).map((q) => h("li", {}, h("button", { class: "chip", type: "button", onclick: () => ask(q) }, q))));
  }

  /* ---------- asking ---------- */
  const composer = $("#composer");
  const qbox = $("#q");
  qbox.addEventListener("input", () => { qbox.style.height = "auto"; qbox.style.height = Math.min(qbox.scrollHeight, 160) + "px"; });
  qbox.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); composer.requestSubmit(); }
  });
  composer.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const q = qbox.value.trim();
    if (q) ask(q);
  });

  async function ask(question) {
    if (state.busy) return;
    state.busy = true;
    $("#send-btn").disabled = true;
    qbox.value = "";
    qbox.style.height = "auto";
    const empty = $("#empty");
    if (empty) empty.hidden = true;

    const thread = $("#thread");
    const card = h("div", { class: "answer" }, h("div", { class: "thinking" }, h("span", { class: "dots" }, h("i"), h("i"), h("i")), "Finding the right tables and writing SQL…"));
    const turn = h("section", { class: "turn" }, h("div", { class: "q" }, question), card);
    thread.append(turn);
    turn.scrollIntoView({ block: "start" });

    try {
      const res = await api("/query", { method: "POST", body: JSON.stringify({ question }) });
      card.replaceChildren(...renderAnswer(res));
      markUsedTables(res.tables_used || []);
    } catch (err) {
      if (err.status === 401) { expired(); return; }
      card.replaceChildren(h("div", { class: "err-card" }, h("p", {}, err.message)));
    } finally {
      state.busy = false;
      $("#send-btn").disabled = false;
      turn.scrollIntoView({ block: "start", behavior: "smooth" });
      qbox.focus();
    }
  }

  /* ---------- rendering an answer ---------- */
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const fmt = (v) => (isNum(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 4 }) : v);

  function renderAnswer(res) {
    const parts = [];
    if (res.error) {
      parts.push(h("div", { class: "err-card" },
        h("p", {}, res.error),
        res.sql ? h("pre", {}, res.sql) : null,
        h("div", { class: "tools" }, h("button", { class: "btn btn-small", type: "button", onclick: () => ask(res.question) }, "Try again")),
      ));
      return parts;
    }

    const body = h("div", { class: "answer-body" });
    if (res.summary) body.append(h("p", { class: "summary" }, res.summary));
    else if (!res.rows.length) body.append(h("p", { class: "summary" }, "The query ran but returned no rows."));
    if (res.assumption) body.append(h("p", { class: "assumption" }, h("b", {}, "Assumption: "), res.assumption));
    parts.push(body);

    const panels = {};
    const tabs = h("div", { class: "tabs", role: "tablist" });
    const wrap = h("div", { class: "panel" });
    const addTab = (id, label, panel) => {
      panels[id] = panel;
      panel.hidden = true;
      panel.setAttribute("role", "tabpanel");
      tabs.append(h("button", { class: "tab", role: "tab", type: "button", "aria-selected": "false", "data-id": id, onclick: () => select(id) }, label));
      wrap.append(panel);
    };

    if (res.rows.length) {
      addTab("table", `Rows (${res.rows.length}${res.truncated ? "+" : ""})`, tablePanel(res));
      const spec = chartSpec(res);
      if (spec) {
        let drawn = false;
        const p = h("div", { class: "panel-pad" }, h("div", { class: "chart-box" }, h("canvas", { role: "img", "aria-label": "Chart of the results" })));
        addTab("chart", "Chart", p);
        p._draw = () => { if (!drawn) { drawn = true; drawChart($("canvas", p), spec); } };
      }
    }
    addTab("sql", "SQL", sqlPanel(res.sql));

    const meta = [res.ms != null ? (res.ms / 1000).toFixed(1) + "s" : null, res.attempts > 1 ? res.attempts + " attempts" : null,
      (res.tables_used || []).length ? "used " + res.tables_used.join(", ") : null].filter(Boolean).join(" · ");
    tabs.append(h("span", { class: "meta", title: meta }, meta));

    function select(id) {
      for (const [k, p] of Object.entries(panels)) p.hidden = k !== id;
      tabs.querySelectorAll(".tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.id === id)));
      if (panels[id]._draw) panels[id]._draw();
    }
    parts.push(tabs, wrap);
    select(res.rows.length ? "table" : "sql");
    return parts;
  }

  function tablePanel(res) {
    const numeric = res.columns.map((_, i) => res.rows.every((r) => r[i] == null || isNum(r[i])) && res.rows.some((r) => isNum(r[i])));
    const thead = h("thead", {}, h("tr", {}, h("th", { class: "rn" }, ""), res.columns.map((c, i) => h("th", { class: numeric[i] ? "num" : "" }, c))));
    const tbody = h("tbody", {}, res.rows.map((r, n) =>
      h("tr", {}, h("td", { class: "rn" }, n + 1), r.map((v, i) => h("td", { class: (numeric[i] ? "num " : "") + (v == null ? "null" : "") }, v == null ? "null" : fmt(v))))));
    const box = h("div", {},
      h("div", { class: "grid-wrap" }, h("table", { class: "grid" }, thead, tbody)),
      res.truncated ? h("p", { class: "truncnote" }, "Showing the first " + res.rows.length + " rows. Add a filter or ask for a top N to see less.") : null,
      h("div", { class: "tools", style: "padding-top:12px" },
        h("button", { class: "btn btn-small", type: "button", onclick: () => downloadCsv(res) }, "Download CSV")),
    );
    return box;
  }

  function downloadCsv(res) {
    const esc = (v) => {
      let s = v == null ? "" : String(v);
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s; // neutralise spreadsheet formula injection
      return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    };
    const csv = [res.columns, ...res.rows].map((r) => r.map(esc).join(",")).join("\n");
    const a = h("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: "querybae-results.csv" });
    document.body.append(a); a.click(); a.remove();
  }

  /* SQL view with light, safe highlighting (tokens are built as DOM nodes). */
  const KW = /^(select|from|where|group|by|order|having|limit|offset|join|left|right|inner|outer|full|cross|on|as|and|or|not|in|is|null|like|between|case|when|then|else|end|distinct|union|all|with|asc|desc|count|sum|avg|min|max|over|partition|exists|interval)$/i;
  function highlight(sql) {
    const out = [];
    const re = /('(?:[^'\\]|\\.|'')*')|(--[^\n]*)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)|([\s\S])/g;
    let m;
    while ((m = re.exec(sql))) {
      if (m[1]) out.push(h("span", { class: "str" }, m[1]));
      else if (m[2]) out.push(h("span", { class: "cm" }, m[2]));
      else if (m[3]) out.push(h("span", { class: "num" }, m[3]));
      else if (m[4] && KW.test(m[4])) out.push(h("span", { class: "kw" }, m[4]));
      else out.push(m[0]);
    }
    return out;
  }
  function sqlPanel(sql) {
    return h("div", { class: "sqlbox" },
      h("div", { class: "tools" }, h("button", { class: "btn btn-small", type: "button",
        onclick: async () => { try { await navigator.clipboard.writeText(sql); toast("SQL copied"); } catch { toast("Couldn't copy. Select the text instead."); } } }, "Copy")),
      h("pre", {}, h("code", {}, highlight(sql || "-- no SQL was produced"))));
  }

  /* ---------- chart ---------- */
  function chartSpec(res) {
    const { columns, rows } = res;
    if (rows.length < 2 || rows.length > 60 || columns.length < 2) return null;
    const numCols = columns.map((_, i) => rows.every((r) => r[i] == null || isNum(r[i])) && rows.some((r) => isNum(r[i])));
    const labelIdx = numCols.findIndex((n) => !n);
    const valueIdx = numCols.findIndex((n, i) => n && i !== labelIdx);
    if (labelIdx === -1 || valueIdx === -1) return null;
    const labels = rows.map((r) => String(r[labelIdx]));
    const dateLike = labels.every((l) => /^\d{4}-\d{2}(-\d{2})?/.test(l));
    const values = numCols.map((n, i) => (n ? i : -1)).filter((i) => i !== -1 && i !== labelIdx).slice(0, 3);
    return { type: dateLike ? "line" : "bar", labels, series: values.map((i) => ({ name: columns[i], data: rows.map((r) => r[i]) })) };
  }
  function drawChart(canvas, spec) {
    if (!window.Chart) return;
    const css = getComputedStyle(document.documentElement);
    const palette = ["--cobalt", "--ok", "--bad"].map((v) => css.getPropertyValue(v).trim());
    const ink = css.getPropertyValue("--muted").trim(), line = css.getPropertyValue("--line").trim();
    new Chart(canvas, {
      type: spec.type,
      data: { labels: spec.labels, datasets: spec.series.map((s, i) => ({ label: s.name, data: s.data, backgroundColor: palette[i], borderColor: palette[i], borderWidth: 2, borderRadius: spec.type === "bar" ? 3 : 0, pointRadius: 2, tension: 0.25 })) },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: spec.series.length > 1, labels: { color: ink } } },
        scales: { x: { ticks: { color: ink, maxRotation: 60 }, grid: { display: false } }, y: { ticks: { color: ink }, grid: { color: line }, beginAtZero: true } },
      },
    });
  }

  /* ---------- actions ---------- */
  async function disconnect() {
    clearInterval(state.poll);
    try { await api("/session", { method: "DELETE" }); } catch { /* already gone */ }
    store.set(null);
    state.sid = null;
    $("#thread").querySelectorAll(".turn").forEach((n) => n.remove());
    $("#empty").hidden = false;
    show("connect");
  }
  $("#disconnect-btn").addEventListener("click", disconnect);

  $("#reindex-btn").addEventListener("click", async () => {
    if (!confirm("Re-index this database? This re-reads every table and may take a minute.")) return;
    try { await api("/reindex", { method: "POST" }); beginIndexing(); } catch (err) { toast(err.message); }
  });

  $("#menu-btn").addEventListener("click", () => {
    const sb = $("#sidebar");
    const open = sb.classList.toggle("open");
    $("#menu-btn").setAttribute("aria-expanded", String(open));
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") { $("#sidebar").classList.remove("open"); $("#menu-btn").setAttribute("aria-expanded", "false"); }
  });

  /* ---------- boot ---------- */
  (async function boot() {
    loadHealth();
    if (!state.sid) return show("connect");
    try {
      const st = await api("/status");
      state.dbName = st.database;
      if (st.status === "done") { state.schema = st.schema || []; state.suggestions = st.suggestions || []; enterWorkspace(); }
      else beginIndexing();
    } catch {
      store.set(null); state.sid = null; show("connect");
    }
  })();
})();
