/* DevSource database site: search and browse every fetched profile (read-only). */
(function () {
  "use strict";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safe = (u) => typeof u === "string" && /^https?:\/\//i.test(u);
  const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return u; } };
  const fmt = (n) => Number(n || 0).toLocaleString();
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  const ago = (iso) => {
    if (!iso) return "";
    const d = Math.floor((Date.now() - new Date(iso + (iso.endsWith("Z") ? "" : "Z")).getTime()) / 86400000);
    return d <= 0 ? "today" : d < 31 ? `${d}d ago` : d < 365 ? `${Math.floor(d / 30)}mo ago` : `${Math.floor(d / 365)}y ago`;
  };
  const NA = '<span class="na"><span class="avail-dot"></span>Not available</span>';
  const LABELS = { qualified: "Qualified", review: "Needs review", rejected: "Rejected" };

  // Lucide icons, including ones added later by Alpine / Tabulator
  const icons = debounce(() => window.lucide && window.lucide.createIcons(), 30);
  new MutationObserver(icons).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener("DOMContentLoaded", icons);

  function toast(msg) {
    const box = document.getElementById("toasts");
    const el = document.createElement("div");
    el.className = "toast align-items-center text-bg-dark border-0 show";
    el.innerHTML = `<div class="toast-body">${esc(msg)}</div>`;
    box.appendChild(el);
    setTimeout(() => el.remove(), 1800);
  }

  function columns() {
    const text = (c) => c.getValue() ? `<span class="cell-val" title="${esc(c.getValue())}">${esc(c.getValue())}</span>` : NA;
    return [
      { field: "name", title: "Name", width: 220, frozen: true, formatter: (c) => {
          const d = c.getRow().getData();
          const img = safe(d.avatar_url) && d.avatar_url.startsWith("https://avatars.githubusercontent.com/")
            ? `<img class="avatar" src="${esc(d.avatar_url)}&s=48" alt="" loading="lazy">` : '<span class="avatar"></span>';
          return `${img}<span class="cell-val fw-medium" title="@${esc(d.login)}">${esc(d.name)}</span>`;
        } },
      { field: "outcome", title: "Qualification", width: 124, formatter: (c) => {
          const d = c.getRow().getData();
          const v = c.getValue();
          if (!LABELS[v]) return '<span class="na" title="Saved before qualification was recorded">Not checked</span>';
          const tip = [d.failed.length ? "Does not meet: " + d.failed.join(", ") : "", d.unknown.length ? "Unknown: " + d.unknown.join(", ") : ""].filter(Boolean).join(" · ");
          return `<span class="q-badge q-${v}" title="${esc(tip || "All criteria met")}">${LABELS[v]}</span>`;
        } },
      { field: "score", title: "Score", width: 70, hozAlign: "right", headerSortStartingDir: "desc",
        formatter: (c) => c.getValue() === null || c.getValue() === undefined ? '<span class="na">–</span>'
          : `<b title="Match score ${c.getValue()}/100">${c.getValue()}</b>` },
      { field: "email", title: "Email", width: 210, headerSort: false, formatter: text },
      { field: "phone", title: "Phone", width: 140, headerSort: false, formatter: (c) => c.getValue()
          ? `<span class="cell-val" title="Recorded by you (candidate-provided or authorized source)">${esc(c.getValue())}</span>` : NA },
      { field: "linkedin_url", title: "LinkedIn", width: 92, headerSort: false, formatter: (c) => safe(c.getValue())
          ? `<a class="pill-btn ok" href="${esc(c.getValue())}" target="_blank" rel="noopener noreferrer"><i data-lucide="linkedin"></i>Profile</a>` : NA },
      { field: "portfolio_url", title: "Portfolio", width: 160, headerSort: false, formatter: (c) => safe(c.getValue())
          ? `<a class="pill-btn ok" href="${esc(c.getValue())}" target="_blank" rel="noopener noreferrer" title="${esc(c.getValue())}"><i data-lucide="globe"></i><span class="cell-val">${esc(host(c.getValue()))}</span></a>` : NA },
      { field: "location", title: "Location", width: 160, formatter: text },
      { field: "company", title: "Company", width: 140, formatter: text },
      { field: "languages", title: "Languages", width: 170, headerSort: false, formatter: (c) => (c.getValue() || []).length
          ? c.getValue().map((l) => `<span class="chip">${esc(l)}</span>`).join("") : NA },
      { field: "followers", title: "Followers", width: 96, hozAlign: "right" },
      { field: "last_active_at", title: "Active", width: 92, formatter: (c) => ago(c.getValue()) || NA },
      { field: "last_seen_at", title: "Fetched", width: 92, formatter: (c) => ago(c.getValue()) },
    ];
  }

  window.dbViewer = function (init) {
    let table = null;
    return {
      limit: init.limit,
      q: "", outcome: "", country: "", language: "", has_email: false, has_linkedin: false, has_portfolio: false,
      stats: { total: 0, qualified: 0, review: 0, rejected: 0, email: 0, linkedin: 0, portfolio: 0 },
      rows: 0,
      detail: null,
      fmt, safe, host,
      label: (v) => LABELS[v] || "Not checked",

      init() {
        const self = this;
        table = new Tabulator(this.$refs.table, {
          height: "100%",
          layout: "fitDataStretch",
          placeholder: '<div class="p-4 text-body-secondary">No profiles match. Run a search in DevSource to fill the database.</div>',
          columns: columns(),
          index: "id",
          pagination: true,
          paginationMode: "remote",
          sortMode: "remote",
          paginationSize: 50,
          paginationSizeSelector: [25, 50, 100, 200],
          paginationCounter: "rows",
          ajaxURL: "/api/profiles",
          ajaxURLGenerator: (url, config, params) => {
            const p = new URLSearchParams(self.query());
            p.set("page", params.page || 1);
            p.set("size", params.size || 50);
            const s = (params.sort || [])[0];
            if (s) { p.set("sort", s.field); p.set("dir", s.dir); }
            return `${url}?${p}`;
          },
          ajaxResponse: (url, params, resp) => { self.rows = resp.last_row || 0; return resp; },
        });
        table.on("rowClick", (e, row) => { if (!e.target.closest("a,button")) self.open(row.getData().id); });
        const later = debounce(() => this.reload(), 250);
        this.$watch("q", later);
        this.$watch("language", later);
        this.loadStats();
        setInterval(() => this.loadStats(), 15000); // searches keep adding profiles
      },
      query() {
        const p = {};
        if (this.q.trim()) p.q = this.q.trim();
        for (const k of ["outcome", "country"]) if (this[k]) p[k] = this[k];
        if (this.language.trim()) p.language = this.language.trim();
        for (const k of ["has_email", "has_linkedin", "has_portfolio"]) if (this[k]) p[k] = "1";
        return new URLSearchParams(p).toString();
      },
      set(key, value) { this[key] = value; this.reload(); },
      toggle(key) { this[key] = !this[key]; this.reload(); },
      reload() { if (table) table.setData(); },
      async loadStats() {
        try { this.stats = await (await fetch("/api/stats")).json(); } catch (e) { /* server stopped */ }
      },
      async open(id) {
        try {
          const r = await fetch(`/api/profiles/${id}`);
          if (!r.ok) throw new Error((await r.json()).detail);
          this.detail = await r.json();
        } catch (e) { toast(e.message || "Could not load the profile"); }
      },
      copy(value) { navigator.clipboard.writeText(value).then(() => toast("Copied")); },
    };
  };
})();
