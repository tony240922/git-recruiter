/* Candidate workspace: stats bar + toolbar + Tabulator table (server-side paging/sort/filter).
 * Used by Candidate Finder (scope "finder") and Saved Candidates (scope "saved"). */
(function () {
  "use strict";
  const esc = (s) => window.ds.esc(s);

  const NA = '<span class="na"><span class="avail-dot"></span>Not available</span>';

  function verifLabel(meta) {
    if (!meta) return "";
    const src = { github_profile: "GitHub profile", github_bio: "GitHub bio", github_social: "GitHub social",
      github_repo: "GitHub repository", github_readme: "GitHub profile README",
      candidate_provided: "Candidate-provided", manual: "Manual", provider: "Provider" }[meta.source] || meta.source;
    return `Source: ${src} · ${meta.verification}${meta.permission === "revoked" ? " · permission revoked" : ""}`;
  }

  function contactCell(kind, icon, label) {
    return (cell) => {
      const d = cell.getRow().getData();
      const v = cell.getValue();
      if (!v) return NA;
      const meta = d[kind + "_meta"];
      const blocked = d.do_not_contact;
      const verified = meta && meta.verification === "verified";
      return `<span class="avail ${blocked ? "blocked" : "ok"}" title="${esc(verifLabel(meta))}">
          <i data-lucide="${blocked ? "ban" : icon}"></i>${verified ? '<i data-lucide="badge-check" class="i-xs text-success"></i>' : ""}
        </span><span class="cell-val" title="${esc(v)}">${esc(v)}</span>
        ${blocked ? "" : `<button class="icon-btn" data-copy="${esc(v)}" data-copy-label="${label}" title="Copy ${label.toLowerCase()}"><i data-lucide="copy"></i></button>`}`;
    };
  }

  function statusBadge(cell) {
    const v = cell.getValue() || "New";
    const cls = v.toLowerCase().replace(/[^a-z]+/g, "-");
    return `<span class="status-badge st-${cls}">${esc(v)}</span>`;
  }

  const QUAL_LABELS = { qualified: "Qualified", review: "Needs review", rejected: "Not qualified" };
  function qualificationBadge(cell) {
    const d = cell.getRow().getData();
    const v = cell.getValue();
    if (!QUAL_LABELS[v]) return '<span class="na" title="Found before qualification checks existed">Not checked</span>';
    const tip = [];
    if (d.qualification_failed && d.qualification_failed.length) tip.push("Does not meet: " + d.qualification_failed.join(", "));
    if (d.qualification_unknown && d.qualification_unknown.length) tip.push("Unknown: " + d.qualification_unknown.join(", "));
    if (d.qualification_manual) tip.push("Your review decision");
    return `<span class="q-badge q-${v}" title="${esc(tip.join(" · ") || "All criteria met")}">${
      d.qualification_manual ? '<i data-lucide="user-check" class="i-xs"></i>' : ""}${QUAL_LABELS[v]}</span>`;
  }

  function actionsCell(cell) {
    const d = cell.getRow().getData();
    const btn = (act, icon, title, enabled = true) =>
      `<button class="icon-btn" data-act="${act}" title="${esc(title)}" ${enabled ? "" : "disabled"}><i data-lucide="${icon}"></i></button>`;
    return [
      btn("copy-email", "copy", d.primary_email ? "Copy email" : "Email not available", !!d.primary_email && !d.do_not_contact),
      btn("github", "github", "Open GitHub profile", !!d.html_url),
      btn("save", d.is_saved ? "bookmark-check" : "bookmark", d.is_saved ? "Saved - click to unsave" : "Save candidate"),
    ].join("");
  }

  const host = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch (e) { return url; } };

  function portfolioCell(cell) {
    const d = cell.getRow().getData();
    const projects = d.portfolio_projects
      ? `<button class="proj-count" data-act="portfolio" title="${d.portfolio_projects} ${d.portfolio_source === "pinned" ? "pinned" : "top"} project(s) - open details">${d.portfolio_projects}</button>` : "";
    if (ds.safeUrl(d.portfolio_url)) {
      return `<a class="pill-btn ok" href="${esc(d.portfolio_url)}" target="_blank" rel="noopener noreferrer" title="${esc(d.portfolio_url)}"><i data-lucide="globe"></i><span class="cell-val">${esc(host(d.portfolio_url))}</span></a>${projects}`;
    }
    return projects ? `<span class="na">No site</span>${projects}` : NA;
  }

  // Bump when the default columns change: older saved layouts are then ignored once.
  const LAYOUT_VERSION = 3;

  // 0-100 match score: a small bar + number (higher = stronger, more reachable profile)
  function scoreCell(cell) {
    const v = cell.getValue();
    if (v === null || v === undefined) return '<span class="na" title="Found before scores existed">–</span>';
    const tone = v >= 60 ? "hi" : v >= 35 ? "mid" : "lo";
    return `<span class="score score-${tone}" title="Match score ${v}/100: activity, relevant repos, stars, followers, contact options, open to work"><span class="score-bar"><span style="width:${Math.max(4, v)}%"></span></span>${v}</span>`;
  }
  window.dsScoreCell = scoreCell;

  // Phone numbers are never taken from GitHub: show the candidate-provided one, or a one-click "Add"
  function phoneCell(cell) {
    const d = cell.getRow().getData();
    if (cell.getValue()) return contactCell("phone", "phone", "Phone")(cell);
    return d.do_not_contact ? NA : '<button class="add-btn" data-act="add-phone" title="Add a phone number the candidate gave you"><i data-lucide="plus"></i>Add</button>';
  }

  function buildColumns(statuses) {
    const text = (c) => c.getValue() ? `<span class="cell-val" title="${esc(c.getValue())}">${esc(c.getValue())}</span>` : NA;
    return [
      { field: "_sel", title: "", formatter: "rowSelection", titleFormatter: "rowSelection", hozAlign: "center",
        headerHozAlign: "center", headerSort: false, width: 38, minWidth: 38, resizable: false, frozen: true, cssClass: "col-sel" },
      { field: "name", title: "Name", width: 210, frozen: true,
        formatter: (c) => {
          const d = c.getRow().getData();
          const avatar = d.avatar_url && /^https:\/\/avatars\.githubusercontent\.com\//.test(d.avatar_url)
            ? `<img class="avatar" src="${esc(d.avatar_url)}&s=48" alt="" loading="lazy">` : '<span class="avatar"></span>';
          return `${avatar}<span class="cell-val fw-medium" title="@${esc(d.login)}">${esc(d.name)}</span>${d.is_saved ? '<i data-lucide="bookmark-check" class="i-xs text-primary ms-1"></i>' : ""}`;
        } },
      { field: "score", title: "Score", width: 96, formatter: scoreCell, headerSortStartingDir: "desc" },
      { field: "qualification", title: "Qualification", width: 124, formatter: qualificationBadge },
      { field: "primary_email", title: "Email", width: 220, formatter: contactCell("email", "mail", "Email") },
      { field: "primary_phone", title: "Phone", width: 150, formatter: phoneCell },
      { field: "linkedin_url", title: "LinkedIn", width: 96,
        formatter: (c) => ds.safeUrl(c.getValue())
          ? `<a class="pill-btn ok" href="${esc(c.getValue())}" target="_blank" rel="noopener noreferrer" title="${esc(c.getValue())}"><i data-lucide="linkedin"></i>Profile</a>` : NA },
      { field: "portfolio_url", title: "Portfolio", width: 170, headerSort: false, formatter: portfolioCell },
      { field: "location", title: "Location", width: 150, formatter: text },
      { field: "skills", title: "Skills", width: 210, headerSort: false,
        formatter: (c) => {
          const v = c.getValue() || [];
          return v.length ? v.slice(0, 5).map((s) => `<span class="chip">${esc(s)}</span>`).join("") : NA;
        } },
      { field: "last_active_at", title: "Active", width: 92,
        formatter: (c) => {
          const d = c.getRow().getData();
          const ago = ds.fmtAgo(c.getValue());
          return ago ? `<span title="Last push ${ago}; ${d.recent_contributions} public contributions in the search window">${ago}</span>` : NA;
        } },
      { field: "status", title: "Status", width: 136, formatter: statusBadge,
        editor: "list", editorParams: { values: statuses } },
      { field: "_actions", title: "", width: 92, headerSort: false, formatter: actionsCell, cssClass: "col-actions" },
      // available from the column chooser
      { field: "has_resume", title: "Resume", width: 90, visible: false, hozAlign: "left",
        formatter: (c) => c.getValue()
          ? '<button class="pill-btn ok" data-act="resume" title="View resume"><i data-lucide="file-text"></i>View</button>' : NA },
      { field: "company", title: "Company", width: 140, visible: false, formatter: text },
      { field: "login", title: "GitHub", width: 130, visible: false,
        formatter: (c) => {
          const d = c.getRow().getData();
          return ds.safeUrl(d.html_url) ? `<a href="${esc(d.html_url)}" target="_blank" rel="noopener noreferrer" class="cell-link"><i data-lucide="github" class="i-sm"></i>${esc(d.login)}</a>` : esc(d.login);
        } },
    ];
  }

  window.candidateWorkspace = function (cfg) {
    const selected = new Set(); // ids selected across pages (kept outside Alpine for speed)
    let table = null;

    return {
      scope: cfg.scope,
      prefsKey: cfg.prefsKey,
      jobId: cfg.jobId || null,
      showAll: cfg.scope === "saved" ? true : !cfg.jobId,
      listId: null,
      tag: "",
      status: "",
      qualification: "",
      q: "",
      flags: { has_email: false, has_phone: false, has_resume: false, has_linkedin: false, has_portfolio: false },
      stats: { total: 0, email: 0, phone: 0, resume: 0, linkedin: 0, portfolio: 0, qualified: 0, review: 0, all: 0 },
      totalRows: 0,
      selectedCount: 0,
      allFiltered: false,
      density: "compact",
      loading: false,
      columnsMenu: [],
      lists: window.DS_LISTS || [],
      autoRefresh: true,

      init() {
        const prefs = Alpine.store("app").prefs;
        const tp = prefs[this.prefsKey] || {};
        this.density = tp.density || "compact";
        this.autoRefresh = prefs.auto_refresh !== false;
        const self = this;
        const initialSort = tp.sort && tp.sort.field ? [{ column: tp.sort.field, dir: tp.sort.dir }] : [];

        table = new Tabulator(this.$refs.table, {
          height: "100%",
          layout: "fitDataStretch",
          placeholder: '<div class="p-4 text-body-secondary">No candidates match. Start a search or change the filters.</div>',
          columns: buildColumns(window.DS_STATUSES || []),
          movableColumns: true,
          resizableColumnFit: false,
          selectableRows: "highlight",
          index: "id",
          pagination: true,
          paginationMode: "remote",
          sortMode: "remote",
          filterMode: "remote",
          paginationSize: tp.page_size || 50,
          paginationSizeSelector: [25, 50, 100, 200],
          paginationCounter: "rows",
          initialSort,
          ajaxURL: "/api/candidates",
          ajaxConfig: { method: "GET", headers: { Accept: "application/json" } },
          ajaxURLGenerator: (url, config, params) => {
            const p = new URLSearchParams(self.filterParams());
            p.set("page", params.page || 1);
            p.set("size", params.size || 50);
            const s = (params.sort || [])[0];
            if (s) { p.set("sort", s.field); p.set("dir", s.dir); }
            self.rememberSort(s);
            return `${url}?${p.toString()}`;
          },
          ajaxResponse: (url, params, resp) => { self.totalRows = resp.last_row || 0; return resp; },
          persistence: { columns: ["width", "visible"] },
          persistenceID: this.prefsKey,
          persistenceReaderFunc: (id, type) => {
            const tp = Alpine.store("app").prefs[self.prefsKey] || {};
            return type === "columns" && tp.layout === LAYOUT_VERSION ? tp.columns || false : false;
          },
          persistenceWriterFunc: (id, type, data) => {
            if (type === "columns") self.savePrefs({ columns: data, layout: LAYOUT_VERSION });
          },
        });

        table.on("dataProcessed", () => {
          // restore cross-page selection
          table.getRows().forEach((r) => { if (self.allFiltered || selected.has(r.getData().id)) r.select(); });
          self.highlight(Alpine.store("drawer").open ? Alpine.store("drawer").id : null);
        });
        table.on("rowSelected", (row) => { selected.add(row.getData().id); self.selectedCount = self.allFiltered ? self.totalRows : selected.size; });
        table.on("rowDeselected", (row) => {
          selected.delete(row.getData().id);
          if (self.allFiltered) { self.allFiltered = false; }
          self.selectedCount = selected.size;
        });
        table.on("rowClick", (e, row) => {
          if (e.target.closest("a,button,input,select,.col-sel,[tabulator-field='status'],.tabulator-editing")) return;
          Alpine.store("drawer").show(row.getData().id, null, self);
        });
        table.on("cellClick", (e, cell) => {
          const b = e.target.closest("[data-act]");
          if (b && !b.disabled) self.action(b.dataset.act, cell.getRow());
        });
        table.on("cellEdited", async (cell) => {
          if (cell.getField() !== "status") return;
          try {
            const row = await ds.api(`/api/candidates/${cell.getRow().getData().id}`, { method: "PATCH", json: { status: cell.getValue() } });
            cell.getRow().update(row);
            self.loadStats();
          } catch (err) { cell.restoreOldValue(); ds.toast(err.message, "danger"); }
        });
        table.on("pageSizeChanged", (size) => self.savePrefs({ page_size: size }));
        table.on("columnMoved", () => self.refreshColumnsMenu());
        table.on("tableBuilt", () => self.refreshColumnsMenu());

        window.addEventListener("ds-layout", () => table && table.redraw());
        window.addEventListener("candidate-changed", () => this.reload(false));
        window.addEventListener("ds-job-scope", (e) => { this.jobId = e.detail.jobId; this.showAll = false; this.clearSelection(); this.reload(true); });

        // background search: refresh results as matches arrive (results append in found order, so rows don't jump)
        let lastMatched = null;
        const throttled = ds.debounce(() => this.reload(false), 2500);
        window.addEventListener("ds-job", (e) => {
          const s = e.detail;
          if (this.scope !== "finder" || !s.job_id || s.job_id !== this.jobId) return;
          if (lastMatched !== null && s.matched !== lastMatched && this.autoRefresh) throttled();
          if (lastMatched !== null && s.status !== "running" && s.status !== "paused" && s.matched !== lastMatched) this.reload(false);
          lastMatched = s.matched;
        });

        this.$watch("q", ds.debounce(() => this.reload(true), 250));
        this.loadStats();
      },

      // ---------------------------------------------------------------- filters
      filterParams(includeFlags = true) {
        const p = {};
        if (this.q.trim()) p.q = this.q.trim();
        if (includeFlags) for (const [k, v] of Object.entries(this.flags)) if (v) p[k] = "1";
        if (this.scope === "finder" && this.jobId && !this.showAll) p.job_id = this.jobId;
        if (this.scope === "saved") {
          if (this.listId) p.list_id = this.listId; else p.saved_only = "1";
          if (this.tag.trim()) p.tag = this.tag.trim();
        }
        if (this.status) p.status = this.status;
        if (this.qualification) p.qualification = this.qualification;
        return p;
      },
      toggleFlag(key) {
        if (key === "total") Object.keys(this.flags).forEach((k) => (this.flags[k] = false));
        else this.flags[key] = !this.flags[key];
        this.reload(true);
      },
      setQualification(v) { this.qualification = v; this.clearSelection(); this.reload(true); },
      setList(id) { this.listId = id; this.clearSelection(); this.reload(true); },
      setShowAll(v) { this.showAll = v; this.clearSelection(); this.reload(true); },
      reload(resetPage) {
        if (!table) return;
        if (resetPage) table.setData(); else table.setPage(table.getPage() || 1); // re-request current page, keep position
        this.loadStats();
      },
      async loadStats() {
        try { this.stats = await ds.api("/api/candidates/stats?" + new URLSearchParams(this.filterParams(false))); } catch (e) { /* status bar shows connection */ }
      },

      // ---------------------------------------------------------------- selection
      clearSelection() { selected.clear(); this.allFiltered = false; this.selectedCount = 0; if (table) table.deselectRow(); },
      async selectAllFilteredRows() {
        const r = await ds.api("/api/candidates/ids?" + new URLSearchParams(this.filterParams()));
        r.ids.forEach((id) => selected.add(id));
        this.allFiltered = true;
        table.selectRow();
        this.selectedCount = selected.size;
      },
      selectionPayload() {
        return { ids: Array.from(selected) };
      },

      // ---------------------------------------------------------------- drawer integration
      rowIds() { return table ? table.getData().map((d) => d.id) : []; },
      highlight(id) {
        if (!table) return;
        table.getRows().forEach((r) => r.getElement().classList.toggle("row-active", r.getData().id === id));
      },
      async refreshRows() { // re-request the current page and wait for it (review queue)
        if (!table) return;
        try { await table.setPage(table.getPage() || 1); } catch (e) { /* page out of range: the caller steps back */ }
        await this.loadStats();
      },
      async startReview() {
        if (this.qualification !== "review") {
          this.qualification = "review";
          this.clearSelection();
          await table.setData();
          await this.loadStats();
        }
        const ids = this.rowIds();
        if (!ids.length) { ds.toast("Nobody here needs review", "secondary"); return; }
        const d = Alpine.store("drawer");
        d.review = true;
        d.show(ids[0], "overview", this);
      },
      async pageStep(dir) {
        const page = table.getPage(), max = table.getPageMax();
        const target = page + dir;
        if (target < 1 || target > max) return false;
        await table.setPage(target);
        return true;
      },

      // ---------------------------------------------------------------- row actions
      async action(act, row) {
        const d = row.getData();
        const open = (u) => { if (ds.safeUrl(u)) window.open(u, "_blank", "noopener,noreferrer"); };
        switch (act) {
          case "github": return open(d.html_url);
          case "linkedin": return open(d.linkedin_url);
          case "website": return open(d.website_url);
          case "portfolio": return Alpine.store("drawer").show(d.id, "overview", this);
          case "add-phone": return Alpine.store("drawer").show(d.id, "contact", this, "phone");
          case "copy-email": return ds.copy(d.primary_email, "Email");
          case "copy-phone": return ds.copy(d.primary_phone, "Phone");
          case "resume": return window.open(`/api/candidates/${d.id}/resume`, "_blank", "noopener");
          case "notes": return Alpine.store("drawer").show(d.id, "recruitment", this);
          case "save":
            try {
              const r = await ds.api(`/api/candidates/${d.id}`, { method: "PATCH", json: { is_saved: !d.is_saved } });
              row.update(r);
              row.reformat();
              ds.toast(r.is_saved ? "Saved" : "Removed from saved", "success", { delay: 1200 });
            } catch (e) { ds.toast(e.message, "danger"); }
            return;
        }
      },

      // ---------------------------------------------------------------- bulk
      async bulk(action, extra = {}) {
        if (!this.selectedCount) return;
        if (action === "delete" && !confirm(`Permanently delete ${this.selectedCount} candidate(s) and their resumes?`)) return; // eslint-disable-line no-alert
        const body = Object.assign({ action }, extra, this.allFiltered ? { filter: this.filterParams(), ids: [] } : this.selectionPayload());
        try {
          const r = await ds.api("/api/candidates/bulk", { method: "POST", json: body });
          ds.toast(`Updated ${r.count} candidate(s)`, "success");
          if (action === "delete" || action === "remove_from_list") this.clearSelection();
          if (action === "add_to_list") this.lists = await ds.api("/api/lists");
          this.reload(false);
        } catch (e) { ds.toast(e.message, "danger"); }
      },
      async addToNewList() {
        const name = (this.$refs.newList && this.$refs.newList.value || "").trim();
        if (!name) return;
        await this.bulk("add_to_list", { list_name: name });
        this.$refs.newList.value = "";
      },
      openExport() {
        window.dispatchEvent(new CustomEvent("open-export", {
          detail: {
            ids: Array.from(selected), selectedCount: this.selectedCount, filter: this.filterParams(),
            totalFiltered: this.totalRows, listId: this.scope === "saved" ? this.listId : null,
          },
        }));
      },

      // ---------------------------------------------------------------- view prefs
      savePrefs(patch) { Alpine.store("app").savePrefs({ [this.prefsKey]: patch }); },
      rememberSort(s) {
        const cur = (Alpine.store("app").prefs[this.prefsKey] || {}).sort || null;
        const next = s ? { field: s.field, dir: s.dir } : null;
        if (JSON.stringify(cur) !== JSON.stringify(next)) this.savePrefs({ sort: next });
      },
      setDensity(d) { this.density = d; this.savePrefs({ density: d }); this.$nextTick(() => table.redraw(true)); },
      refreshColumnsMenu() {
        if (!table) return;
        this.columnsMenu = table.getColumns().filter((c) => c.getField() && c.getField() !== "_sel" && c.getField() !== "name")
          .map((c) => ({ field: c.getField(), title: c.getDefinition().title, visible: c.isVisible() }));
      },
      toggleColumn(field) {
        const col = table.getColumn(field);
        if (col) { col.toggle(); this.refreshColumnsMenu(); }
      },
      resetColumns() {
        this.savePrefs({ columns: null });
        setTimeout(() => location.reload(), 700);
      },
      toggleAutoRefresh() { this.autoRefresh = !this.autoRefresh; Alpine.store("app").savePrefs({ auto_refresh: this.autoRefresh }); },
    };
  };
})();
