/* Export dialog (Bootstrap modal + Alpine). Opened by "open-export" events from any workspace. */
(function () {
  "use strict";
  window.exportDialog = function () {
    return {
      modal: null,
      ctx: { ids: [], selectedCount: 0, filter: {}, totalFiltered: 0, listId: null },
      scope: "filtered",
      listId: "",
      format: "xlsx",
      columns: [],
      allColumns: window.DS_EXPORT_COLUMNS || {},
      onlyAuthorized: false,
      onlyResume: false,
      busy: false,
      result: null,
      lists: window.DS_LISTS || [],

      init() {
        this.modal = new bootstrap.Modal(this.$refs.modal);
        const ep = Alpine.store("app").prefs.export || {};
        this.format = ep.format || "xlsx";
        this.columns = (ep.columns && ep.columns.length ? ep.columns : window.DS_DEFAULT_EXPORT_COLUMNS).slice();
        this.onlyAuthorized = !!ep.only_authorized_contacts;
        this.onlyResume = !!ep.only_with_resume;
        window.addEventListener("open-export", (e) => this.open(e.detail || {}));
      },
      async open(ctx) {
        this.ctx = Object.assign({ ids: [], selectedCount: 0, filter: {}, totalFiltered: 0, listId: null }, ctx);
        this.scope = this.ctx.selectedCount ? "selected" : this.ctx.listId ? "list" : "filtered";
        this.listId = this.ctx.listId || "";
        this.result = null;
        try { this.lists = await ds.api("/api/lists"); } catch (e) { /* keep cached */ }
        this.modal.show();
      },
      toggleCol(key) {
        const i = this.columns.indexOf(key);
        if (i >= 0) this.columns.splice(i, 1); else this.columns.push(key);
      },
      setCols(which) {
        this.columns = which === "all" ? Object.keys(this.allColumns) : window.DS_DEFAULT_EXPORT_COLUMNS.slice();
      },
      async submit() {
        if (!this.columns.length) return ds.toast("Choose at least one column", "warning");
        this.busy = true;
        const ordered = Object.keys(this.allColumns).filter((k) => this.columns.includes(k));
        const body = {
          format: this.format, scope: this.scope, columns: ordered,
          only_authorized_contacts: this.onlyAuthorized, only_with_resume: this.onlyResume,
          ids: this.scope === "selected" ? this.ctx.ids : [],
          filter: this.scope === "filtered" ? this.ctx.filter : {},
          list_id: this.scope === "list" ? Number(this.listId) || null : null,
        };
        try {
          this.result = await ds.api("/api/exports", { method: "POST", json: body });
          Alpine.store("app").prefs.export = Object.assign({}, Alpine.store("app").prefs.export, {
            format: this.format, columns: ordered, only_authorized_contacts: this.onlyAuthorized, only_with_resume: this.onlyResume });
        } catch (e) { ds.toast(e.message, "danger"); } finally { this.busy = false; }
      },
      async openFolder() {
        try { await ds.api("/api/exports/open-folder", { method: "POST" }); } catch (e) { ds.toast(e.message, "danger"); }
      },
    };
  };
})();
