(() => {
  "use strict";
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = {
    token: sessionStorage.getItem("fpws-token") || "",
    user: null, permissions: [], page: "overview", revision: -1, pollTimer: null, detailSampleId: null,
    samplePage: 1, sampleFilters: {}, selectedSampleIds: [], chatRoom: "general", adminTab: "users", unreadCount: 0,
    polling: false, pendingPoll: false, healthFailures: 0, passwordRequired: false, statusColors: {}, validationSearch: "",
    workflowConfig: { stages: [], sample_types: [], subtypes: {}, custom_columns: [], transitions: [] },
    avatarObjectUrl: "", brandingObjectUrls: {}, modalCleanup: null,
    preferences: { sample_columns: ["product", "batch", "sample_date", "stage", "status", "assignee_name", "files"], accent_color: "#18a999", avatar_color: "#d4f1ec" },
  };
  const titles = {
    overview: ["WORKSPACE", "Overview"], samples: ["OPERATIONS", "Sample workflow"],
    validation: ["QUALITY CONTROL", "Sheet validation"], chat: ["TEAMWORK", "Team chat"],
    reports: ["INSIGHTS", "Reports"], audit: ["GOVERNANCE", "Audit trail"],
    recycle: ["DATA MANAGEMENT", "Recycle bin"], admin: ["CONFIGURATION", "Administration"],
    help: ["REFERENCE", "Help & about"],
  };
  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[ch]);
  const date = value => value ? new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—";
  const notify = (message, error = false) => {
    const node = document.createElement("div");
    node.className = "toast";
    node.textContent = message;
    if (error) node.style.background = "#a63849";
    $("#toast-stack").append(node);
    setTimeout(() => node.remove(), 3500);
  };
  const has = permission => state.permissions.includes("*") || state.permissions.includes(permission)
    || state.permissions.includes(`${permission.split(".")[0]}.*`);
  const api = async (path, options = {}) => {
    const headers = new Headers(options.headers || {});
    const { timeout, ...fetchOptions } = options;
    if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
    if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
    const response = await fetch(path, {
      ...fetchOptions,
      headers,
      signal: fetchOptions.signal || AbortSignal.timeout(timeout || (options.body instanceof FormData ? 120000 : 12000)),
    });
    $("#content").addEventListener("change", event => {
      if (event.target.matches(".row-select")) setSelected(event.target.value, event.target.checked);
    });
    const type = response.headers.get("content-type") || "";
    if (type.includes("application/json")) {
      const body = await response.json();
      if (!response.ok) {
        if (response.status === 401 && path !== "/api/login") signOut(false);
        throw new Error(body.error || `Request failed (${response.status})`);
      }
      return body;
    }
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return response;
  };
  const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });
  const patch = (path, body) => api(path, { method: "PATCH", body: JSON.stringify(body) });
  const put = (path, body) => api(path, { method: "PUT", body: JSON.stringify(body) });
  const showError = error => notify(error.message || String(error), true);
  const setStatusColors = items => {
    state.statusColors = Object.fromEntries(items.map(status => [status.name, status.color]));
  };
  async function applyPreferences(preferences) {
    state.preferences = preferences;
    document.documentElement.style.setProperty("--teal", preferences.accent_color || "#18a999");
    $("#user-avatar").style.backgroundColor = preferences.avatar_color || "#d4f1ec";
    await refreshAvatar();
  }
  async function refreshAvatar() {
    const avatar = $("#user-avatar");
    try {
      const response = await api("/api/avatar");
      if (state.avatarObjectUrl) URL.revokeObjectURL(state.avatarObjectUrl);
      state.avatarObjectUrl = URL.createObjectURL(await response.blob());
      avatar.style.backgroundImage = `url("${state.avatarObjectUrl}")`;
      avatar.classList.add("has-photo");
    } catch (error) {
      if (error.message !== "Avatar image not found") throw error;
      if (state.avatarObjectUrl) URL.revokeObjectURL(state.avatarObjectUrl);
      state.avatarObjectUrl = "";
      avatar.style.backgroundImage = "";
      avatar.classList.remove("has-photo");
    }
  }
  async function applyBranding() {
    const branding = await api("/api/branding");
    document.title = branding.app_name;
    $("#workspace-name").textContent = branding.app_name;
    const imageTargets = ["#brand-logo-login", "#brand-logo-card", "#brand-logo-sidebar"];
    if (branding.logo_available) {
      const response = await api("/api/branding/logo");
      const objectUrl = URL.createObjectURL(await response.blob());
      if (state.brandingObjectUrls.logo) URL.revokeObjectURL(state.brandingObjectUrls.logo);
      state.brandingObjectUrls.logo = objectUrl;
      for (const selector of imageTargets) {
        const image = $(selector);
        image.src = objectUrl;
        image.classList.remove("hidden");
      }
      $$(".brand-mark").forEach(mark => mark.classList.add("hidden"));
    } else {
      for (const selector of imageTargets) $(selector).classList.add("hidden");
      $$(".brand-mark").forEach(mark => mark.classList.remove("hidden"));
    }
    const loginArt = $(".login-art");
    if (branding.background_available) {
      const response = await api("/api/branding/background");
      const objectUrl = URL.createObjectURL(await response.blob());
      if (state.brandingObjectUrls.background) URL.revokeObjectURL(state.brandingObjectUrls.background);
      state.brandingObjectUrls.background = objectUrl;
      loginArt.style.backgroundImage = `linear-gradient(145deg,#111d32c9,#1d3851bb 67%,#176b63bb),url("${objectUrl}")`;
      loginArt.style.backgroundSize = "cover";
      loginArt.style.backgroundPosition = "center";
    } else {
      loginArt.style.backgroundImage = "";
    }
  }
  async function downloadFile(path, filename) {
    const response = await api(path);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url; link.download = filename || "download"; link.click();
    URL.revokeObjectURL(url);
  }

  function setLive(value) {
    $("#live-dot").className = `live-dot ${value}`;
    $("#live-label").textContent = value === "live" ? "Live · auto-refresh" : value === "offline" ? "Offline · retrying" : "Retrying";
  }
  function signOut(callServer = true) {
    if (callServer && state.token) api("/api/logout", { method: "POST" }).catch(() => {});
    state.token = "";
    sessionStorage.removeItem("fpws-token");
    clearTimeout(state.pollTimer);
    $("#app-shell").classList.add("hidden");
    $("#login-screen").classList.remove("hidden");
    $("#login-form").reset();
  }
  async function enterWorkspace() {
    const result = await api("/api/me");
    state.user = result.user;
    state.permissions = result.permissions || [];
    $("#login-screen").classList.add("hidden");
    $("#app-shell").classList.remove("hidden");
    $("#user-name").textContent = state.user.display_name;
    $("#user-role").textContent = state.user.role;
    $("#user-avatar").textContent = state.user.display_name.trim().charAt(0).toUpperCase();
    $$(".admin-only").forEach(button => button.classList.toggle("hidden", !has("users.manage") && !has("settings.manage")));
    if (state.user.must_change_password) {
      $("#content").innerHTML = `<div class="panel empty"><b>Password change required</b>Set a new password to unlock your workspace.</div>`;
      passwordModal(true);
      return;
    }
    const preferenceResult = await api("/api/preferences");
    await applyPreferences(preferenceResult.preferences);
    await render();
    await poll(true);
  }
  async function poll(force) {
    if (state.polling) {
      state.pendingPoll ||= Boolean(force);
      return;
    }
    state.polling = true;
    try {
      const result = await api("/api/poll");
      setLive("live");
      state.healthFailures = 0;
      const permissionsChanged = JSON.stringify(state.permissions) !== JSON.stringify(result.permissions || []);
      state.user = result.user;
      state.permissions = result.permissions || [];
      $("#user-name").textContent = state.user.display_name;
      $("#user-role").textContent = state.user.role;
      $("#user-avatar").textContent = state.user.display_name.trim().charAt(0).toUpperCase();
      $$(".nav-item").forEach(button => {
        const permission = {
          samples: "samples.view", validation: "validation.view", chat: "chat.use",
          reports: "reports.view", audit: "audit.view", recycle: "samples.view",
          admin: "users.manage",
        }[button.dataset.page];
        if (permission) button.classList.toggle("hidden", !has(permission));
      });
      if (has("chat.use")) {
        const unread = await api("/api/chat/unread");
        $("#chat-badge").textContent = unread.count || "";
        if (unread.count > state.unreadCount && state.page !== "chat") {
          notify(`${unread.count} unread chat message${unread.count === 1 ? "" : "s"}`);
        }
        state.unreadCount = unread.count;
      } else {
        $("#chat-badge").textContent = "";
      }
      if (permissionsChanged && !has(({
        samples: "samples.view", validation: "validation.view", chat: "chat.use",
        reports: "reports.view", audit: "audit.view", recycle: "samples.view",
        admin: "users.manage",
      })[state.page] || "help.view")) state.page = "overview";
      if (result.revision !== state.revision || force) {
        const wasChanged = state.revision !== -1 && result.revision !== state.revision;
        if (wasChanged) {
          const preferences = await api("/api/preferences");
          await applyPreferences(preferences.preferences);
        }
        state.revision = result.revision;
        if (wasChanged && state.page === "chat") notify("New workspace activity");
        await render();
      } else if (permissionsChanged) {
        await render();
      }
    } catch (error) {
      try {
        await fetch("/api/health", { cache: "no-store", signal: AbortSignal.timeout(2500) });
        state.healthFailures = 0;
        setLive("retrying");
      } catch {
        state.healthFailures++;
        setLive(state.healthFailures >= 3 ? "offline" : "retrying");
      }
    } finally {
      state.polling = false;
      const nextForce = state.pendingPoll;
      state.pendingPoll = false;
      clearTimeout(state.pollTimer);
      if (state.token) state.pollTimer = setTimeout(() => poll(nextForce), 3500);
    }
  }
  async function render() {
    if (!state.user) return;
    const [kicker, title] = titles[state.page] || titles.overview;
    $("#section-kicker").textContent = kicker;
    $("#page-title").textContent = title;
    $("#quick-add").classList.toggle("hidden", !has("samples.create") || !["overview", "samples"].includes(state.page));
    try {
      if (state.page === "overview") await renderOverview();
      else if (state.page === "samples") await renderSamples();
      else if (state.page === "validation") await renderValidation();
      else if (state.page === "chat") await renderChat();
      else if (state.page === "reports") await renderReports();
      else if (state.page === "audit") await renderAudit();
      else if (state.page === "recycle") await renderRecycle();
      else if (state.page === "admin") await renderAdmin();
      else await renderHelp();
    } catch (error) {
      $("#content").innerHTML = `<div class="panel empty"><b>Unable to load this section</b>${esc(error.message)}</div>`;
    }
  }
  async function renderOverview() {
    const [result, workflow] = await Promise.all([
      has("samples.view") ? api("/api/dashboard") : Promise.resolve({ recent: [], total: 0, counts: {} }),
      has("samples.view") ? api("/api/workflow") : Promise.resolve({ items: [] }),
    ]);
    state.workflowConfig = workflow.config || state.workflowConfig;
    setStatusColors(workflow.items);
    const items = result.recent || [];
    const counts = result.counts || {};
    $("#sample-count").textContent = result.total ? result.total : "";
    $("#content").innerHTML = `
      <div class="hero"><div class="hero-copy"><p class="eyebrow">YOUR QUALITY WORKSPACE</p><h2>Good work starts with clarity.</h2><p>Track every sample handoff, keep your team aligned and move confidently to release.</p></div><button class="button primary" data-action="new-sample">＋ Register samples</button></div>
      <div class="grid stats">${[["Registered","Registered","▤"],["Pending","Pending review","◷"],["Ongoing","In progress","↗"],["Completed","Completed","✓"]].map(([name,label,icon]) => `<div class="stat-card"><span class="stat-label">${label}</span><strong>${counts[name] || 0}</strong><span class="stat-icon">${icon}</span></div>`).join("")}</div>
      <div class="two-col"><div class="panel"><div class="panel-title"><h3>Recent sample activity</h3><button class="button ghost small" data-page="samples">All samples →</button></div>
        ${sampleTable(items, false)}</div>
        <div class="panel"><div class="panel-title"><h3>Workflow pulse</h3><small>Current page snapshot</small></div>
        <div class="card-list">${["Received","Pending","Ongoing","Completed","Reviewed","Approved"].map(name => {
          const n = counts[name] || 0;
          return `<div class="list-row"><div><b>${esc(name)}</b><small>${n ? `${n} sample${n === 1 ? "" : "s"}` : "Nothing waiting here"}</small></div><span class="status-pill">${n}</span></div>`;
        }).join("")}</div></div></div>`;
  }
  const columnLabels = {
    product: "Product", batch: "Batch", sample_date: "Date", sample_time: "Time",
    stage: "Stage", sample_type: "Sample type", type_detail: "Type detail",
    status: "Status", assignee_name: "Analyst", comment: "Comment", files: "Files",
  };
  function customFieldEditor(columns, values = {}) {
    if (!columns.length) return `<label class="span-2">Custom columns (JSON object)<textarea name="custom_fields" placeholder='{"Department":"Receiving","Line":"Line 2"}'>${esc(JSON.stringify(values, null, 2))}</textarea></label>`;
    return columns.map(column => {
      const name = `custom_field:${column.key}`;
      const value = values[column.key] ?? "";
      const required = column.required ? "required" : "";
      if (column.type === "select") return `<label>${esc(column.label)}<select name="${esc(name)}" ${required}><option value="">Select</option>${column.options.map(option => `<option ${String(value) === option ? "selected" : ""}>${esc(option)}</option>`).join("")}</select></label>`;
      if (column.type === "checkbox") return `<label class="check-option"><input type="checkbox" name="${esc(name)}" ${value ? "checked" : ""}>${esc(column.label)}</label>`;
      return `<label>${esc(column.label)}<input name="${esc(name)}" type="${esc(column.type)}" value="${esc(value)}" ${required}></label>`;
    }).join("");
  }
  function collectCustomFields(form) {
    const columns = state.workflowConfig.custom_columns || [];
    if (!columns.length) {
      try { return JSON.parse(form.get("custom_fields") || "{}"); }
      catch { throw new Error("Custom columns must be valid JSON"); }
    }
    return Object.fromEntries(columns.map(column => {
      const field = form.get(`custom_field:${column.key}`);
      return [column.key, column.type === "checkbox" ? form.has(`custom_field:${column.key}`) : field];
    }));
  }
  function visibleSampleColumns(items) {
    const custom = [...new Set(items.flatMap(item => Object.keys(item.custom_fields || {})))];
    const configured = (state.workflowConfig.custom_columns || []).filter(column => column.show_in_table).map(column => `custom:${column.key}`);
    const available = new Set([...Object.keys(columnLabels), ...custom.map(key => `custom:${key}`), ...configured]);
    const selected = (state.preferences.sample_columns || []).filter(key => available.has(key) || key.startsWith("custom:"));
    return selected.length ? selected : ["product", "batch", "sample_date", "stage", "status", "assignee_name", "files"];
  }
  function sampleCell(item, column) {
    if (column === "status") return `<span class="status-pill" style="--status-color:${esc(state.statusColors[item.status] || "#64748b")}">${esc(item.status)}</span>`;
    if (column === "files") return `COA ${item.coa_count || 0} · Chart ${item.chart_count || 0}`;
    if (column.startsWith("custom:")) return esc(item.custom_fields?.[column.slice(7)] ?? "");
    return esc(item[column] ?? (column === "assignee_name" ? "Unassigned" : ""));
  }
  const sampleTable = (items, withSelection = true) => {
    if (!items.length) return `<div class="empty"><b>No samples yet</b>Register a product batch to start the workflow.</div>`;
    const columns = visibleSampleColumns(items);
    const header = columns.map(column => `<th>${esc(columnLabels[column] || column.slice(7))}</th>`).join("");
    const rows = items.map(item => `<tr data-sample="${item.id}" ${withSelection ? `data-detail-id="${item.id}" class="${state.detailSampleId === item.id ? "selected-row" : ""}"` : ""}>
      ${withSelection ? `<td><input type="checkbox" class="row-select" value="${item.id}" ${state.selectedSampleIds.includes(item.id) ? "checked" : ""}></td>` : ""}
      ${columns.map(column => `<td>${sampleCell(item, column)}</td>`).join("")}
      <td><div class="table-actions">${has("samples.edit") ? `<button class="button ghost small" data-action="edit-sample" data-id="${item.id}">Edit</button>` : ""}${has("samples.status") ? `<button class="button ghost small" data-action="status" data-id="${item.id}">Status</button>` : ""}${has("files.view") ? `<button class="button ghost small" data-action="files" data-id="${item.id}">Files</button>` : ""}<button class="button ghost small" data-action="history" data-id="${item.id}">History</button></div></td>
    </tr>`).join("");
    return `<div class="table-wrap"><table><thead><tr>${withSelection ? "<th><input type='checkbox' data-action='select-all'></th>" : ""}${header}<th>Actions</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  };
  async function renderSamples() {
    const params = new URLSearchParams({ page: state.samplePage, limit: 100 });
    for (const [key, value] of Object.entries(state.sampleFilters)) {
      for (const item of Array.isArray(value) ? value : [value]) if (item) params.append(key, item);
    }
    const result = await api(`/api/samples?${params}`);
    $("#sample-count").textContent = result.total || "";
    const opts = await api("/api/workflow").catch(() => ({ items: [], config: state.workflowConfig }));
    state.workflowConfig = opts.config || state.workflowConfig;
    setStatusColors(opts.items);
    const tableMarkup = `<div class="table-card"><div class="table-toolbar">
        <input id="filter-product" placeholder="Product" value="${esc(state.sampleFilters.product || "")}">
        <input id="filter-batch" placeholder="Batch" value="${esc(state.sampleFilters.batch || "")}">
        <select id="filter-status" multiple title="Choose one or more statuses">${opts.items.map(s => `<option value="${esc(s.name)}" ${(state.sampleFilters.status || []).includes?.(s.name) ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
        <select id="filter-stage"><option value="">All stages</option>${(state.workflowConfig.stages || []).map(x => `<option ${state.sampleFilters.stage === x ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
        <select id="filter-type"><option value="">All sample types</option>${(state.workflowConfig.sample_types || []).map(x => `<option ${state.sampleFilters.sample_type === x ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
        <input id="filter-from" type="date" title="From date" value="${esc(state.sampleFilters.from || "")}">
        <input id="filter-to" type="date" title="To date" value="${esc(state.sampleFilters.to || "")}">
        <button class="button ghost" data-action="filter">Apply filters</button><button class="button ghost" data-action="clear-filters">Clear</button><button class="button ghost" data-action="sample-columns">Columns</button>
      </div>${sampleTable(result.items)}
      <div class="table-footer"><span>${result.total} sample${result.total === 1 ? "" : "s"} · Page ${result.page} of ${Math.max(1, Math.ceil(result.total / result.limit))}</span>
        <div class="table-actions">${has("samples.status") ? `<button class="button ghost small" data-action="bulk-status">Bulk status</button>` : ""}${has("samples.edit") ? `<button class="button ghost small" data-action="bulk-comment">Bulk comment</button>` : ""}${has("samples.assign") ? `<button class="button ghost small" data-action="bulk-assign">Assign</button>` : ""}${has("samples.delete") ? `<button class="button ghost small" data-action="bulk-delete">Delete</button>` : ""}<button class="button ghost small" data-action="page-first" ${result.page <= 1 ? "disabled" : ""}>First</button><button class="button ghost small" data-action="page-prev" ${result.page <= 1 ? "disabled" : ""}>← Prev</button><button class="button ghost small" data-action="page-next" ${result.items.length < result.limit ? "disabled" : ""}>Next →</button><button class="button ghost small" data-action="page-last" data-pages="${Math.max(1, Math.ceil(result.total / result.limit))}" ${result.items.length < result.limit ? "disabled" : ""}>Last</button></div>
      </div></div>`;
    let detailMarkup = "";
    if (state.detailSampleId) {
      const { sample } = await api(`/api/samples/${state.detailSampleId}`).catch(error => {
        if (error.message === "Sample not found") {
          state.detailSampleId = null;
          return { sample: null };
        }
        throw error;
      });
      if (sample) {
        const values = [
          ["Batch", sample.batch], ["Sample date", sample.sample_date], ["Time", sample.sample_time],
          ["Stage", sample.stage], ["Sample type", sample.sample_type], ["Type detail", sample.type_detail],
          ["Analyst", sample.assignee_name || "Unassigned"], ["Comment", sample.comment || "—"],
        ];
        detailMarkup = `<div class="detail-resizer" role="separator" aria-label="Resize sample details" tabindex="0"></div>
          <aside class="sample-detail-pane"><div class="detail-head"><div><p class="eyebrow">SAMPLE DETAILS</p><h3>${esc(sample.product)}</h3><span>${esc(sample.batch)}</span></div>
            <div class="detail-controls"><button class="button ghost small" data-action="detail-dock">${window.innerWidth <= 900 || state.preferences.detail_dock === "bottom" ? "Dock right" : "Dock bottom"}</button><button class="icon-button" data-action="detail-close" aria-label="Close details">×</button></div></div>
            <div class="detail-status"><span class="status-pill" style="--status-color:${esc(state.statusColors[sample.status] || "#64748b")}">${esc(sample.status)}</span><small>Updated ${date(sample.updated_at)}</small></div>
            <div class="detail-fields">${values.map(([label, value]) => `<div><small>${label}</small><span>${esc(value || "—")}</span></div>`).join("")}
              ${Object.entries(sample.custom_fields || {}).map(([key, value]) => `<div><small>${esc((state.workflowConfig.custom_columns || []).find(col => col.key === key)?.label || key)}</small><span>${esc(value)}</span></div>`).join("")}</div>
            <div class="table-actions detail-actions">${has("samples.edit") ? `<button class="button ghost small" data-action="edit-sample" data-id="${sample.id}">Edit</button>` : ""}${has("samples.status") ? `<button class="button ghost small" data-action="status" data-id="${sample.id}">Workflow action</button>` : ""}${has("files.view") ? `<button class="button ghost small" data-action="files" data-id="${sample.id}">Files</button>` : ""}<button class="button ghost small" data-action="history" data-id="${sample.id}">History</button></div>
          </aside>`;
      }
    }
    const dock = window.innerWidth <= 900 ? "bottom" : (state.preferences.detail_dock || "right");
    const size = Number(state.preferences.detail_size) || 360;
    $("#content").innerHTML = `<div class="section-head"><div><h2>Sample register</h2><p>Review and coordinate every product sample across the laboratory.</p></div><div class="actions"><button class="button primary" data-action="new-sample">＋ Register samples</button></div></div>
      <div class="sample-workspace ${detailMarkup ? `dock-${dock}` : ""}" style="--detail-size:${size}px"><div class="sample-table-column">${tableMarkup}</div>${detailMarkup}</div>`;
  }
  function closeModal() {
    state.modalCleanup?.();
    state.modalCleanup = null;
    $("#modal-root").innerHTML = "";
  }
  function tablePreview(result) {
    const header = (result.headers || []).map(value => `<th>${esc(value)}</th>`).join("");
    const rows = (result.rows || []).map(row => `<tr>${row.map(value => `<td>${esc(value)}</td>`).join("")}</tr>`).join("");
    const limited = result.limited ? "<p class='subtle'>Preview is limited to a safe sample of this file.</p>" : "";
    return `${limited}<div class="preview-table-wrap"><table class="preview-table"><thead><tr>${header}</tr></thead><tbody>${rows || `<tr><td colspan="${Math.max(1, (result.headers || []).length)}">No data rows</td></tr>`}</tbody></table></div>`;
  }
  async function previewFile(path, filename, permission) {
    if (!has(permission)) return notify("You do not have permission to preview this file", true);
    const preview = await api(path);
    if (!(preview instanceof Response)) {
      modal(`Preview · ${filename}`, tablePreview(preview), async () => {});
    } else {
      const objectUrl = URL.createObjectURL(await preview.blob());
      modal(`Preview · ${filename}`, `<iframe class="file-preview-frame" src="${esc(objectUrl)}" title="${esc(filename)}"></iframe>`, async () => {});
      state.modalCleanup = () => URL.revokeObjectURL(objectUrl);
    }
    $(".modal-foot").classList.add("hidden");
  }
  function modal(title, content, onSubmit, submitLabel = "Save") {
    closeModal();
    const root = $("#modal-root");
    root.innerHTML = `<div class="modal-backdrop"><form class="modal"><div class="modal-head"><h2>${esc(title)}</h2><button type="button" class="icon-button" data-action="close-modal">×</button></div><div class="modal-body">${content}<p class="error-text" id="modal-error"></p></div><div class="modal-foot"><button type="button" class="button ghost" data-action="close-modal">Cancel</button><button class="button primary" type="submit">${esc(submitLabel)}</button></div></form></div>`;
    $(".modal").addEventListener("submit", async event => {
      event.preventDefault();
      try { await onSubmit(new FormData(event.currentTarget)); closeModal(); }
      catch (error) { $("#modal-error").textContent = error.message; }
    });
    $(".modal-backdrop").addEventListener("click", event => {
      if (event.target.classList.contains("modal-backdrop") && !state.passwordRequired) closeModal();
    });
  }
  function sampleForm() {
    const config = state.workflowConfig;
    const stages = config.stages || [];
    const types = config.sample_types || [];
    const stageInput = stages.length ? `<select name="stage">${stages.map(value => `<option>${esc(value)}</option>`).join("")}</select>` : `<input name="stage" placeholder="e.g. Finished product">`;
    const typeInput = types.length ? `<select name="sample_type"><option value="">Select type</option>${types.map(value => `<option>${esc(value)}</option>`).join("")}</select>` : `<input name="sample_type">`;
    const hasSubtypes = Object.values(config.subtypes || {}).some(values => values.length);
    const detailInput = hasSubtypes ? `<select name="type_detail"><option value="">Select detail</option></select>` : `<input name="type_detail" placeholder="Optional detail">`;
    return `<div class="form-grid">
    <label>Product<input name="product" required maxlength="160" placeholder="e.g. Product A"></label>
    <label>Batch or range<input name="batch" required placeholder="e.g. B24001 or B24001 -> B24005"></label>
    <label>Sample date<input name="sample_date" type="date" required></label>
    <label>Time<input name="sample_time" type="time"></label>
    <label>Stage${stageInput}</label>
    <label>Sample type${typeInput}</label>
    <label>Type detail${detailInput}</label>
    <label class="span-2">Comment<textarea name="comment" placeholder="Notes for the next handoff"></textarea></label>
    ${customFieldEditor(config.custom_columns || [])}
  </div>`;
  }
  async function newSampleModal() {
    const result = await api("/api/workflow");
    state.workflowConfig = result.config || state.workflowConfig;
    modal("Register sample batch", sampleForm(), async form => {
      const payload = Object.fromEntries(form.entries());
      payload.custom_fields = collectCustomFields(form);
      await post("/api/samples", payload);
      notify("Sample registration saved");
      await render();
    }, "Register");
    const typeSelect = $(".modal select[name=sample_type]");
    const detailSelect = $(".modal select[name=type_detail]");
    if (typeSelect && detailSelect) {
      const update = () => {
        const values = state.workflowConfig.subtypes?.[typeSelect.value] || [];
        detailSelect.replaceChildren(new Option("Select detail", ""), ...values.map(value => new Option(value, value)));
      };
      typeSelect.addEventListener("change", update);
      update();
    }
  }
  async function statusModal(id) {
    const [statuses, { sample }] = await Promise.all([api("/api/workflow"), api(`/api/samples/${id}`)]);
    state.workflowConfig = statuses.config || state.workflowConfig;
    setStatusColors(statuses.items);
    const actions = (statuses.config?.transitions || []).filter(action => action.from_status === "*" || action.from_status === sample.status);
    if (statuses.config?.transitions?.length && !actions.length) {
      notify("No workflow actions are configured for this sample status", true);
      return;
    }
    const choices = actions.length
      ? actions.map(action => `<option value="${esc(action.to_status)}" data-transition-id="${action.id}">${esc(action.label)} → ${esc(action.to_status)}</option>`).join("")
      : statuses.items.map(status => `<option>${esc(status.name)}</option>`).join("");
    const content = `<label>${actions.length ? "Workflow action" : "Workflow status"}<select name="status" required>${choices}</select></label><label style="margin-top:12px">Comment<textarea name="comment" maxlength="4000"></textarea></label>`;
    modal("Update sample status", content, async form => {
      const payload = Object.fromEntries(form.entries());
      const transitionId = form.get("status") && $(".modal select[name=status] option:checked")?.dataset.transitionId;
      if (transitionId) payload.transition_id = transitionId;
      await post(`/api/samples/${id}/status`, payload);
      notify("Workflow status updated");
      await render();
    });
  }
  async function editSampleModal(id) {
    const [{ sample }, workflow] = await Promise.all([api(`/api/samples/${id}`), api("/api/workflow")]);
    state.workflowConfig = workflow.config || state.workflowConfig;
    const fields = [
      ["product", "Product"], ["batch", "Batch"], ["sample_date", "Sample date"],
      ["sample_time", "Time"], ["stage", "Stage"], ["sample_type", "Sample type"],
      ["type_detail", "Type detail"], ["comment", "Comment"],
    ];
    const content = `<div class="form-grid">${fields.map(([name, label]) => {
      const value = esc(sample[name] || "");
      if (name === "comment") return `<label class="span-2">${label}<textarea name="${name}">${value}</textarea></label>`;
      const choices = name === "stage" ? state.workflowConfig.stages
        : name === "sample_type" ? state.workflowConfig.sample_types
          : name === "type_detail" ? state.workflowConfig.subtypes?.[sample.sample_type] : [];
      if (choices?.length) {
        const options = [...new Set([...choices, sample[name]].filter(Boolean))];
        return `<label>${label}<select name="${name}"><option value="">Select</option>${options.map(option => `<option ${sample[name] === option ? "selected" : ""}>${esc(option)}</option>`).join("")}</select></label>`;
      }
      const type = name === "sample_date" ? "date" : name === "sample_time" ? "time" : "text";
      return `<label>${label}<input name="${name}" type="${type}" value="${value}"></label>`;
    }).join("")}${customFieldEditor(state.workflowConfig.custom_columns || [], sample.custom_fields || {})}</div>`;
    modal("Edit sample", content, async form => {
      const payload = Object.fromEntries(form.entries());
      payload.custom_fields = collectCustomFields(form);
      await patch(`/api/samples/${id}`, payload);
      notify("Sample details updated"); await render();
    });
    const typeSelect = $(".modal select[name=sample_type]");
    const detailSelect = $(".modal select[name=type_detail]");
    if (typeSelect && detailSelect) typeSelect.addEventListener("change", () => {
      const values = state.workflowConfig.subtypes?.[typeSelect.value] || [];
      const selected = sample.type_detail;
      detailSelect.replaceChildren(new Option("Select detail", ""), ...values.map(value => new Option(value, value)));
      if (values.includes(selected)) detailSelect.value = selected;
    });
  }
  async function sampleColumnsModal() {
    const result = await api("/api/samples?limit=100");
    const custom = [...new Set(result.items.flatMap(item => Object.keys(item.custom_fields || {})))];
    const configured = (state.workflowConfig.custom_columns || []).filter(column => column.show_in_table).map(column => [`custom:${column.key}`, column.label]);
    const options = [...Object.entries(columnLabels), ...new Map([...custom.map(key => [`custom:${key}`, key]), ...configured]).entries()];
    const selected = new Set(state.preferences.sample_columns || []);
    const content = `<div class="form-grid">${options.map(([key, label]) => `<label class="check-option"><input type="checkbox" name="column" value="${esc(key)}" ${selected.has(key) ? "checked" : ""}>${esc(label)}</label>`).join("")}</div>`;
    modal("Choose visible sample columns", content, async form => {
      const columns = form.getAll("column");
      if (!columns.length) throw new Error("Keep at least one sample column visible");
      const result = await put("/api/preferences", { sample_columns: columns });
      await applyPreferences(result.preferences);
      notify("Sample table layout saved for your account");
      await render();
    }, "Save layout");
  }
  function profilePreferencesModal() {
    modal("Personalize your workspace", `<div class="form-grid">
      <label>Accent color<input name="accent_color" type="color" value="${esc(state.preferences.accent_color || "#18a999")}"></label>
      <label>Avatar color<input name="avatar_color" type="color" value="${esc(state.preferences.avatar_color || "#d4f1ec")}"></label>
      <label class="span-2">Profile photo<input name="photo" type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"></label>
      <label class="check-option span-2"><input name="remove_avatar" type="checkbox">Remove the current profile photo</label>
      <p class="span-2 subtle">Your colors and visible sample columns are saved to your user account and shared across your open sessions.</p>
    </div>`, async form => {
      const result = await put("/api/preferences", {
        accent_color: form.get("accent_color"), avatar_color: form.get("avatar_color"),
      });
      const photo = form.get("photo");
      if (photo?.size) {
        const upload = new FormData();
        upload.append("photo", photo);
        await api("/api/avatar", { method: "POST", body: upload });
      } else if (form.has("remove_avatar")) {
        await api("/api/avatar", { method: "DELETE" });
      }
      await applyPreferences(result.preferences);
      notify("Personal appearance saved");
    }, "Save appearance");
  }
  async function fileModal(id) {
    const [coa, chart] = await Promise.all([api(`/api/files/coa/${id}`), api(`/api/files/chart/${id}`)]);
    modal("Sample files", `<div class="card-list">${[["COA · Excel","coa",coa.items],["Sample chart · PDF","chart",chart.items]].map(([label, kind, files]) => `
      <div class="list-row"><div><b>${label}</b><small>${files.length} file${files.length === 1 ? "" : "s"}</small></div>${has("files.upload") ? `<input type="file" data-kind="${kind}" accept="${kind === "coa" ? ".xlsx,.xlsm,.xls,.csv" : ".pdf"}">` : ""}</div>
      ${files.map(file => `<div class="list-row"><div><b>${esc(file.filename)}</b><small>Added ${date(file.created_at)}</small></div><div class="table-actions">${has("files.download") ? `<button type="button" class="button ghost small" data-action="preview-file" data-url="/api/files/preview/${file.id}" data-permission="files.download" data-name="${esc(file.filename)}">Preview</button><button type="button" class="button ghost small" data-action="download" data-url="/api/files/download/${file.id}" data-name="${esc(file.filename)}">Download</button>` : ""}${has("files.upload") ? `<button type="button" class="button ghost small" data-action="file-replace" data-id="${file.id}">Replace</button>` : ""}${has("files.delete") ? `<button type="button" class="button danger small" data-action="file-delete" data-id="${file.id}">Delete</button>` : ""}</div></div>`).join("")}`).join("")}</div>`, async form => {
      for (const input of $$('input[type="file"]', $("#modal-root"))) {
        if (input.files[0]) {
          const data = new FormData(); data.append("file", input.files[0]);
          await api(`/api/files/${input.dataset.kind}/${id}`, { method: "POST", body: data });
        }
      }
      notify("Files updated"); await render();
    }, "Upload selected");
    if (!has("files.upload")) $(".modal-foot .button.primary").remove();
  }
  async function replaceSampleFile(id) {
    modal("Replace sample file", `<label>Choose replacement<input name="file" type="file" accept=".xlsx,.xlsm,.xls,.csv,.pdf" required></label>`, async form => {
      const data = new FormData(); data.append("file", form.get("file"));
      await api(`/api/files/${id}`, { method: "PUT", body: data });
      notify("Sample file replaced"); await render();
    }, "Replace file");
  }
  async function historyModal(id) {
    const result = await api(`/api/samples/${id}/history`);
    const items = result.items.map(x => `<div class="list-row"><div><b>${esc(x.action)}</b><small>${esc(x.display_name || "System")} · ${date(x.created_at)} · ${esc(JSON.stringify(x.details))}</small></div></div>`).join("");
    modal("Sample history", `<div class="card-list">${items || "<div class='empty'>No history recorded.</div>"}</div>`, async () => {});
    $(".modal-foot").classList.add("hidden");
  }
  function selectedIds() { return state.selectedSampleIds; }
  function setSelected(id, selected) {
    const value = Number(id);
    state.selectedSampleIds = selected
      ? [...new Set([...state.selectedSampleIds, value])]
      : state.selectedSampleIds.filter(item => item !== value);
  }
  async function bulkAction(action) {
    const ids = selectedIds();
    if (!ids.length) return notify("Select at least one sample", true);
    if (action === "delete" && !confirm(`Move ${ids.length} sample(s) to the recycle bin?`)) return;
    const apply = async values => {
      await post("/api/samples/bulk", { ids, action, ...values });
      notify(`${ids.length} samples updated`);
      await render();
    };
    if (action === "comment") {
      modal("Bulk comment", `<label>Comment<textarea name="comment" maxlength="4000" required></textarea></label>`,
        form => apply({ comment: form.get("comment") }));
    } else if (action === "status") {
      const statuses = await api("/api/workflow");
      modal("Bulk status change", `<div class="form-grid"><label>Status<select name="status">${statuses.items.map(s => `<option>${esc(s.name)}</option>`).join("")}</select></label><label class="span-2">Comment (required for OOS or Awaiting)<textarea name="comment"></textarea></label></div>`,
        form => apply({ status: form.get("status"), comment: form.get("comment") }));
    } else if (action === "assign") {
      const users = await api("/api/assignable-users");
      modal("Assign samples", `<label>Analyst<select name="assignee_id"><option value="">Unassigned</option>${users.items.map(user => `<option value="${user.id}">${esc(user.display_name)} · ${esc(user.role)}</option>`).join("")}</select></label>`,
        form => apply({ assignee_id: form.get("assignee_id") || null }));
    } else {
      await apply({});
    }
  }
  async function renderValidation() {
    const result = await api(`/api/validation/products?q=${encodeURIComponent(state.validationSearch)}`);
    $("#content").innerHTML = `<div class="section-head"><div><h2>Excel sheet validation</h2><p>Keep controlled validation records organized by product.</p></div><div class="actions">${has("validation.upload") ? `<button class="button primary" data-action="validation-add">＋ Register product</button>` : ""}</div></div>
      <div class="table-toolbar"><input id="validation-search" placeholder="Search products or file names" value="${esc(state.validationSearch)}"><button class="button ghost" data-action="validation-search">Search</button></div>
      <div class="card-list">${result.items.map(p => `<div class="list-row"><div><b>${esc(p.name)}</b><small>${p.file_count} file${p.file_count === 1 ? "" : "s"} · Added ${date(p.created_at)}</small></div><div class="table-actions">${has("validation.view") ? `<button class="button ghost small" data-action="validation-files" data-id="${p.id}">Files</button>` : ""}${has("validation.upload") ? `<button class="button ghost small" data-action="validation-upload" data-id="${p.id}">Upload</button><button class="button ghost small" data-action="validation-rename" data-id="${p.id}" data-name="${esc(p.name)}">Rename</button>` : ""}${has("validation.delete") ? `<button class="button danger small" data-action="validation-delete" data-id="${p.id}">Delete</button>` : ""}</div></div>`).join("") || `<div class="panel empty"><b>No validation products</b>Add a product to maintain its validation files.</div>`}</div>`;
  }
  async function validationAdd() {
    modal("Register validation product", `<label>Product name<input name="name" required maxlength="160"></label>`, async form => {
      await post("/api/validation/products", { name: form.get("name") }); notify("Product registered"); await render();
    });
  }
  async function validationFiles(productId) {
    const result = await api(`/api/validation/products/${productId}/files`);
    const content = `<div class="card-list">${result.items.map(f => `<div class="list-row"><div><b>${esc(f.filename)}</b><small>${date(f.created_at)}</small></div><div class="table-actions">${has("validation.download") ? `<button type="button" class="button ghost small" data-action="preview-file" data-url="/api/validation/files/${f.id}/preview" data-permission="validation.download" data-name="${esc(f.filename)}">Preview</button><button type="button" class="button ghost small" data-action="download" data-url="/api/validation/files/${f.id}" data-name="${esc(f.filename)}">Download</button>` : ""}${has("validation.replace") ? `<button type="button" class="button ghost small" data-action="validation-replace" data-id="${f.id}">Replace</button>` : ""}${has("validation.delete") ? `<button type="button" class="button danger small" data-action="validation-file-delete" data-id="${f.id}">Delete</button>` : ""}</div></div>`).join("") || "<div class='empty'>No files for this product.</div>"}</div>`;
    modal("Validation files", content, async () => {});
    $(".modal-foot").classList.add("hidden");
  }
  async function validationUpload(productId) {
    modal("Upload validation files", `<label>Choose Excel or PDF files<input type="file" name="files" accept=".xlsx,.xlsm,.xls,.csv,.pdf" multiple required></label>`, async form => {
      const data = new FormData();
      for (const file of form.getAll("files")) data.append("files", file);
      await api(`/api/validation/products/${productId}/files`, { method: "POST", body: data });
      notify("Validation files uploaded"); await render();
    }, "Upload");
  }
  async function validationReplace(fileId) {
    modal("Replace validation file", `<label>Choose replacement<input type="file" name="file" accept=".xlsx,.xlsm,.xls,.csv,.pdf" required></label>`, async form => {
      const data = new FormData(); data.append("file", form.get("file"));
      await api(`/api/validation/files/${fileId}`, { method: "PUT", body: data }); notify("File replaced"); await render();
    }, "Replace");
  }
  async function renderChat() {
    const users = await api("/api/chat/users").catch(error => {
      if (error.message.includes("disabled")) return { items: [], disabled: true };
      throw error;
    });
    if (users.disabled) {
      $("#content").innerHTML = `<div class="panel empty"><b>Chat is currently disabled</b>An administrator can enable it in Administration.</div>`;
      return;
    }
    const room = state.chatRoom;
    const result = await api(`/api/chat/messages?recipient=${encodeURIComponent(room)}`);
    await post("/api/chat/read", { room });
    $("#content").innerHTML = `<div class="section-head"><div><h2>Team chat</h2><p>Coordinate directly with your receiving and quality colleagues.</p></div></div>
      <div class="chat-layout"><aside class="chat-rooms"><h3>ROOMS</h3><button class="chat-room ${room === "general" ? "active" : ""}" data-action="chat-room" data-room="general">◎ General</button><h3 style="margin-top:22px">DIRECT</h3>${users.items.map(u => `<button class="chat-room ${room === String(u.id) ? "active" : ""}" data-action="chat-room" data-room="${u.id}">◦ ${esc(u.display_name)}</button>`).join("")}</aside>
      <div class="chat-main"><div class="chat-head">${room === "general" ? "General room" : esc(users.items.find(u => String(u.id) === room)?.display_name || "Direct message")}</div>
      <div class="chat-messages">${result.items.map(m => `<div class="message ${m.sender_id === state.user.id ? "mine" : ""}"><small>${esc(m.sender_name)} · ${date(m.created_at)}${m.sender_id === state.user.id || has("chat.moderate") ? ` <button type="button" class="icon-button" data-action="chat-delete" data-id="${m.id}" title="Delete message">×</button>` : ""}</small>${esc(m.body)}</div>`).join("") || "<div class='empty'>Start the conversation.</div>"}</div>
      <form class="chat-compose" id="chat-form"><input name="body" placeholder="Write a message…" maxlength="4000" required><button class="button primary">Send</button></form></div></div>`;
    $(".chat-messages").scrollTop = $(".chat-messages").scrollHeight;
  }
  async function renderReports() {
    const templates = has("reports.view") ? await api("/api/reports/templates") : { items: [] };
    $("#content").innerHTML = `<div class="section-head"><div><h2>Reports &amp; templates</h2><p>Export a filtered or selected sample register as a polished PDF.</p></div><div class="actions"><button class="button ghost" data-action="template-new">＋ Design template</button></div></div>
      <div class="panel" style="margin-bottom:14px"><div class="panel-title"><h3>Export report</h3><small>Up to 5,000 selected samples</small></div>
      <div class="form-grid"><label>Template<select id="report-template"><option value="">Default report</option>${templates.items.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select></label><label>Sample IDs (optional, comma-separated)<input id="report-ids" placeholder="${state.selectedSampleIds.length ? `${state.selectedSampleIds.length} selected samples will be exported` : "Leave blank to export recent samples"}"></label></div>
      ${state.selectedSampleIds.length ? `<p class="subtle">${state.selectedSampleIds.length} samples selected from the register. <button class="button ghost small" data-action="selection-clear">Clear selection</button></p>` : ""}
      <div style="margin-top:14px"><button class="button primary" data-action="report-export">Download PDF</button></div></div>
      <div class="panel"><div class="panel-title"><h3>Saved templates</h3><small>Paper, orientation and visible columns</small></div>
      <div class="card-list">${templates.items.map(t => `<div class="list-row"><div><b>${esc(t.name)}</b><small>${esc(t.config.paper_size || "A4")} · ${esc(t.config.orientation || "landscape")} · ${t.config.columns?.length || 9} columns</small></div><button class="button ghost small" data-action="template-duplicate" data-id="${t.id}">Duplicate</button></div>`).join("") || "<div class='empty'>No custom templates saved.</div>"}</div></div>`;
  }
  async function newTemplate() {
    modal("Design a report template", `<div class="form-grid"><label>Template name<input name="name" required></label><label>Report title<input name="title" value="Finished Product Workflow Report"></label><label>Paper size<select name="paper_size"><option>A4</option><option>Letter</option><option>Legal</option></select></label><label>Orientation<select name="orientation"><option>landscape</option><option>portrait</option></select></label><label class="span-2">Columns (comma-separated keys)<input name="columns" value="product,batch,sample_date,stage,sample_type,status,comment"></label><label class="span-2">Header block<textarea name="header" placeholder="Optional department, batch or other heading"></textarea></label><label class="span-2">Footer text<textarea name="footer" placeholder="Optional footer text (copyright is always included)"></textarea></label><label class="check-option span-2"><input name="include_logo" type="checkbox" checked> Include workspace logo in the PDF when configured</label><div class="span-2"><b>Live layout preview</b><div id="report-live-preview" class="report-preview"></div></div></div>`, async form => {
      const config = { title: form.get("title"), paper_size: form.get("paper_size"), orientation: form.get("orientation"), columns: form.get("columns").split(",").map(x => x.trim()).filter(Boolean), header: form.get("header"), footer: form.get("footer"), include_logo: form.get("include_logo") === "on" };
      await post("/api/reports/templates", { name: form.get("name"), config }); notify("Report template saved"); await render();
    });
    const formElement = $(".modal");
    const updatePreview = () => {
      const values = new FormData(formElement);
      const columns = String(values.get("columns") || "").split(",").map(value => value.trim()).filter(Boolean).slice(0, 5);
      const logo = values.get("include_logo") === "on"
        ? (state.brandingObjectUrls.logo
          ? `<img src="${esc(state.brandingObjectUrls.logo)}" alt="Workspace logo">`
          : "<div class='report-preview-logo-placeholder'>Workspace logo</div>")
        : "";
      $("#report-live-preview").innerHTML = `<div class="report-preview-page ${values.get("orientation") === "portrait" ? "portrait" : "landscape"}">${logo}<h3>${esc(values.get("title") || "Finished Product Workflow Report")}</h3>${values.get("header") ? `<p>${esc(values.get("header"))}</p>` : ""}<table><thead><tr>${columns.map(column => `<th>${esc(column.replaceAll("_", " "))}</th>`).join("")}</tr></thead><tbody><tr>${columns.map(() => "<td>Sample value</td>").join("")}</tr></tbody></table><small>${esc(values.get("footer") || "Copyright and version appear in the final PDF")}</small></div>`;
    };
    formElement.addEventListener("input", updatePreview);
    formElement.addEventListener("change", updatePreview);
    updatePreview();
  }
  async function exportReport() {
    const entered = $("#report-ids").value.trim();
    const ids = entered ? entered.split(",").map(x => Number(x.trim())).filter(Number.isInteger) : state.selectedSampleIds;
    const response = await api("/api/reports/pdf", { method: "POST", body: JSON.stringify({ ids, template_id: $("#report-template").value || null }) });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a"); link.href = url; link.download = "workflow-report.pdf"; link.click();
    URL.revokeObjectURL(url); notify("Report downloaded");
  }
  async function duplicateTemplate(id) {
    const { items } = await api("/api/reports/templates");
    const source = items.find(template => template.id === Number(id));
    if (!source) throw new Error("Report template not found");
    const name = prompt("Name the duplicated report template:", `${source.name} copy`);
    if (!name) return;
    await post("/api/reports/templates", { name, config: source.config });
    notify("Report template duplicated");
    await render();
  }
  async function renderAudit() {
    const result = await api("/api/audit");
    $("#content").innerHTML = `<div class="section-head"><div><h2>Audit trail</h2><p>Searchable record of workflow actions and administrative changes.</p></div><div class="actions">${has("audit.manage") ? `<button class="button ghost" data-action="audit-toggle" data-enabled="${!result.audit_enabled}">${result.audit_enabled ? "Pause recording" : "Resume recording"}</button>` : ""}${has("audit.clear") ? `<button class="button danger" data-action="audit-clear">Clear audit trail</button>` : ""}</div></div>
      ${!result.audit_enabled ? `<div class="notice">Audit recording is paused. Existing records remain available.</div>` : ""}
      <div class="table-card"><div class="table-toolbar"><input id="audit-search" placeholder="Search all fields"><input id="audit-action" placeholder="Action"><input id="audit-entity" placeholder="Entity"><input id="audit-actor" placeholder="Actor"><input id="audit-from" type="date" title="From date"><input id="audit-to" type="date" title="To date"><button class="button ghost" data-action="audit-search">Search</button></div>
      <div class="table-wrap"><table><thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Entity</th><th>Details</th></tr></thead><tbody>${result.items.map(x => `<tr><td>${date(x.created_at)}</td><td>${esc(x.display_name || "System")}</td><td>${esc(x.action)}</td><td>${esc(x.entity)} ${esc(x.entity_id)}</td><td>${esc(JSON.stringify(x.details))}</td></tr>`).join("") || `<tr><td colspan="5" class="empty">No audit records found.</td></tr>`}</tbody></table></div></div>`;
  }
  async function renderRecycle() {
    const result = await api("/api/recycle-bin");
    $("#content").innerHTML = `<div class="section-head"><div><h2>Recycle bin</h2><p>Restore deleted samples or permanently remove them.</p></div></div><div class="table-card"><div class="table-wrap"><table><thead><tr><th>Product</th><th>Batch</th><th>Status</th><th>Deleted</th><th></th></tr></thead><tbody>${result.items.map(x => `<tr><td>${esc(x.product)}</td><td>${esc(x.batch)}</td><td>${esc(x.status)}</td><td>${date(x.deleted_at)}</td><td><button class="button ghost small" data-action="restore-sample" data-id="${x.id}">Restore</button> <button class="button danger small" data-action="purge-sample" data-id="${x.id}">Permanently delete</button></td></tr>`).join("") || `<tr><td colspan="5" class="empty">The recycle bin is empty.</td></tr>`}</tbody></table></div></div>`;
  }
  async function renderAdmin() {
    const tabs = [["users","Users"],["roles","Roles & permissions"],["workflow","Workflow"],["setup","Stages & fields"],["settings","Settings"],["backups","Data & backups"]];
    let panel = "";
    if (state.adminTab === "users") {
      const [users, roles] = await Promise.all([api("/api/admin/users"), api("/api/admin/roles")]);
      panel = `<div class="panel-title"><h3>User accounts</h3><button class="button primary small" data-action="user-add">＋ Add user</button></div><div class="table-wrap"><table><thead><tr><th>Username</th><th>Name</th><th>Role</th><th>Active</th><th>Actions</th></tr></thead><tbody>${users.items.map(u => `<tr><td>${esc(u.username)}</td><td>${esc(u.display_name)}</td><td><select data-user-role="${u.id}">${roles.items.map(r => `<option ${r.name === u.role ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></td><td>${u.active ? "Active" : "Disabled"}</td><td><button class="button ghost small" data-action="user-save" data-id="${u.id}">Save role</button><button class="button ghost small" data-action="user-permissions" data-id="${u.id}" data-overrides="${esc(JSON.stringify(u.overrides))}">Permissions</button><button class="button ghost small" data-action="user-reset" data-id="${u.id}">Reset password</button><button class="button danger small" data-action="user-lifecycle" data-id="${u.id}">Account lifecycle</button></td></tr>`).join("")}</tbody></table></div>`;
    } else if (state.adminTab === "roles") {
      const result = await api("/api/admin/roles");
      panel = `<div class="card-list">${result.items.map(r => `<div class="list-row"><div><b>${esc(r.name)}</b><small>${esc(r.permissions.join(", ")) || "No permissions"}</small></div><button class="button ghost small" data-action="role-edit" data-name="${esc(r.name)}" data-perms="${esc(JSON.stringify(r.permissions))}">Edit permissions</button></div>`).join("")}<button class="button ghost" data-action="role-add">＋ Create custom role</button></div>`;
    } else if (state.adminTab === "workflow") {
      const result = await api("/api/admin/workflow");
      panel = `<div class="panel-title"><h3>Workflow statuses</h3><button class="button primary small" data-action="status-add">＋ Add status</button></div><div class="table-wrap"><table><thead><tr><th>Status</th><th>Color</th><th>Order</th><th>Enabled</th><th></th></tr></thead><tbody>${result.items.map(s => `<tr><td>${esc(s.name)}</td><td><input type="color" value="${esc(s.color)}" data-color="${esc(s.name)}"></td><td><input type="number" value="${s.sort_order}" data-order="${esc(s.name)}" style="width:70px"></td><td><input type="checkbox" ${s.enabled ? "checked" : ""} data-enabled="${esc(s.name)}"></td><td><button class="button ghost small" data-action="status-save" data-name="${esc(s.name)}">Save</button></td></tr>`).join("")}</tbody></table></div>`;
    } else if (state.adminTab === "setup") {
      const { config } = await api("/api/admin/workflow/config");
      const editor = (name, label, value, hint) => `<label class="span-2">${label}<textarea name="${name}" rows="5" spellcheck="false">${esc(JSON.stringify(value, null, 2))}</textarea><small class="subtle">${hint}</small></label>`;
      panel = `<form id="workflow-config-form" class="form-grid">
        <div class="span-2"><h3>Registration fields and workflow actions</h3><p class="subtle">Use JSON arrays/objects. Changes are shared across users and sessions. Existing sample records are preserved.</p></div>
        ${editor("stages", "Stages", config.stages, 'Example: ["Finished product", "Bulk"]')}
        ${editor("sample_types", "Sample types", config.sample_types, 'Example: ["Initial", "Final"]')}
        ${editor("subtypes", "Type details by sample type", config.subtypes, 'Example: {"Initial": ["Line 1", "Line 2"]}')}
        ${editor("custom_columns", "Custom columns", config.custom_columns, 'Example: [{"key":"department","label":"Department","type":"text","required":false,"show_in_table":true}]. Types: text, number, date, select, checkbox.')}
        ${editor("transitions", "Workflow actions", config.transitions, 'Example: [{"from_status":"Pending","to_status":"Ongoing","label":"Start analysis","permission":"samples.status","requires_assignee":true}]. Use "*" for any source status.')}
        <div class="span-2"><button class="button primary">Save workflow setup</button></div>
      </form>`;
    } else if (state.adminTab === "settings") {
      const [result, appearance] = await Promise.all([api("/api/admin/settings"), api("/api/admin/appearance")]);
      panel = `<form id="settings-form" class="form-grid"><label>Application name<input name="app_name" value="${esc(result.settings.app_name)}"></label><label>Automatic backup period<input type="number" min="0" step="0.1" name="backup_period_value" value="${esc(result.settings.backup_period_value || 24)}"><select name="backup_period_unit"><option value="hours" ${result.settings.backup_period_unit === "hours" ? "selected" : ""}>Hours</option><option value="days" ${result.settings.backup_period_unit === "days" ? "selected" : ""}>Days</option><option value="weeks" ${result.settings.backup_period_unit === "weeks" ? "selected" : ""}>Weeks</option><option value="months" ${result.settings.backup_period_unit === "months" ? "selected" : ""}>Months (30 days)</option><option value="years" ${result.settings.backup_period_unit === "years" ? "selected" : ""}>Years (365 days)</option></select><small class="subtle">Use 0 to turn off automatic backups.</small></label><label>Backup retention count<input type="number" min="1" name="backup_retention" value="${esc(result.settings.backup_retention)}"></label><label>Chat enabled<select name="chat_enabled"><option value="true" ${result.settings.chat_enabled ? "selected" : ""}>Enabled</option><option value="false" ${!result.settings.chat_enabled ? "selected" : ""}>Disabled</option></select></label><div class="span-2"><button class="button primary">Save settings</button> <button type="button" class="button danger" data-action="factory-reset">Factory reset all app data</button></div></form>
        <hr><form id="appearance-form" class="form-grid"><div class="span-2"><h3>Workspace branding</h3><p class="subtle">Optional images apply to the sign-in screen and workspace. Logo: PNG/JPG; background: PNG/JPG/WEBP; maximum 8 MB each.</p></div>
        <label>Workspace logo<input name="logo" type="file" accept=".png,.jpg,.jpeg,image/png,image/jpeg"><small class="subtle">${appearance.logo_available ? "A logo is currently installed." : "No custom logo installed."}</small></label>
        <label>Sign-in background<input name="background" type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"><small class="subtle">${appearance.background_available ? "A background is currently installed." : "No custom background installed."}</small></label>
        <label class="check-option"><input name="remove_logo" type="checkbox" value="1">Remove logo</label><label class="check-option"><input name="remove_background" type="checkbox" value="1">Remove background</label>
        <div class="span-2"><button class="button primary">Save branding</button></div></form>`;
    } else {
      const result = await api("/api/admin/backups");
      panel = `<div class="panel-title"><h3>Backup archives</h3><div class="actions"><button class="button ghost" data-action="backup-upload">Restore archive</button><button class="button primary small" data-action="backup-create">＋ Backup now</button></div></div><div class="card-list">${result.items.map(b => `<div class="list-row"><div><b>${esc(b.name)}</b><small>${(b.size / 1024 / 1024).toFixed(1)} MB · ${date(b.modified)}</small></div><div class="table-actions"><button class="button ghost small" data-action="download" data-url="/api/admin/backups/${encodeURIComponent(b.name)}" data-name="${esc(b.name)}">Download</button><button class="button danger small" data-action="backup-delete" data-name="${esc(b.name)}">Delete</button></div></div>`).join("") || "<div class='empty'>No backups created yet.</div>"}</div>`;
    }
    $("#content").innerHTML = `<div class="section-head"><div><h2>Administration</h2><p>Manage access, workflow configuration and workspace data.</p></div></div><div class="table-toolbar">${tabs.map(([id,label]) => `<button class="button ${state.adminTab === id ? "primary" : "ghost"} small" data-action="admin-tab" data-tab="${id}">${label}</button>`).join("")}</div><div class="panel" style="margin-top:12px">${panel}</div>`;
    const workflowForm = $("#workflow-config-form");
    if (workflowForm) workflowForm.addEventListener("submit", async event => {
      event.preventDefault();
      try {
        const form = new FormData(workflowForm);
        const config = {};
        for (const key of ["stages", "sample_types", "subtypes", "custom_columns", "transitions"]) {
          try { config[key] = JSON.parse(form.get(key)); }
          catch { throw new Error(`${key.replaceAll("_", " ")} must be valid JSON`); }
        }
        await put("/api/admin/workflow/config", config);
        state.workflowConfig = config;
        notify("Workflow setup saved");
        await render();
      } catch (error) { notify(error.message, true); }
    });
  }
  async function renderHelp() {
    const about = await api("/api/about");
    $("#content").innerHTML = `<div class="section-head"><div><h2>Help &amp; about</h2><p>Quick guide to the workflow and system behavior.</p></div></div>
      <div class="help-grid">
        <div class="help-card"><h3>Registration</h3><p>Register individual batches or ascending ranges. Product, batch and date are required. Duplicate product, batch, stage and sample-type combinations are prevented.</p></div>
        <div class="help-card"><h3>Workflow</h3><p>Move samples from Registered through Received, Pending, Ongoing, Completed, Reviewed and Approved. OOS and Awaiting require a comment. Each step is recorded in sample history.</p></div>
        <div class="help-card"><h3>Files &amp; validation</h3><p>Attach Excel COAs and PDF sample charts to samples. Validation files are managed by product and support Excel, CSV and PDF documents.</p></div>
        <div class="help-card"><h3>Multiple sessions</h3><p>Each desktop launch is an independent local session. Sessions share the same database and refresh automatically while the app is running.</p></div>
        <div class="help-card"><h3>Data &amp; backup</h3><p>Your local database and uploaded files are stored separately from the executable. Use Administration → Data &amp; backups to create and restore archives.</p></div>
        <div class="help-card"><h3>About this application</h3><p><b>${esc(about.name)}</b><br>Version ${esc(about.version)}<br>${esc(about.copyright)}<br>${esc(about.license)}</p></div>
        <div class="help-card"><h3>Source and ownership</h3><p>This is proprietary software, not open source. The repository should remain private and repository access is managed through GitHub account permissions. Runtime integrity checks discourage casual file changes but cannot guarantee that a person with a copy cannot alter it.</p></div>
        <div class="help-card"><h3>Availability</h3><p>The app runs locally and does not require the internet. It is available only while the computer is on and the app is running; auto-refresh is for synchronizing open sessions, not cloud hosting.</p></div>
      </div>`;
  }
  function passwordModal(required = false) {
    state.passwordRequired = required;
    const content = `<div class="form-grid"><label class="span-2">Current password<input name="old_password" type="password" required></label><label class="span-2">New password (at least 10 characters)<input name="new_password" type="password" minlength="10" required></label></div>`;
    modal(required ? "Set a new administrator password" : "Change password", content, async form => {
      const result = await post("/api/password", Object.fromEntries(form.entries()));
      state.passwordRequired = false;
      if (result.signed_out) signOut(false);
    }, "Change password");
    if (required) $$("[data-action=close-modal]", $("#modal-root")).forEach(button => button.remove());
  }
  async function addUser() {
    const roles = await api("/api/admin/roles");
    modal("Create user account", `<div class="form-grid"><label>Username<input name="username" required minlength="3"></label><label>Display name<input name="display_name"></label><label>Temporary password<input name="password" type="password" minlength="10" required></label><label>Role<select name="role">${roles.items.map(r => `<option>${esc(r.name)}</option>`).join("")}</select></label></div>`, async form => {
      await post("/api/admin/users", Object.fromEntries(form.entries())); notify("User account created"); await render();
    }, "Create account");
  }
  async function manageUserLifecycle(id) {
    modal("User account lifecycle", `<p class="subtle">Deactivation preserves account history and can be reversed. Purge permanently removes the account and cannot be undone.</p><label>Action<select name="action"><option value="deactivate">Deactivate (preserve history)</option><option value="reactivate">Reactivate account</option><option value="purge">Purge account</option></select></label>`, async form => {
      const action = form.get("action");
      const purge = action === "purge";
      if (purge && !confirm("Permanently purge this account? This cannot be undone.")) throw new Error("Account purge was not confirmed");
      if (action === "reactivate") await patch(`/api/admin/users/${id}`, { active: true });
      else await api(`/api/admin/users/${id}`, { method: "DELETE", body: JSON.stringify({ purge }) });
      notify(purge ? "User account purged" : action === "reactivate" ? "User account reactivated" : "User account deactivated");
      await render();
    }, "Apply");
  }
  async function editUserPermissions(id, overrides) {
    const permissions = [
      "samples.view", "samples.create", "samples.edit", "samples.status", "samples.assign", "samples.delete",
      "files.view", "files.upload", "files.download", "files.delete",
      "validation.view", "validation.upload", "validation.download", "validation.replace", "validation.delete",
      "chat.use", "chat.general", "chat.private", "chat.moderate",
      "reports.view", "reports.export", "audit.view", "audit.manage", "audit.clear",
      "users.manage", "roles.manage", "workflow.manage", "settings.manage", "backup.manage",
    ];
    modal("Per-user permission overrides", `<p class="subtle">Leave an item at Role default to inherit the current role. Explicit Allow or Deny overrides that role.</p><div class="form-grid">${permissions.map(permission => `<label>${esc(permission)}<select name="${esc(permission)}"><option value="default">Role default</option><option value="allow" ${overrides[permission] === true ? "selected" : ""}>Allow</option><option value="deny" ${overrides[permission] === false ? "selected" : ""}>Deny</option></select></label>`).join("")}</div>`, async form => {
      const next = {};
      for (const [permission, value] of form.entries()) if (value !== "default") next[permission] = value === "allow";
      await patch(`/api/admin/users/${id}`, { overrides: next }); notify("User permissions updated"); await render();
    }, "Save overrides");
  }
  async function editRole(name, permissions) {
    modal(`Permissions · ${name}`, `<label>Permissions (one permission per line)<textarea name="permissions">${esc(permissions.join("\n"))}</textarea></label><p class="subtle">Use * for all permissions. Examples: samples.view, files.upload, validation.*</p>`, async form => {
      await put(`/api/admin/roles/${encodeURIComponent(name)}`, { permissions: form.get("permissions").split("\n").map(x => x.trim()).filter(Boolean) }); notify("Role permissions saved"); await render();
    });
  }
  function addRole() {
    modal("Create custom role", `<div class="form-grid"><label>Role name<input name="name" required></label><label class="span-2">Permissions<textarea name="permissions" placeholder="samples.view&#10;reports.view"></textarea></label></div>`, async form => {
      await post("/api/admin/roles", { name: form.get("name"), permissions: form.get("permissions").split("\n").map(x => x.trim()).filter(Boolean) }); notify("Role created"); await render();
    });
  }
  async function addStatus() {
    modal("Add workflow status", `<div class="form-grid"><label>Name<input name="name" required></label><label>Color<input name="color" type="color" value="#64748b"></label><label>Order<input name="sort_order" type="number" value="99"></label></div>`, async form => {
      await post("/api/admin/workflow", Object.fromEntries(form.entries())); notify("Workflow status added"); await render();
    });
  }
  async function handleAction(button) {
    const action = button.dataset.action;
    const id = button.dataset.id;
    if (action === "close-modal") closeModal();
    else if (action === "new-sample") await newSampleModal();
    else if (action === "detail-close") { state.detailSampleId = null; await renderSamples(); }
    else if (action === "detail-dock") {
      const currentDock = window.innerWidth <= 900 ? "bottom" : state.preferences.detail_dock;
      const result = await put("/api/preferences", { detail_dock: currentDock === "right" ? "bottom" : "right" });
      state.preferences = result.preferences;
      await renderSamples();
    }
    else if (action === "status") await statusModal(id);
    else if (action === "edit-sample") await editSampleModal(id);
    else if (action === "files") await fileModal(id);
    else if (action === "history") await historyModal(id);
    else if (action === "file-replace") await replaceSampleFile(id);
    else if (action === "file-delete") {
      if (confirm("Delete this sample attachment?")) { await api(`/api/files/${id}`, { method: "DELETE" }); await render(); }
    }
    else if (action === "preview-file") await previewFile(button.dataset.url, button.dataset.name, button.dataset.permission);
    else if (action === "download") await downloadFile(button.dataset.url, button.dataset.name);
    else if (action === "filter") {
      state.sampleFilters = Object.fromEntries([
        ["product", $("#filter-product").value], ["batch", $("#filter-batch").value],
        ["status", [...$("#filter-status").selectedOptions].map(option => option.value)],
        ["stage", $("#filter-stage").value], ["sample_type", $("#filter-type").value],
        ["from", $("#filter-from").value], ["to", $("#filter-to").value],
      ].filter(([, value]) => Array.isArray(value) ? value.length : value));
      state.samplePage = 1; await render();
    } else if (action === "clear-filters") { state.sampleFilters = {}; state.samplePage = 1; await render(); }
    else if (action === "sample-columns") await sampleColumnsModal();
    else if (action === "selection-clear") { state.selectedSampleIds = []; await render(); }
    else if (action === "page-first") { state.samplePage = 1; await render(); }
    else if (action === "page-prev") { state.samplePage = Math.max(1, state.samplePage - 1); await render(); }
    else if (action === "page-next") { state.samplePage++; await render(); }
    else if (action === "page-last") { state.samplePage = Number(button.dataset.pages) || 1; await render(); }
    else if (action === "select-all") $$(".row-select").forEach(input => {
      input.checked = button.checked;
      setSelected(input.value, input.checked);
    });
    else if (action === "bulk-status") await bulkAction("status");
    else if (action === "bulk-comment") await bulkAction("comment");
    else if (action === "bulk-assign") await bulkAction("assign");
    else if (action === "bulk-delete") await bulkAction("delete");
    else if (action === "validation-add") await validationAdd();
    else if (action === "validation-files") await validationFiles(id);
    else if (action === "validation-upload") await validationUpload(id);
    else if (action === "validation-rename") {
      const name = prompt("New product name:", button.dataset.name);
      if (name) { await patch(`/api/validation/products/${id}`, { name }); await render(); }
    } else if (action === "validation-delete") {
      if (confirm("Delete this product and all of its validation files?")) { await api(`/api/validation/products/${id}`, { method: "DELETE" }); await render(); }
    } else if (action === "validation-replace") await validationReplace(id);
    else if (action === "validation-file-delete") {
      if (confirm("Delete this validation file?")) { await api(`/api/validation/files/${id}`, { method: "DELETE" }); await render(); }
    } else if (action === "chat-room") { state.chatRoom = button.dataset.room; await render(); }
    else if (action === "chat-delete") {
      if (confirm("Delete this chat message?")) { await api(`/api/chat/messages/${id}`, { method: "DELETE" }); await renderChat(); }
    }
    else if (action === "report-export") await exportReport();
    else if (action === "template-new") await newTemplate();
    else if (action === "template-duplicate") await duplicateTemplate(id);
    else if (action === "audit-toggle") { await post("/api/admin/audit", { enabled: button.dataset.enabled === "true" }); await render(); }
    else if (action === "audit-clear") {
      const confirmation = prompt("Type CLEAR AUDIT TRAIL to permanently delete the audit and sample history:");
      if (confirmation === "CLEAR AUDIT TRAIL") {
        const password = prompt("Enter your administrator password:");
        await post("/api/admin/audit/clear", { confirmation, password }); notify("Audit trail cleared"); await render();
      }
    }     else if (action === "audit-search") await renderAuditSearch();
    else if (action === "validation-search") { state.validationSearch = $("#validation-search").value.trim(); await renderValidation(); }
    else if (action === "restore-sample") { await post(`/api/recycle-bin/${id}/restore`, {}); await render(); }
    else if (action === "purge-sample") {
      if (confirm("Permanently delete this sample? This cannot be undone.")) { await api(`/api/recycle-bin/${id}`, { method: "DELETE" }); await render(); }
    } else if (action === "admin-tab") { state.adminTab = button.dataset.tab; await render(); }
    else if (action === "user-add") await addUser();
    else if (action === "user-save") {
      const role = $(`[data-user-role="${id}"]`).value; await patch(`/api/admin/users/${id}`, { role }); notify("User role updated"); await render();
    } else if (action === "user-reset") {
      const password = prompt("Enter a temporary password of at least 10 characters:");
      if (password) { await patch(`/api/admin/users/${id}`, { password }); notify("Password reset; user must change it at next login"); await render(); }
    } else if (action === "user-permissions") {
      await editUserPermissions(id, JSON.parse(button.dataset.overrides || "{}"));
    } else if (action === "user-lifecycle") await manageUserLifecycle(id);
    else if (action === "role-edit") await editRole(button.dataset.name, JSON.parse(button.dataset.perms));
    else if (action === "role-add") addRole();
    else if (action === "status-add") await addStatus();
    else if (action === "status-save") {
      const name = button.dataset.name;
      await put(`/api/admin/workflow/${encodeURIComponent(name)}`, { color: $(`[data-color="${CSS.escape(name)}"]`).value, sort_order: $(`[data-order="${CSS.escape(name)}"]`).value, enabled: $(`[data-enabled="${CSS.escape(name)}"]`).checked });
      notify("Workflow status updated"); await render();
    } else if (action === "backup-create") {
      const result = await post("/api/admin/backups", {}); notify(`Backup created · ${(result.size / 1024 / 1024).toFixed(1)} MB`); await render();
    } else if (action === "backup-delete") {
      if (confirm(`Delete backup ${button.dataset.name}?`)) { await api(`/api/admin/backups/${encodeURIComponent(button.dataset.name)}`, { method: "DELETE" }); await render(); }
    } else if (action === "backup-upload") {
      modal("Restore backup archive", `<label>Backup ZIP<input name="file" type="file" accept=".zip" required></label><p class="subtle">Restoring replaces current data and signs out all open sessions.</p>`, async form => {
        if (!confirm("Restore this backup and replace current application data?")) return;
        const data = new FormData(); data.append("file", form.get("file"));
        await api("/api/admin/backups/restore", { method: "POST", body: data }); signOut(false);
      }, "Restore data");
    } else if (action === "factory-reset") {
      const confirmation = prompt("This permanently removes all samples, users, messages, uploaded files and backups. Type DELETE ALL DATA:");
      if (confirmation === "DELETE ALL DATA") {
        const password = prompt("Enter your administrator password:");
        if (password) {
          await post("/api/admin/factory-reset", { confirmation, password });
          notify("Application reset. Sign in as admin with the initial password.");
          signOut(false);
        }
      }
    }
  }
  async function renderAuditSearch() {
    const params = new URLSearchParams();
    for (const [key, selector] of [["q", "#audit-search"], ["action", "#audit-action"], ["entity", "#audit-entity"], ["actor", "#audit-actor"], ["from", "#audit-from"], ["to", "#audit-to"]]) {
      const value = $(selector)?.value;
      if (value) params.set(key, value);
    }
    const result = await api(`/api/audit?${params}`);
    const rows = result.items.map(x => `<tr><td>${date(x.created_at)}</td><td>${esc(x.display_name || "System")}</td><td>${esc(x.action)}</td><td>${esc(x.entity)} ${esc(x.entity_id)}</td><td>${esc(JSON.stringify(x.details))}</td></tr>`).join("");
    $(".table-wrap tbody").innerHTML = rows || "<tr><td colspan='5' class='empty'>No matching audit records.</td></tr>";
  }

  $("#login-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      const result = await api("/api/login", { method: "POST", body: JSON.stringify(Object.fromEntries(data.entries())) });
      state.token = result.token; sessionStorage.setItem("fpws-token", state.token);
      $("#login-error").textContent = "";
      await enterWorkspace();
    } catch (error) { $("#login-error").textContent = error.message; }
  });
  $("#navigation").addEventListener("click", async event => {
    const button = event.target.closest("[data-page]");
    if (!button) return;
    state.page = button.dataset.page;
    $$(".nav-item").forEach(item => item.classList.toggle("active", item === button));
    await render();
  });
  $("#modal-root").addEventListener("click", async event => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    try { await handleAction(button); } catch (error) { showError(error); }
  });
  $("#content").addEventListener("click", async event => {
    const detailRow = event.target.closest("tr[data-detail-id]");
    if (state.page === "samples" && detailRow && !event.target.closest("button,a,input,select,textarea")) {
      state.detailSampleId = Number(detailRow.dataset.detailId);
      try { await renderSamples(); } catch (error) { showError(error); }
      return;
    }
    const button = event.target.closest("[data-action]");
    if (!button) return;
    try { await handleAction(button); } catch (error) { showError(error); }
  });
  let dragSelecting = false;
  let detailResize = null;
  $("#content").addEventListener("pointerdown", event => {
    const splitter = event.target.closest(".detail-resizer");
    if (event.button === 0 && splitter) {
      event.preventDefault();
      detailResize = { dock: window.innerWidth <= 900 ? "bottom" : (state.preferences.detail_dock || "right"), pointerId: event.pointerId, size: Number(state.preferences.detail_size) || 360 };
      splitter.setPointerCapture(event.pointerId);
      return;
    }
    const row = event.target.closest("tr[data-sample]");
    if (event.button !== 0 || !row || event.target.closest("button,a,input,select,textarea")) return;
    dragSelecting = true;
    const checkbox = $(".row-select", row);
    if (checkbox) { checkbox.checked = true; setSelected(checkbox.value, true); }
  });
  $("#content").addEventListener("pointerover", event => {
    if (!dragSelecting) return;
    const row = event.target.closest("tr[data-sample]");
    const checkbox = row && $(".row-select", row);
    if (checkbox) { checkbox.checked = true; setSelected(checkbox.value, true); }
  });
  $("#content").addEventListener("pointermove", event => {
    if (!detailResize || event.pointerId !== detailResize.pointerId) return;
    const size = detailResize.dock === "right"
      ? Math.max(240, Math.min(800, window.innerWidth - event.clientX - 20))
      : Math.max(240, Math.min(800, window.innerHeight - event.clientY - 30));
    detailResize.size = size;
    $(".sample-workspace")?.style.setProperty("--detail-size", `${size}px`);
  });
  document.addEventListener("pointerup", async event => {
    dragSelecting = false;
    if (!detailResize || event.pointerId !== detailResize.pointerId) return;
    const size = Math.round(detailResize.size);
    detailResize = null;
    try {
      const result = await put("/api/preferences", { detail_size: size });
      state.preferences = result.preferences;
    } catch (error) { showError(error); }
  });
  $("#content").addEventListener("submit", async event => {
    if (event.target.id === "chat-form") {
      event.preventDefault();
      const body = new FormData(event.target).get("body");
      try { await post("/api/chat/messages", { body, recipient: state.chatRoom }); await renderChat(); }
      catch (error) { showError(error); }
    } else if (event.target.id === "settings-form") {
      event.preventDefault();
      try {
        const form = Object.fromEntries(new FormData(event.target).entries());
        form.chat_enabled = form.chat_enabled === "true";
        await put("/api/admin/settings", form);
        await applyBranding();
        notify("Settings saved"); await render();
      } catch (error) { showError(error); }
    } else if (event.target.id === "appearance-form") {
      event.preventDefault();
      try {
        await api("/api/admin/appearance", { method: "POST", body: new FormData(event.target) });
        await applyBranding();
        notify("Workspace branding saved"); await render();
      } catch (error) { showError(error); }
    }
  });
  $("#refresh").addEventListener("click", () => poll(true));
  $("#quick-add").addEventListener("click", () => newSampleModal().catch(showError));
  $("#user-avatar").addEventListener("click", profilePreferencesModal);
  $("#logout").addEventListener("click", () => signOut(true));
  document.addEventListener("click", event => {
    const pageButton = event.target.closest("button[data-page]");
    if (pageButton && !$("#navigation").contains(pageButton)) {
      state.page = pageButton.dataset.page;
      $$(".nav-item").forEach(item => item.classList.toggle("active", item.dataset.page === state.page));
      render().catch(showError);
    }
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && state.token) poll(true); });
  window.addEventListener("focus", () => { if (state.token) poll(true); });
  setInterval(() => { $("#clock").textContent = new Date().toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); }, 1000);
  applyBranding().catch(showError);
  if (state.token) enterWorkspace().catch(() => signOut(false));
})();
