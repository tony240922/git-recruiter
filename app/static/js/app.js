/* DevSource global helpers + Alpine stores (app, job, drawer). */
(function () {
  "use strict";

  const CSRF_HEADER = { "X-DevSource": "1" };

  const ds = {
    async api(url, opts = {}) {
      const o = Object.assign({}, opts);
      o.headers = Object.assign({ Accept: "application/json" }, CSRF_HEADER, opts.headers || {});
      if (o.json !== undefined) {
        o.body = JSON.stringify(o.json);
        o.headers["Content-Type"] = "application/json";
        delete o.json;
      }
      let resp;
      try {
        resp = await fetch(url, o);
      } catch (e) {
        throw new Error("DevSource server is not reachable. Is it running?");
      }
      const ct = resp.headers.get("content-type") || "";
      const data = ct.includes("json") ? await resp.json() : null;
      if (!resp.ok) {
        let msg = `Request failed (${resp.status})`;
        if (data && data.detail) msg = typeof data.detail === "string" ? data.detail : data.detail.map((d) => d.msg).join("; ");
        throw new Error(msg);
      }
      return data;
    },

    toast(message, kind = "secondary", { html = false, delay = 4000 } = {}) {
      const wrap = document.getElementById("toasts");
      if (!wrap || !window.bootstrap) return alert(message); // eslint-disable-line no-alert
      const el = document.createElement("div");
      el.className = `toast align-items-center text-bg-${kind} border-0`;
      el.setAttribute("role", "status");
      el.innerHTML = `<div class="d-flex"><div class="toast-body"></div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>`;
      const body = el.querySelector(".toast-body");
      if (html) body.innerHTML = message; else body.textContent = message;
      wrap.appendChild(el);
      const t = new bootstrap.Toast(el, { delay });
      el.addEventListener("hidden.bs.toast", () => el.remove());
      t.show();
    },

    async copy(text, label = "Value") {
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
      } catch (e) {
        const ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      ds.toast(`${label} copied`, "success", { delay: 1500 });
    },

    esc(s) {
      return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
    },

    safeUrl(u) {
      return /^https?:\/\//i.test(u || "") ? u : null;
    },

    debounce(fn, ms) {
      let t;
      return (...args) => {
        clearTimeout(t);
        t = setTimeout(() => fn(...args), ms);
      };
    },

    fmtAgo(iso) {
      if (!iso) return null;
      const days = Math.floor((Date.now() - new Date(iso + "Z").getTime()) / 86400000);
      if (days <= 0) return "today";
      if (days < 31) return `${days}d ago`;
      if (days < 365) return `${Math.floor(days / 30)}mo ago`;
      return `${Math.floor(days / 365)}y ago`;
    },

    fmtDuration(sec) {
      sec = Math.floor(sec || 0);
      const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
      return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
    },

    icons() {
      if (window.lucide) window.lucide.createIcons({ attrs: { "stroke-width": 1.75 } });
    },
  };
  window.ds = ds;

  window.dsDeleteCandidate = async function (id) {
    if (!confirm("Permanently delete this candidate, their contacts, notes and resume files?")) return; // eslint-disable-line no-alert
    try {
      await ds.api(`/api/candidates/${id}`, { method: "DELETE" });
      Alpine.store("drawer").close();
      window.dispatchEvent(new CustomEvent("candidate-changed", { detail: { id } }));
      ds.toast("Candidate deleted", "success");
    } catch (e) { ds.toast(e.message, "danger"); }
  };

  // Render Lucide icons for any <i data-lucide> added later (Tabulator cells, HTMX swaps, Alpine templates)
  const renderIcons = ds.debounce(ds.icons, 30);
  new MutationObserver((muts) => {
    for (const m of muts) {
      for (const n of m.addedNodes) {
        if (n.nodeType === 1 && ((n.tagName === "I" && n.dataset.lucide) || (n.querySelector && n.querySelector("i[data-lucide]")))) {
          renderIcons();
          return;
        }
      }
    }
  }).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener("DOMContentLoaded", () => {
    ds.icons();
    if (window.bootstrap) document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((el) => new bootstrap.Tooltip(el, { trigger: "hover" }));
  });

  // HTMX: send CSRF header, surface errors
  document.addEventListener("htmx:configRequest", (e) => { e.detail.headers["X-DevSource"] = "1"; });
  document.addEventListener("htmx:responseError", (e) => ds.toast(`Request failed (${e.detail.xhr.status})`, "danger"));
  document.addEventListener("htmx:sendError", () => ds.toast("DevSource server is not reachable", "danger"));

  // One-click copy anywhere: <button data-copy="value" data-copy-label="Email">
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (b) { e.preventDefault(); e.stopPropagation(); ds.copy(b.dataset.copy, b.dataset.copyLabel || "Value"); }
  });

  document.addEventListener("alpine:init", () => {
    const prefs = window.DS_PREFS || {};

    // ------------------------------------------------------------ app store
    let pending = {};
    const flush = ds.debounce(async () => {
      const body = pending;
      pending = {};
      try { await ds.api("/api/preferences", { method: "PUT", json: body }); } catch (e) { console.warn("prefs save failed", e); }
    }, 600);

    Alpine.store("app", {
      prefs,
      theme: document.documentElement.getAttribute("data-bs-theme") || prefs.theme || "light",
      sidebarCollapsed: !!prefs.sidebar_collapsed,
      savePrefs(patch) {
        for (const [k, v] of Object.entries(patch)) {
          pending[k] = v && typeof v === "object" && !Array.isArray(v) ? Object.assign({}, pending[k] || {}, v) : v;
          prefs[k] = v && typeof v === "object" && !Array.isArray(v) ? Object.assign({}, prefs[k] || {}, v) : v;
        }
        flush();
      },
      toggleTheme() {
        this.theme = this.theme === "dark" ? "light" : "dark";
        document.documentElement.setAttribute("data-bs-theme", this.theme);
        try { localStorage.setItem("ds-theme", this.theme); } catch (e) { /* ignore */ }
        this.savePrefs({ theme: this.theme });
      },
      toggleSidebar() {
        this.sidebarCollapsed = !this.sidebarCollapsed;
        this.savePrefs({ sidebar_collapsed: this.sidebarCollapsed });
        setTimeout(() => window.dispatchEvent(new Event("ds-layout")), 220);
      },
    });

    // ------------------------------------------------------------ job store (SSE)
    Alpine.store("job", {
      snap: { status: "idle", rate: {}, job_id: null, processed: 0, matched: 0, errors: 0, elapsed: 0 },
      connected: false,
      es: null,
      init() {
        this.connect();
        ds.api("/api/github/rate-limit").then((r) => { if (r && Object.keys(r).length && !this.snap.active) this.snap.rate = r; }).catch(() => {});
      },
      connect() {
        if (!window.EventSource) return;
        this.es = new EventSource("/api/search/events");
        this.es.onopen = () => { this.connected = true; };
        this.es.onerror = () => { this.connected = false; };
        this.es.onmessage = (ev) => {
          try {
            const s = JSON.parse(ev.data);
            if (!s.rate || !Object.keys(s.rate).length) s.rate = this.snap.rate;
            this.snap = s;
            window.dispatchEvent(new CustomEvent("ds-job", { detail: s }));
          } catch (e) { /* ignore malformed */ }
        };
      },
      statusLabel() {
        const s = this.snap.status;
        return { idle: "Idle", running: "Searching", paused: "Paused", completed: "Completed", cancelled: "Cancelled",
                 failed: "Failed", interrupted: "Interrupted", queued: "Starting" }[s] || s;
      },
      rateLabel() {
        // the bucket that limits profile fetching: GraphQL with a token, the public REST "core" bucket without
        const b = (this.snap.rate || {})[window.DS_HAS_TOKEN ? "graphql" : "core"];
        if (!b || b.remaining == null) return window.DS_HAS_TOKEN ? "GitHub" : "GitHub · no token";
        return `GitHub ${Number(b.remaining).toLocaleString()} / ${Number(b.limit || 0).toLocaleString()} left`;
      },
      rateTitle() {
        const r = this.snap.rate || {};
        const f = (b) => (b && b.remaining != null ? `${b.remaining}/${b.limit ?? "?"}` : "–");
        return `GitHub requests left - search ${f(r.search)} · GraphQL ${f(r.graphql)} · REST ${f(r.core)}` +
          (window.DS_HAS_TOKEN ? "" : " (no token: public limits)");
      },
      waitLabel() {
        const r = this.snap.rate || {};
        if (!r.waiting_until) return "";
        const secs = Math.max(0, Math.round(r.waiting_until - Date.now() / 1000));
        const time = secs >= 120 ? `${Math.round(secs / 60)} min` : `${secs}s`;
        return `Waiting ${time} for GitHub's ${r.waiting_reason || "rate limit"}`;
      },
    });

    // ------------------------------------------------------------ drawer store
    Alpine.store("drawer", {
      open: false,
      id: null,
      tab: "overview",
      source: null, // the workspace that opened the drawer (provides row ids + paging)
      review: false, // review queue: decide on each candidate with Q / X, skip with S
      busy: false,
      show(id, tab, source, add) {
        this.id = id;
        if (tab) this.tab = tab;
        if (source) this.source = source;
        this.open = true;
        this.load(add);
        setTimeout(() => window.dispatchEvent(new Event("ds-layout")), 230);
      },
      load(add) {
        if (!this.id || !window.htmx) return;
        const extra = add ? `&add=${encodeURIComponent(add)}` : ""; // e.g. add=phone: open the add form ready to type
        htmx.ajax("GET", `/partials/candidates/${this.id}/drawer?tab=${encodeURIComponent(this.tab)}${extra}`, { target: "#drawer-body", swap: "innerHTML" });
        if (this.source) this.source.highlight(this.id);
      },
      close() {
        this.open = false;
        this.review = false;
        if (this.source) this.source.highlight(null);
        setTimeout(() => window.dispatchEvent(new Event("ds-layout")), 230);
      },
      ids() { return this.source ? this.source.rowIds() : []; },
      positionLabel() {
        const ids = this.ids();
        const i = ids.indexOf(this.id);
        return i >= 0 ? `${i + 1} of ${ids.length} on this page` : "";
      },
      async step(dir) {
        const ids = this.ids();
        const i = ids.indexOf(this.id);
        if (i < 0) return;
        const j = i + dir;
        if (j >= 0 && j < ids.length) { this.id = ids[j]; this.load(); return; }
        if (this.source && (await this.source.pageStep(dir))) {
          const nids = this.ids();
          if (nids.length) { this.id = dir > 0 ? nids[0] : nids[nids.length - 1]; this.load(); }
        }
      },
      next() { this.step(1); },
      prev() { this.step(-1); },

      // ---------------- review queue
      reviewLeft() {
        const n = this.source && this.source.stats ? this.source.stats.review : null;
        return n == null ? "" : `${n} left to review`;
      },
      async decide(decision) {
        if (!this.id || this.busy) return;
        this.busy = true;
        const ids = this.ids();
        const i = ids.indexOf(this.id);
        const nextId = i >= 0 ? ids[i + 1] : undefined;
        try {
          await ds.api(`/api/candidates/${this.id}/review`, { method: "POST", json: { decision } });
          ds.toast(decision === "qualified" ? "Marked as qualified" : "Marked as not a match", "success", { delay: 1200 });
          await this.afterDecision(i, nextId);
        } catch (e) { ds.toast(e.message, "danger"); }
        this.busy = false;
      },
      async afterDecision(i, nextId) {
        const src = this.source;
        if (!src || !src.refreshRows) { this.load(); return; }
        await src.refreshRows();
        let ids = this.ids();
        if (nextId !== undefined && ids.includes(nextId)) { this.id = nextId; this.load(); return; }
        if (ids.includes(this.id)) { // the list is not filtered to "Needs review": the decided row stays, move past it
          const j = ids.indexOf(this.id) + 1;
          if (j < ids.length) { this.id = ids[j]; this.load(); return; }
          if (await src.pageStep(1)) { ids = this.ids(); if (ids.length) { this.id = ids[0]; this.load(); return; } }
          this.finishReview();
          return;
        }
        if (!ids.length && (await src.pageStep(-1))) ids = this.ids(); // it was the last row of the last page
        if (!ids.length) { this.finishReview(); return; }
        this.id = ids[Math.min(Math.max(i, 0), ids.length - 1)];
        this.load();
      },
      finishReview() {
        const left = this.source && this.source.stats ? this.source.stats.review : 0;
        ds.toast(left ? "End of the list" : "Review finished: nobody left to review", "success");
        this.close();
      },
      async refreshFromGitHub() {
        if (!this.id) return;
        ds.toast("Refreshing from GitHub...", "secondary", { delay: 1500 });
        try {
          await ds.api(`/api/candidates/${this.id}/refresh`, { method: "POST" });
          this.load();
          window.dispatchEvent(new CustomEvent("candidate-changed", { detail: { id: this.id } }));
          ds.toast("Profile refreshed", "success");
        } catch (e) { ds.toast(e.message, "danger"); }
      },
    });

    // remember the active drawer tab
    document.addEventListener("shown.bs.tab", (e) => {
      const t = e.target.getAttribute("data-tab");
      if (t) Alpine.store("drawer").tab = t;
    });

    document.addEventListener("keydown", (e) => {
      const d = Alpine.store("drawer");
      if (!d.open) return;
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
      if (e.key === "Escape" && !document.querySelector(".modal.show")) d.close();
      else if (!typing && e.altKey && e.key === "ArrowDown") { e.preventDefault(); d.next(); }
      else if (!typing && e.altKey && e.key === "ArrowUp") { e.preventDefault(); d.prev(); }
      else if (d.review && !typing && !e.altKey && !e.ctrlKey && !e.metaKey) {
        const k = e.key.toLowerCase();
        if (k === "q") { e.preventDefault(); d.decide("qualified"); }
        else if (k === "x") { e.preventDefault(); d.decide("rejected"); }
        else if (k === "s" || e.key === "ArrowRight") { e.preventDefault(); d.next(); }
        else if (e.key === "ArrowLeft") { e.preventDefault(); d.prev(); }
      }
    });
  });
})();
