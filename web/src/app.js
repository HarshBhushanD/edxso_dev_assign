(() => {
  "use strict";

  // Replaced during build with "" (relative same-origin /api/...) by default.
  const API_BASE = "__API_BASE_URL__";
  let currentUser = null;
  let pollHandle = null;

  const el = (id) => document.getElementById(id);

  function newIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return `req-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }

  async function apiFetch(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    const res = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
      credentials: "same-origin",
    });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!res.ok) {
      const err = new Error(data.detail || `HTTP ${res.status}`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function showAlert(node, msg, kind = "ok") {
    node.textContent = msg;
    node.className = `alert alert-${kind === "error" ? "error" : "ok"}`;
    node.classList.remove("hidden");
  }

  function escapeText(value) {
    return value == null ? "" : String(value);
  }

  async function loadPresets() {
    try {
      const data = await apiFetch("/api/presets", { method: "GET" });
      const select = el("presetSelect");
      select.innerHTML = "";
      for (const p of data.presets || []) {
        const opt = document.createElement("option");
        opt.value = p.key;
        opt.textContent = `${p.label} (${p.cost_credits} credits)`;
        if (p.key === "standard") opt.selected = true;
        select.appendChild(opt);
      }
    } catch {
      // Presets load failure will surface on Generate attempt.
    }
  }

  function renderJobs(jobs) {
    const body = el("jobsTableBody");
    body.innerHTML = "";
    if (!jobs || jobs.length === 0) {
      body.innerHTML = '<tr><td colspan="6" class="muted">No jobs yet.</td></tr>';
      return;
    }
    for (const j of jobs) {
      const tr = document.createElement("tr");

      const tdId = document.createElement("td");
      const code = document.createElement("code");
      code.textContent = escapeText(j.job_id);
      tdId.appendChild(code);

      const tdPreset = document.createElement("td");
      tdPreset.textContent = escapeText(j.style_preset);

      const tdCost = document.createElement("td");
      tdCost.textContent = escapeText(j.cost_credits);

      const tdStatus = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = `badge badge-${escapeText(j.status)}`;
      badge.textContent = escapeText(j.status);
      tdStatus.appendChild(badge);

      const tdAttempts = document.createElement("td");
      tdAttempts.textContent = escapeText(j.attempts);

      const tdResult = document.createElement("td");
      if (j.result_url) {
        const a = document.createElement("a");
        a.href = `${API_BASE}${j.result_url}`;
        a.textContent = "Download";
        tdResult.appendChild(a);
      } else {
        tdResult.textContent = j.error_message ? escapeText(j.error_message) : "—";
        tdResult.className = "muted";
      }

      tr.append(tdId, tdPreset, tdCost, tdStatus, tdAttempts, tdResult);
      body.appendChild(tr);
    }
  }

  function renderLedger(entries) {
    const body = el("ledgerTableBody");
    body.innerHTML = "";
    if (!entries || entries.length === 0) {
      body.innerHTML = '<tr><td colspan="6" class="muted">No entries yet.</td></tr>';
      return;
    }
    for (const e of entries) {
      const tr = document.createElement("tr");
      const fields = [
        e.created_at ? new Date(e.created_at).toLocaleString() : "",
        e.entry_type,
        e.job_id ? e.job_id.slice(0, 8) : "—",
        e.balance_delta,
        e.reserved_delta,
        e.note,
      ];
      for (const f of fields) {
        const td = document.createElement("td");
        td.textContent = escapeText(f);
        tr.appendChild(td);
      }
      body.appendChild(tr);
    }
  }

  async function refreshDashboard() {
    if (!currentUser) return;
    try {
      const [bal, jobs, ledger] = await Promise.all([
        apiFetch("/api/credits/balance", { method: "GET" }),
        apiFetch("/api/jobs", { method: "GET" }),
        apiFetch("/api/credits/ledger", { method: "GET" }),
      ]);
      el("creditsBalance").textContent = String(bal.credits_balance);
      el("creditsReserved").textContent = String(bal.credits_reserved);
      renderJobs(jobs.jobs);
      renderLedger(ledger.entries);

      if (currentUser.role === "admin") {
        const overview = await apiFetch("/api/admin/overview", { method: "GET" });
        el("adminCard").classList.remove("hidden");
        el("adminSummary").textContent =
          `Users: ${overview.users} | Total Available Credits: ${overview.total_credits_balance} | ` +
          `Total Reserved: ${overview.total_credits_reserved} | Jobs: ${JSON.stringify(overview.jobs_by_status)}`;
      } else {
        el("adminCard").classList.add("hidden");
      }
    } catch (err) {
      if (err.status === 401) {
        showLoginView();
      }
    }
  }

  function showAppView(user) {
    currentUser = user;
    el("loginView").classList.add("hidden");
    el("appView").classList.remove("hidden");
    el("userBar").classList.remove("hidden");
    el("userEmail").textContent = user.email;
    el("userRoleBadge").textContent = user.role;
    loadPresets();
    refreshDashboard();
    if (pollHandle) clearInterval(pollHandle);
    pollHandle = setInterval(refreshDashboard, 5000);
  }

  function showLoginView() {
    currentUser = null;
    if (pollHandle) {
      clearInterval(pollHandle);
      pollHandle = null;
    }
    el("appView").classList.add("hidden");
    el("userBar").classList.add("hidden");
    el("loginView").classList.remove("hidden");
  }

  el("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    el("loginError").classList.add("hidden");
    try {
      const data = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: el("emailInput").value.trim(),
          password: el("passwordInput").value,
        }),
      });
      showAppView(data.user);
    } catch (err) {
      showAlert(el("loginError"), err.message || "Login failed", "error");
    }
  });

  el("logoutBtn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } finally {
      showLoginView();
    }
  });

  el("refreshBtn").addEventListener("click", refreshDashboard);

  el("generateForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusBox = el("generateStatus");
    const prompt = el("promptInput").value.trim();
    const stylePreset = el("presetSelect").value || "standard";
    const idemKey = el("idempotencyInput").value.trim() || newIdempotencyKey();

    try {
      const data = await apiFetch("/api/generate", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: JSON.stringify({ prompt, style_preset: stylePreset }),
      });
      showAlert(
        statusBox,
        `Job ${data.job_id} (${data.status})${data.idempotent_replay ? " [idempotent replay]" : ""}`,
        "ok"
      );
      el("idempotencyInput").value = "";
      await refreshDashboard();
    } catch (err) {
      showAlert(statusBox, `Generate failed: ${err.message}`, "error");
    }
  });

  // Restore session if HttpOnly cookie is present
  apiFetch("/api/auth/me", { method: "GET" })
    .then((user) => showAppView(user))
    .catch(() => showLoginView());
})();
