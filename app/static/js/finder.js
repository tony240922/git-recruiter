/* Candidate Finder: search form (Broad / Deep), job controls, live progress. */
(function () {
  "use strict";
  // What the form lets you change (remembered between visits)
  const DEFAULTS = {
    mode: "direct", country: "US", region: "", language: "Python", role: "All", activity_days: 90, keywords: "",
    company: "", max_results: 200, min_followers: 0, min_repos: 0, request_budget: 1000,
    hireable_only: false, require_email: false, new_only: false, seeds: "", name: "",
  };
  // Fixed settings sent with every search (not in the form); Deep = "hybrid" in the engine
  const FIXED = {
    max_depth: 2, neighbors_limit: 50, auto_seeds: 5, min_account_years: 0,
    require_any_contact: false, review_unknown: true, ignore_cache: false,
  };
  const MODE_HELP = {
    direct: "Broad: searches GitHub by location and language.",
    hybrid: "Deep: a broad search, then the followers and following of the best matches and your seeds (2 levels).",
  };
  const FRESH_JOB = { processed: 0, matched: 0, review: 0, rejected: 0, duplicates: 0, known: 0, discovered: 0, errors: 0,
    cache_hits: 0, api_requests: 0, elapsed: 0, message: "", last_error: null, phase: null, seeds: 0, frontier: 0, depth: 0 };

  const formParams = (saved) => {
    const p = {};
    for (const k of Object.keys(DEFAULTS)) p[k] = saved[k] !== undefined ? saved[k] : DEFAULTS[k];
    if (p.mode !== "hybrid") p.mode = "direct"; // Broad or Deep only
    if (Array.isArray(p.seeds)) p.seeds = p.seeds.join(", "); // stored as a list by the server
    return p;
  };

  window.finder = function (init) {
    return {
      p: formParams(Object.assign({}, DEFAULTS, init.last || {}, init.initial || {})),
      advanced: !!init.advanced,
      details: false,
      hasToken: !!init.has_token,
      job: Object.assign({ job_id: null, status: "idle", max_results: 0, request_budget: 0 }, FRESH_JOB,
        init.job ? Object.assign({}, init.job, { job_id: init.job.id }) : {}),

      modeHelp() { return MODE_HELP[this.p.mode] || ""; },
      statusText() {
        return { idle: "Idle", running: "Searching", paused: "Paused", completed: "Completed", cancelled: "Stopped",
                 failed: "Failed", interrupted: "Interrupted", queued: "Starting" }[this.job.status] || this.job.status;
      },

      init() {
        // remember the form as you type (debounced) so it survives restarts even without starting a search
        this.$watch("p", ds.debounce(() => Alpine.store("app").savePrefs({ last_search: Object.assign({}, this.p) }), 800), { deep: true });
        window.addEventListener("ds-job", (e) => {
          const s = e.detail;
          if (!s.job_id) return;
          if (s.job_id === this.job.job_id || s.active) {
            const switched = s.job_id !== this.job.job_id;
            this.job = Object.assign({}, this.job, s);
            if (switched) window.dispatchEvent(new CustomEvent("ds-job-scope", { detail: { jobId: s.job_id } }));
          }
        });
        if (init.initial) ds.toast("Loaded filters from a previous search. Press Search to run it again.", "info");
      },

      isActive() { return ["running", "paused", "queued"].includes(this.job.status); },
      canResume() { return ["paused", "interrupted", "failed"].includes(this.job.status) && this.job.job_id; },

      async start() {
        try {
          // seeds only apply to Deep search
          const body = Object.assign({}, this.p, FIXED, this.p.mode === "hybrid" ? {} : { seeds: "" });
          const r = await ds.api("/api/search/start", { method: "POST", json: body });
          this.job = Object.assign({}, this.job, FRESH_JOB, { job_id: r.job_id, status: "running", message: "Starting search",
            max_results: this.p.max_results, request_budget: this.p.request_budget, mode: this.p.mode });
          window.dispatchEvent(new CustomEvent("ds-job-scope", { detail: { jobId: r.job_id } }));
          history.replaceState(null, "", `/?job=${r.job_id}`);
        } catch (e) { ds.toast(e.message, "danger", { delay: 7000 }); }
      },
      async control(action) {
        if (!this.job.job_id) return;
        if (action === "cancel" && !confirm("Stop this search? Results found so far are kept.")) return; // eslint-disable-line no-alert
        try {
          await ds.api(`/api/search/${this.job.job_id}/${action}`, { method: "POST" });
          if (action === "cancel" && !Alpine.store("job").snap.active) this.job.status = "cancelled";
        } catch (e) { ds.toast(e.message, "danger"); }
      },

      toggleAdvanced() { this.advanced = !this.advanced; Alpine.store("app").savePrefs({ advanced_open: this.advanced }); },
      resetDefaults() { this.p = Object.assign({}, DEFAULTS); },
    };
  };
})();
