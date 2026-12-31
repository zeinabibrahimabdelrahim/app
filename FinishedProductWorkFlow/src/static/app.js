'use strict';

/* =====================================================================
   Global state & helpers
===================================================================== */

const S = {
  token: sessionStorage.getItem('fpwf_token') || '',
  user: null,
  perms: new Set(),
  pub: { app_name: 'Finished Product Samples Work Flow', copyright: '\u00a9 Abdo', logo_url: '/api/branding/logo' },
  meta: null,
  view: 'samples',
  rows: [],
  statusCounts: {},
  total: 0,
  page: 1,
  pageSize: 100,
  totalPages: 1,
  selected: new Set(),
  lastClickId: null,
  filters: { q: '', date_from: '', date_to: '', statuses: [], stage: '', sample_type: '', assignee: '' },
  detailId: null,
  detail: null,
  sampleTick: null,
  permSig: null,
  lastChatId: null,
  unreadByConv: {},
  chatPeer: 'general',
  chatMessages: [],
  chatEnabled: true,
  pollBusy: false,
  auditPage: 1,
  usersCache: [],
  adminTab: 'users',
  reportTemplates: [],
  reportColumns: [],
  activeTemplateId: null,
  designerConfig: null,
  recycleRows: [],
  recycleSelected: new Set(),
  validationProducts: [],
  validationProductId: null,
  validationTotalFiles: 0,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(v) {
  return String(v === null || v === undefined ? '' : v).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function has(p) { return S.perms.has(p); }

function isAdminUser() { return !!(S.user && S.user.role_is_admin); }

function canUseChat() {
  return S.chatEnabled !== false && has('chat.use') && (has('chat.general') || has('chat.private'));
}

function hexToRgba(hex, alpha) {
  let h = String(hex || '#64748b').replace('#', '');
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  const n = parseInt(h, 16);
  if (isNaN(n)) return `rgba(100,116,139,${alpha})`;
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
}

function fmtBytes(n) {
  n = Number(n || 0);
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(2) + ' MB';
}

function truncate(s, n) {
  s = String(s || '');
  return s.length > n ? s.slice(0, n - 1) + '\u2026' : s;
}

function todayLocal() {
  const d = new Date();
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function timeLocal() {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (S.token) headers['Authorization'] = 'Bearer ' + S.token;
  let body = opts.body;
  if (opts.json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(opts.json);
  }
  const ctrl = (opts.timeoutMs && typeof AbortController === 'function') ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), opts.timeoutMs) : null;
  let res;
  try {
    try {
      res = await fetch(path, {
        method: opts.method || (body !== undefined ? 'POST' : 'GET'),
        headers,
        body,
        signal: ctrl ? ctrl.signal : undefined,
      });
    } catch (e) {
      if (e && e.name === 'AbortError') {
        throw new Error('The application server is taking too long to respond. Please try again.');
      }
      throw new Error('Cannot reach the application server. Please try again.');
    }
    if (res.status === 401 && S.token) {
      forceLogout('Your session has expired. Please sign in again.');
      throw new Error('Session expired');
    }
    const ct = res.headers.get('content-type') || '';
    if (!res.ok) {
      let msg = 'Request failed (' + res.status + ')';
      if (ct.includes('application/json')) {
        try { const j = await res.json(); if (j.error) msg = j.error; } catch (e) { /* ignore */ }
      }
      const err = new Error(msg);
      // The server answered (it is alive), possibly just busy: callers can tell this
      // apart from losing contact with the background service.
      err.httpStatus = res.status;
      throw err;
    }
    if (ct.includes('application/json')) return await res.json();
    return res;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function errText(e) {
  return (e && e.message) ? e.message : String(e);
}

/* ---------- toast ---------- */
function toast(msg, type = 'info', title = '', ms = 4200) {
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.innerHTML = (title ? `<span class="t-title">${esc(title)}</span>` : '') + esc(msg);
  const box = $('#toasts');
  if (!box) return el;
  box.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transition = 'opacity .25s';
    setTimeout(() => el.remove(), 260);
  }, ms);
  return el;
}

/* ---------- modals ---------- */
let modalStack = [];

function openModal({ title, body, footer, size = 'md', dismissible = true, onClose }) {
  const root = $('#modalRoot');
  const back = document.createElement('div');
  back.className = 'modal-backdrop';
  back.innerHTML = `<div class="modal ${size}" role="dialog" aria-modal="true">
      <div class="modal-head"><div class="m-title">${esc(title)}</div><button class="icon-btn m-close" title="Close" type="button">&#10005;</button></div>
      <div class="modal-body"></div>
      ${footer !== undefined ? `<div class="modal-foot">${footer || ''}</div>` : ''}
    </div>`;
  const bodyEl = back.querySelector('.modal-body');
  if (typeof body === 'string') bodyEl.innerHTML = body;
  else if (body instanceof Node) bodyEl.appendChild(body);
  root.appendChild(back);
  const m = {
    back, bodyEl, footerEl: back.querySelector('.modal-foot'),
    close() {
      back.remove();
      modalStack = modalStack.filter((x) => x !== back);
      if (onClose) { try { onClose(); } catch (e) { /* ignore */ } }
    },
  };
  back.querySelector('.m-close').onclick = () => m.close();
  if (dismissible) {
    back.addEventListener('mousedown', (e) => { if (e.target === back) m.close(); });
  }
  modalStack.push(back);
  m.bodyEl._modal = m;
  return m;
}

function closeTopModal() {
  if (modalStack.length) {
    const back = modalStack[modalStack.length - 1];
    const btn = back.querySelector('.m-close');
    if (btn) btn.click();
  }
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && modalStack.length) {
    e.stopPropagation();
    closeTopModal();
  }
});

function confirmDialog(title, messageHtml, okLabel = 'Confirm', danger = false) {
  return new Promise((resolve) => {
    let done = false;
    const m = openModal({
      title, size: 'sm',
      body: `<div class="modal-msg">${messageHtml}</div>`,
      footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
               <button class="btn ${danger ? 'danger solid' : 'primary'}" data-act="ok" type="button">${esc(okLabel)}</button>`,
      onClose: () => { if (!done) resolve(false); },
    });
    m.footerEl.querySelector('[data-act="cancel"]').onclick = () => { done = true; m.close(); resolve(false); };
    m.footerEl.querySelector('[data-act="ok"]').onclick = () => { done = true; m.close(); resolve(true); };
  });
}

function promptDialog(title, label, initial = '', { textarea = false, hint = '' } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const input = textarea
      ? `<textarea id="promptInput" rows="3" style="width:100%">${esc(initial)}</textarea>`
      : `<input id="promptInput" style="width:100%" value="${esc(initial)}">`;
    const m = openModal({
      title, size: 'sm',
      body: `<div class="field"><label>${esc(label)}</label>${input}${hint ? `<span class="hint">${esc(hint)}</span>` : ''}</div>`,
      footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
               <button class="btn primary" data-act="ok" type="button">OK</button>`,
      onClose: () => { if (!done) resolve(null); },
    });
    const inp = m.bodyEl.querySelector('#promptInput');
    setTimeout(() => { inp.focus(); inp.select && inp.select(); }, 30);
    m.footerEl.querySelector('[data-act="cancel"]').onclick = () => { done = true; m.close(); resolve(null); };
    m.footerEl.querySelector('[data-act="ok"]').onclick = () => { done = true; const v = inp.value; m.close(); resolve(v); };
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !textarea) { done = true; const v = inp.value; m.close(); resolve(v); }
    });
  });
}

/* ---------- native save / blobs ---------- */
function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(fr.result);
    fr.onerror = () => reject(new Error('Could not read file'));
    fr.readAsDataURL(blob);
  });
}

async function saveBlob(blob, filename) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.save_file) {
    try {
      const b64 = await blobToBase64(blob);
      const r = await window.pywebview.api.save_file(filename, b64);
      if (r && r.saved) { toast('Saved to: ' + r.path, 'success', 'File saved', 6000); return true; }
      if (r && r.error) { toast('Save failed: ' + r.error, 'error'); return false; }
      return false;
    } catch (e) {
      toast('Save failed: ' + errText(e), 'error');
      return false;
    }
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 800);
  return true;
}

async function downloadProtected(url, filename) {
  try {
    const res = await api(url);
    const blob = await res.blob();
    await saveBlob(blob, filename);
  } catch (e) {
    toast(errText(e), 'error');
  }
}

/* ---------- branding / auth ---------- */
function applyBranding() {
  const p = S.pub || {};
  const name = p.app_name || 'Finished Product Samples Work Flow';
  document.title = name;
  $('#loginAppName').textContent = name;
  $('#appName').textContent = name;
  $('#loginCopyright').textContent = p.copyright || '\u00a9 Abdo';
  const loginVer = $('#loginVersion');
  if (loginVer) loginVer.textContent = p.version ? ('Version ' + p.version) : '';
  const appCopy = $('#appCopyright');
  if (appCopy) appCopy.textContent = p.copyright || '\u00a9 Abdo';
  $('#loginLogo').src = p.logo_url || '/api/branding/logo';
  $('#appLogo').src = p.logo_url || '/api/branding/logo';
  const bg = $('#bg-layer');
  const login = $('#loginScreen');
  if (p.background_url) {
    bg.style.backgroundImage = `url("${p.background_url}")`;
    bg.classList.add('has-image');
    login.style.backgroundImage = `linear-gradient(rgba(15,23,42,.62), rgba(15,23,42,.62)), url("${p.background_url}")`;
  } else {
    bg.style.backgroundImage = '';
    bg.classList.remove('has-image');
    login.style.backgroundImage = '';
  }
}

async function refreshBranding() {
  try {
    S.pub = await (await fetch('/api/public/config')).json();
    applyBranding();
  } catch (e) { /* ignore */ }
}

function setUser(user) {
  S.user = user;
  S.perms = new Set(user.permissions || []);
  S.chatEnabled = user.chat_enabled !== false;
}

function renderUserChip() {
  const u = S.user;
  if (!u) return;
  const av = $('#userAvatar');
  if (u.avatar_url) {
    av.style.backgroundImage = `url("${u.avatar_url}")`;
    av.textContent = '';
  } else {
    av.style.backgroundImage = '';
    av.style.background = u.avatar_color || '#2563eb';
    av.textContent = (u.full_name || u.username || '?').trim().charAt(0).toUpperCase();
  }
  $('#userName').textContent = u.full_name || u.username;
  $('#userRole').textContent = u.role_name || '';
  const chip = $('#userChip');
  if (chip) chip.title = 'Signed in user: ' + (u.full_name || u.username) + (u.role_name ? ' (' + u.role_name + ')' : '');
}

function showLogin() {
  $('#appShell').classList.add('hidden');
  $('#loginScreen').classList.remove('hidden');
  setTimeout(() => { const el = $('#loginUser'); if (el) el.focus(); }, 60);
}

const LOGIN_MSG_KEY = 'fpwf_login_msg';

function clearSession() {
  S.token = '';
  S.user = null;
  S.perms = new Set();
  stopPolling();
  try { sessionStorage.removeItem('fpwf_token'); } catch (e) { /* ignore */ }
}

// Signing out (or an expired session) reloads the page so nothing from the
// previous user survives: permission-gated buttons, open panels, filters, caches.
function forceLogout(message) {
  const wasSignedIn = !!S.token;
  clearSession();
  try {
    sessionStorage.removeItem('fpwf_token');
    if (wasSignedIn && message) sessionStorage.setItem(LOGIN_MSG_KEY, message);
  } catch (e) { /* ignore */ }
  if (!wasSignedIn) {
    showLogin();
    if (message) $('#loginError').textContent = message;
    return;
  }
  window.location.reload();
}

function showStoredLoginMessage() {
  try {
    const msg = sessionStorage.getItem(LOGIN_MSG_KEY);
    if (!msg) return;
    sessionStorage.removeItem(LOGIN_MSG_KEY);
    const el = $('#loginError');
    if (el) el.textContent = msg;
  } catch (e) { /* ignore */ }
}

async function doLogin(e) {
  e.preventDefault();
  const btn = $('#loginBtn');
  btn.disabled = true;
  $('#loginError').textContent = '';
  let signedIn = false;
  try {
    const res = await fetch('/api/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: $('#loginUser').value.trim(), password: $('#loginPass').value }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Sign in failed');
    S.token = data.token;
    sessionStorage.setItem('fpwf_token', S.token);
    setUser(data.user);
    $('#loginPass').value = '';
    signedIn = true;
    await enterApp();
  } catch (err) {
    if (signedIn) {
      // login succeeded but loading the workspace failed: go back to a clean login screen
      clearSession();
      $$('.modal-backdrop').forEach((b) => b.remove());
      modalStack = [];
      showLogin();
    }
    $('#loginError').textContent = errText(err);
  } finally {
    btn.disabled = false;
  }
}

async function doLogout() {
  try {
    await fetch('/api/logout', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + S.token },
      body: JSON.stringify({}),
    });
  } catch (e) { /* ignore */ }
  clearSession();
  try { sessionStorage.removeItem(LOGIN_MSG_KEY); } catch (e) { /* ignore */ }
  window.location.reload();
}

async function enterApp() {
  $('#loginScreen').classList.add('hidden');
  $('#appShell').classList.remove('hidden');
  renderUserChip();
  renderNav();
  await loadMeta();
  initSamplesView();
  await refreshSamples();
  startPolling();
  switchView('samples');
}

/* ---------- metadata ---------- */
async function loadMeta() {
  S.meta = await api('/api/meta');
  const activeStatuses = S.meta.statuses.filter((s) => s.active);
  // filter selects
  const fStage = $('#fStage');
  fStage.innerHTML = '<option value="">All stages</option>' + S.meta.stages.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}${s.active ? '' : ' (disabled)'}</option>`).join('');
  const fType = $('#fType');
  fType.innerHTML = '<option value="">All types</option>' + S.meta.types.map((t) => `<option value="${esc(t.name)}">${esc(t.name)}${t.active ? '' : ' (disabled)'}</option>`).join('');
  const fAss = $('#fAssignee');
  fAss.innerHTML = '<option value="">All analysts</option><option value="me">Assigned to me</option><option value="unassigned">Unassigned</option>' +
    S.meta.users.map((u) => `<option value="${u.id}">${esc(u.full_name || u.username)}</option>`).join('');
  fStage.value = S.filters.stage;
  fType.value = S.filters.sample_type;
  fAss.value = S.filters.assignee;
  renderStatusChips();
}

function statusByKey(key) {
  return (S.meta && S.meta.statuses || []).find((s) => s.key === key) || { key, name: key, color: '#64748b' };
}

function userById(id) {
  return (S.meta && S.meta.users || []).find((u) => u.id === id);
}

function userDisplayName(id) {
  const u = userById(id);
  return u ? (u.full_name || u.username) : '';
}

function badgeHtml(name, color) {
  return `<span class="badge" style="color:${esc(color)};background:${hexToRgba(color, .13)};border-color:${hexToRgba(color, .42)}"><span class="dot" style="background:${esc(color)}"></span>${esc(name)}</span>`;
}

/* ---------- navigation ---------- */
const NAV_ITEMS = [
  { id: 'samples', label: 'Samples', icon: '\uD83E\uDDEA', show: () => true },
  { id: 'chat', label: 'Chat', icon: '\uD83D\uDCAC', show: () => canUseChat() || isAdminUser(), badge: true },
  { id: 'validation', label: 'Excel Validation', icon: '\uD83D\uDCC4', show: () => has('validation.view') },
  { id: 'recycle', label: 'Recycle Bin', icon: '\uD83D\uDDD1', show: () => has('samples.restore') || has('samples.purge') || has('samples.delete') },
  { id: 'audit', label: 'Audit Trail', icon: '\uD83D\uDCDC', show: () => has('audit.view') },
  { id: 'reports', label: 'Reports', icon: '\uD83D\uDCCA', show: () => has('report.export') || has('report.designer') },
  { id: 'admin', label: 'Admin', icon: '\u2699', show: () => (S.user.permissions || []).some((p) => p.indexOf('admin.') === 0) },
  { id: 'help', label: 'Help', icon: '\u2753', show: () => true },
];

function renderNav() {
  const nav = $('#navTabs');
  nav.innerHTML = NAV_ITEMS.filter((n) => n.show()).map((n) =>
    `<button class="tab ${n.id === S.view ? 'active' : ''}" data-view="${n.id}" type="button">${n.icon} ${esc(n.label)}${n.badge ? ' <span class="badge zero" id="chatBadge">0</span>' : ''}</button>`
  ).join('');
  $$('.tab', nav).forEach((b) => { b.onclick = () => switchView(b.dataset.view); });
  updateChatBadgeDom();
}

const VIEW_INIT = {};

function switchView(id) {
  S.view = id;
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === 'view-' + id));
  $$('#navTabs .tab').forEach((b) => b.classList.toggle('active', b.dataset.view === id));
  if (id === 'samples') { refreshSamples(); if (S.detailId) openDetail(S.detailId, true); }
  else if (id === 'chat') { if (typeof renderChatView === 'function') renderChatView(); }
  else if (id === 'validation') { if (typeof initValidationView === 'function') initValidationView(); }
  else if (id === 'recycle') { if (typeof loadRecycle === 'function') loadRecycle(); }
  else if (id === 'audit') { if (typeof loadAudit === 'function') loadAudit(S.auditPage || 1); }
  else if (id === 'reports') { if (typeof initReportsView === 'function') initReportsView(); }
  else if (id === 'admin') { if (typeof renderAdmin === 'function') renderAdmin(S.adminTab); }
  else if (id === 'help') { if (typeof renderHelp === 'function') renderHelp(); }
}

/* ---------- live polling ---------- */
let pollTimer = null;
let pollFails = 0;
let liveWakeBound = false;
let lastServiceResponseAt = 0;
let lastPollReloadAt = 0;

const POLL_TIMEOUT_MS = 12000;       // a poll may take this long before it counts as failed
const HEALTH_TIMEOUT_MS = 2000;
const POLL_OFFLINE_FAILS = 3;        // consecutive failures to reach both the poll and service health
const POLL_RELOAD_AFTER_MS = 35000;  // no service contact for this long: reload quietly (stays signed in)
const POLL_RELOAD_COOLDOWN_MS = 60000;

function startPolling() {
  stopPolling();
  pollFails = 0;
  lastServiceResponseAt = Date.now();
  try { lastPollReloadAt = Number(sessionStorage.getItem('fpwf_poll_reload') || 0) || 0; } catch (e) { lastPollReloadAt = 0; }
  if (!liveWakeBound) {
    liveWakeBound = true;
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && S.token) schedulePoll(0);
    });
    // Switching back to a window shows the latest data from the other windows at once.
    window.addEventListener('focus', () => {
      if (S.token) schedulePoll(0);
    });
  }
  schedulePoll(3000);
}

function stopPolling() {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
}

function schedulePoll(delay) {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  if (!S.token) return;
  pollTimer = setTimeout(pollOnce, delay);
}

function setLive(state) {
  const pill = $('#livePill');
  if (!pill) return;
  const status = state === true ? 'live' : (state === false ? 'offline' : state);
  pill.classList.toggle('offline', status === 'offline');
  pill.classList.toggle('busy', status === 'busy');
  const txt = $('#liveText');
  if (txt) txt.textContent = status === 'busy' ? 'Retrying' : (status === 'live' ? 'Live' : 'Offline');
  pill.title = status === 'busy'
    ? 'The service is reachable; data refresh is retrying.'
    : (status === 'live' ? 'Live auto-refresh of samples, history and chat' : 'The service cannot be reached; reconnecting automatically.');
}

async function serviceResponds() {
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), HEALTH_TIMEOUT_MS) : null;
  try {
    await fetch('/api/health', { cache: 'no-store', signal: ctrl ? ctrl.signal : undefined });
    return true;
  } catch (e) {
    return false;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function pollOnce() {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  if (!S.token) return;
  if (S.pollBusy) { schedulePoll(1000); return; }
  S.pollBusy = true;
  try {
    const q = S.lastChatId === null ? -1 : S.lastChatId;
    let r;
    try {
      // A hung request must never freeze the poll loop, so every poll has a hard timeout.
      r = await api('/api/poll?after_chat_id=' + q, { timeoutMs: POLL_TIMEOUT_MS });
    } catch (e) {
      if (S.token) {
        const reachable = !!e.httpStatus || await serviceResponds();
        if (reachable) {
          pollFails = 0;
          lastServiceResponseAt = Date.now();
          setLive('busy');
          schedulePoll(3000);
          return;
        }
        pollFails += 1;
        // A failed data poll only shows Offline if the independent service health check
        // also fails, so a busy database is not mistaken for a dead local service.
        if (pollFails >= POLL_OFFLINE_FAILS) setLive(false);
        if (Date.now() - lastServiceResponseAt >= POLL_RELOAD_AFTER_MS && Date.now() - lastPollReloadAt >= POLL_RELOAD_COOLDOWN_MS) {
          // Only sustained loss of contact with the service triggers a quiet self-reload.
          lastPollReloadAt = Date.now();
          try { sessionStorage.setItem('fpwf_poll_reload', String(lastPollReloadAt)); } catch (e2) { /* ignore */ }
          // The window reloads itself to rebuild its connection; the sign-in is kept.
          S.pollBusy = false;
          location.reload();
          return;
        }
        schedulePoll(pollFails >= POLL_OFFLINE_FAILS ? 2500 : (pollFails === 1 ? 700 : 1200));
      }
      return;
    }
    pollFails = 0;
    lastServiceResponseAt = Date.now();
    setLive(true);
    try {
      applyPollPayload(r);
    } catch (e) {
      // A rendering problem in one panel must not mark the connection as offline.
      if (window.console && console.error) console.error(e);
    }
    schedulePoll(3000);
  } finally {
    S.pollBusy = false;
  }
}

function applyPollPayload(r) {
  if (r.perm_sig) {
    if (S.permSig === null) S.permSig = r.perm_sig;
    else if (r.perm_sig !== S.permSig) { S.permSig = r.perm_sig; refreshMeQuiet(); }
  }
  if (r.chat_enabled !== undefined && (r.chat_enabled !== false) !== S.chatEnabled) {
    const was = S.chatEnabled;
    S.chatEnabled = r.chat_enabled !== false;
    if (typeof onChatEnabledChange === 'function') onChatEnabledChange(was);
  }
  if (S.lastChatId === null) {
    S.lastChatId = r.chat_max_id;
    if (S.sampleTick === null) S.sampleTick = r.tick;
  } else {
    if (r.incoming && r.incoming.length) {
      for (const msg of r.incoming) {
        const open = S.view === 'chat' && S.chatPeer === msg.peer && !document.hidden;
        if (!open) {
          const preview = truncate(msg.body, 120);
          const t = toast(`${msg.sender_name}: ${preview}`, 'chat', msg.peer === 'general' ? 'New message in General' : 'New private message', 6500);
          t.onclick = () => { S.chatPeer = msg.peer; switchView('chat'); t.remove(); };
        }
      }
    }
    S.lastChatId = r.chat_max_id;
    if (S.view === 'chat' && r.incoming && r.incoming.length && typeof pollChatMessages === 'function') pollChatMessages();
    if (r.tick !== S.sampleTick) {
      S.sampleTick = r.tick;
      refreshMetaQuiet();
      if (S.view === 'samples') {
        if (!modalStack.length) {
          loadSamples(true);
          if (S.detailId) openDetail(S.detailId, true);
        }
      } else if (S.view === 'validation' && typeof loadValidation === 'function' && !modalStack.length) loadValidation(true);
      else if (S.view === 'recycle' && typeof loadRecycle === 'function') loadRecycle(true);
      else if (S.view === 'audit' && typeof loadAudit === 'function') loadAudit(S.auditPage || 1, true);
      else if (S.view === 'chat' && typeof pollChatMessages === 'function') pollChatMessages();
      if (S.view === 'reports' && typeof refreshTemplatesQuiet === 'function') refreshTemplatesQuiet();
    }
  }
  S.unreadByConv = r.unread_by_conv || {};
  updateChatBadgeDom(r.unread_total || 0);
  if (typeof updateConvBadges === 'function') updateConvBadges();
}

// Pull statuses, stages, users and workflow actions changed in another window.
function refreshMetaQuiet() {
  if (modalStack.length || S.view === 'admin' || S.view === 'reports') return;
  loadMeta().catch(() => {});
}

// The signed-in account or its role/permissions were changed in another window.
async function refreshMeQuiet() {
  try {
    const r = await api('/api/me');
    setUser(r.user);
    renderUserChip();
    renderNav();
    if (S.view === 'chat' && !canUseChat() && !isAdminUser()) switchView('samples');
    else if (S.view === 'validation' && !has('validation.view')) switchView('samples');
    else if (S.view === 'admin' && !(S.user.permissions || []).some((p) => p.indexOf('admin.') === 0)) switchView('samples');
    else if (S.view === 'recycle' && !(has('samples.restore') || has('samples.purge') || has('samples.delete'))) switchView('samples');
    else if (S.view === 'audit' && !has('audit.view')) switchView('samples');
    else if (S.view === 'reports' && !(has('report.export') || has('report.designer'))) switchView('samples');
    else if (S.view === 'samples') renderSampleTable();
  } catch (e) { /* keep the current screen; the next poll retries */ }
}

function updateChatBadgeDom(total) {
  const b = $('#chatBadge');
  if (!b) return;
  const n = total === undefined ? Object.values(S.unreadByConv).reduce((a, c) => a + (c || 0), 0) : total;
  b.textContent = n > 99 ? '99+' : String(n);
  b.classList.toggle('zero', !n);
}

/* =====================================================================
   SAMPLES VIEW
===================================================================== */

const BUILTIN_COLS = [
  { key: 'id', label: '#', cls: 'muted' },
  { key: 'product_name', label: 'Product Name', cls: 'prod-cell' },
  { key: 'batch_no', label: 'Batch No', cls: 'batch-cell' },
  { key: 'received_date', label: 'Date' },
  { key: 'received_time', label: 'Time' },
  { key: 'stage', label: 'Stage' },
  { key: 'sample_type', label: 'Sample Type' },
  { key: 'subtype', label: 'Type Detail' },
  { key: 'status', label: 'Status' },
  { key: 'assignee_name', label: 'Analyst' },
  { key: 'coa_count', label: 'COA' },
  { key: 'chart_count', label: 'Charts' },
  { key: 'comment', label: 'Comment' },
  { key: 'reviewed_by_name', label: 'Reviewed By' },
  { key: 'approved_by_name', label: 'Approved By' },
  { key: 'created_by_name', label: 'Registered By' },
  { key: 'created_at', label: 'Registered At' },
  { key: 'updated_at', label: 'Updated At' },
];
const DEFAULT_COLS = ['id', 'product_name', 'batch_no', 'received_date', 'received_time', 'stage', 'sample_type', 'subtype', 'status', 'assignee_name', 'coa_count', 'chart_count', 'comment', 'updated_at'];

const EDIT_PERM = {
  product_name: 'samples.edit.product_name', batch_no: 'samples.edit.batch_no',
  received_date: 'samples.edit.datetime', received_time: 'samples.edit.datetime',
  stage: 'samples.edit.stage', sample_type: 'samples.edit.sample_type', subtype: 'samples.edit.subtype',
  comment: 'samples.edit.comment', custom: 'samples.edit.custom_fields', assignee_id: 'samples.edit.assignee',
};

let colPrefs = null;
let layout = null;

function loadPrefs() {
  try { colPrefs = JSON.parse(localStorage.getItem('fpwf_cols') || 'null'); } catch (e) { colPrefs = null; }
  try { layout = JSON.parse(localStorage.getItem('fpwf_layout') || 'null'); } catch (e) { layout = null; }
  if (!layout || typeof layout !== 'object') layout = { dock: 'right', width: 430, height: 320, collapsed: false };
}

function saveLayout() {
  localStorage.setItem('fpwf_layout', JSON.stringify(layout));
  applyLayout();
}

function effectiveDock() {
  if (layout.dock === 'bottom') return 'bottom';
  return window.innerWidth <= 900 ? 'bottom' : 'right';
}

function applyLayout() {
  const el = $('#samplesLayout');
  if (!el) return;
  const dock = effectiveDock();
  el.classList.toggle('dock-right', dock === 'right');
  el.classList.toggle('dock-bottom', dock === 'bottom');
  el.classList.toggle('collapsed', !!layout.collapsed);
  el.style.setProperty('--detail-w', (layout.width || 430) + 'px');
  el.style.setProperty('--detail-h', (layout.height || 320) + 'px');
  const r = $('#reopenDetail');
  if (r) r.classList.toggle('hidden', !layout.collapsed);
}

function getVisibleCols() {
  const custom = (S.meta && S.meta.custom_columns || []).map((c) => ({ key: 'custom:' + c.key, label: c.label, custom: true }));
  const all = BUILTIN_COLS.concat(custom);
  if (colPrefs === null) {
    const vis = new Set(DEFAULT_COLS);
    custom.forEach((c) => {
      const def = S.meta.custom_columns.find((x) => 'custom:' + x.key === c.key);
      if (def && def.show_in_table) vis.add(c.key);
    });
    return all.filter((c) => vis.has(c.key));
  }
  // when the user has explicit preferences only those keys are shown
  const explicit = new Set(colPrefs);
  const out = all.filter((c) => explicit.has(c.key));
  return out.length ? out : all.filter((c) => DEFAULT_COLS.includes(c.key));
}

function cellHtml(col, r) {
  const key = col.key;
  if (key === 'id') return `<span class="muted">#${r.id}</span>`;
  if (key === 'status') return badgeHtml(r.status_name || r.status_key, r.status_color || '#64748b');
  if (key === 'coa_count') {
    return r.coa_count > 0
      ? `<button class="file-chip coa" data-files="coa" title="View COA files">XLS ${r.coa_count}</button>`
      : '<span class="muted">\u2014</span>';
  }
  if (key === 'chart_count') {
    return r.chart_count > 0
      ? `<button class="file-chip chart" data-files="chart" title="View Sample Chart files">PDF ${r.chart_count}</button>`
      : '<span class="muted">\u2014</span>';
  }
  if (key === 'comment') {
    const c = r.comment || '';
    return c ? `<span title="${esc(c)}">${esc(truncate(c, 38))}</span>` : '<span class="muted">\u2014</span>';
  }
  if (key.indexOf('custom:') === 0) {
    const v = (r.custom || {})[key.slice(7)] || '';
    return v ? esc(v) : '<span class="muted">\u2014</span>';
  }
  let v = r[key];
  if (v === null || v === undefined || v === '') return '<span class="muted">\u2014</span>';
  if (key === 'assignee_name') return esc(r.assignee_name || r.assignee_username || '');
  return esc(v);
}

/* ---------- status chips (legend + multi-status filter) ---------- */
function renderStatusChips() {
  const box = $('#statusFilter');
  if (!box) return;
  const statuses = (S.meta && S.meta.statuses || []).filter((s) => s.active);
  const counts = S.statusCounts || {};
  let html = `<span class="status-chip all-chip ${S.filters.statuses.length === 0 ? 'on' : ''}" data-status="">All statuses</span>`;
  for (const st of statuses) {
    const on = S.filters.statuses.includes(st.key);
    const c = st.color || '#64748b';
    html += `<span class="status-chip ${on ? 'on' : ''}" data-status="${esc(st.key)}" style="--c:${esc(c)};--c-bg:${hexToRgba(c, .12)};--c-text:${esc(c)};--c-ring:${hexToRgba(c, .22)}" title="Click to filter by ${esc(st.name)} (you can select several)">
      <span class="dot" style="background:${esc(c)}"></span>${esc(st.name)}<span class="cnt">${counts[st.key] || 0}</span></span>`;
  }
  box.innerHTML = html;
  $$('.status-chip', box).forEach((chip) => {
    chip.onclick = () => {
      const key = chip.dataset.status;
      if (!key) S.filters.statuses = [];
      else if (S.filters.statuses.includes(key)) S.filters.statuses = S.filters.statuses.filter((k) => k !== key);
      else S.filters.statuses = S.filters.statuses.concat([key]);
      renderStatusChips();
      reloadFirstPage();
    };
  });
}

function filtersToQuery() {
  const p = new URLSearchParams();
  if (S.filters.q) p.set('q', S.filters.q);
  if (S.filters.date_from) p.set('date_from', S.filters.date_from);
  if (S.filters.date_to) p.set('date_to', S.filters.date_to);
  if (S.filters.statuses.length) p.set('statuses', S.filters.statuses.join(','));
  if (S.filters.stage) p.set('stage', S.filters.stage);
  if (S.filters.sample_type) p.set('sample_type', S.filters.sample_type);
  if (S.filters.assignee) p.set('assignee', S.filters.assignee);
  p.set('page', String(S.page || 1));
  p.set('page_size', String(S.pageSize || 100));
  return p.toString();
}

let loadSeq = 0;

async function loadSamples(silent) {
  const seq = ++loadSeq;
  try {
    const r = await api('/api/samples?' + filtersToQuery());
    if (seq !== loadSeq) return;
    S.rows = r.rows || [];
    S.statusCounts = r.status_counts || {};
    S.total = r.total || 0;
    S.totalPages = r.total_pages || 1;
    S.page = r.page || 1;
    if (!S.rows.length && S.total > 0 && S.page > 1) {
      S.page = S.totalPages;
      return loadSamples(silent);
    }
    const ids = new Set(S.rows.map((x) => x.id));
    S.selected = new Set([...S.selected].filter((id) => ids.has(id)));
    renderStatusChips();
    renderSampleTable();
    const lu = $('#lastUpdated');
    if (lu) lu.textContent = 'Updated ' + new Date().toLocaleTimeString() + ' \u00B7 auto-refreshes live';
  } catch (e) {
    if (!silent) toast(errText(e), 'error');
  }
}

function reloadFirstPage() { S.page = 1; return loadSamples(); }

function gotoPage(n) {
  const tp = Math.max(1, S.totalPages || 1);
  const target = Math.min(Math.max(1, n), tp);
  if (target === S.page) return;
  S.page = target;
  loadSamples();
}

function refreshSamples() { return loadSamples(true); }

function renderSampleTable() {
  const table = $('#sampleTable');
  if (!table) return;
  const cols = getVisibleCols();
  const savedScroll = $('#tableScroll') ? $('#tableScroll').scrollTop : 0;
  const head = table.querySelector('thead');
  const body = table.querySelector('tbody');
  head.innerHTML = `<tr><th class="sel-cell"><input type="checkbox" id="selAll" title="Select / deselect all rows"></th>${
    cols.map((c) => `<th>${esc(c.label)}</th>`).join('')}</tr>`;
  body.innerHTML = S.rows.map((r) => {
    const sel = S.selected.has(r.id);
    const active = r.id === S.detailId;
    const color = r.status_color || '#64748b';
    return `<tr class="sample-row ${sel ? 'selected-row' : ''} ${active ? 'active-row' : ''}" data-id="${r.id}" style="--st:${esc(color)}">` +
      `<td class="sel-cell"><input type="checkbox" class="row-check" ${sel ? 'checked' : ''} tabindex="-1"></td>` +
      cols.map((c) => `<td class="${c.cls || ''}">${cellHtml(c, r)}</td>`).join('') + '</tr>';
  }).join('');
  $('#tableEmpty').classList.toggle('hidden', S.rows.length > 0);
  $('#tableScroll').scrollTop = savedScroll;
  const all = $('#selAll');
  if (all) {
    all.checked = S.rows.length > 0 && S.rows.every((r) => S.selected.has(r.id));
    all.indeterminate = !all.checked && S.rows.some((r) => S.selected.has(r.id));
  }
  updateSelectionUi();
}

function updateSelectionUi() {
  const n = S.selected.size;
  const sc = $('#selCount');
  if (sc) {
    sc.textContent = n + ' selected';
    sc.classList.toggle('has', n > 0);
  }
  $$('#bulkGroup [data-bulk]').forEach((b) => {
    const needs = b.dataset.bulkPerm;
    b.disabled = n === 0 || (!!needs && !has(needs));
  });
  $$('#sampleTable tbody tr.sample-row').forEach((tr) => {
    const on = S.selected.has(+tr.dataset.id);
    tr.classList.toggle('selected-row', on);
    const chk = tr.querySelector('.row-check');
    if (chk) chk.checked = on;
  });
  const info = $('#tableInfo');
  if (info) info.textContent = `Showing ${S.rows.length} of ${S.total || S.rows.length} sample(s)` + (n ? ` \u00B7 ${n} selected` : '');
  renderSamplesPager();
}

function renderSamplesPager() {
  const tp = Math.max(1, S.totalPages || 1);
  const pg = Math.min(Math.max(1, S.page || 1), tp);
  const info = $('#pgInfo');
  if (info) info.textContent = `Page ${pg} of ${tp}`;
  const first = $('#pgFirst');
  const prev = $('#pgPrev');
  const next = $('#pgNext');
  const last = $('#pgLast');
  if (first) first.disabled = pg <= 1;
  if (prev) prev.disabled = pg <= 1;
  if (next) next.disabled = pg >= tp;
  if (last) last.disabled = pg >= tp;
  const pager = $('#samplesPager');
  if (pager) pager.classList.toggle('hidden', tp <= 1 && !(S.total > S.pageSize));
}

function setSelected(id, on) {
  if (on) S.selected.add(id); else S.selected.delete(id);
  const tr = $(`#sampleTable tr.sample-row[data-id="${id}"]`);
  if (tr) {
    tr.classList.toggle('selected-row', on);
    const chk = tr.querySelector('.row-check');
    if (chk) chk.checked = on;
  }
  updateSelectionUi();
}

function markActiveRow() {
  $$('#sampleTable tr.sample-row').forEach((tr) => tr.classList.toggle('active-row', +tr.dataset.id === S.detailId));
}

function rangeSelect(id) {
  const ids = S.rows.map((r) => r.id);
  const a = ids.indexOf(S.lastClickId);
  const b = ids.indexOf(id);
  if (a < 0 || b < 0) { S.selected.add(id); }
  else {
    const [lo, hi] = a < b ? [a, b] : [b, a];
    for (let i = lo; i <= hi; i++) S.selected.add(ids[i]);
  }
  S.lastClickId = id;
  updateSelectionUi();
}

/* ---------- drag selection ---------- */
let dragState = null;

function initDragSelection() {
  const scroll = $('#tableScroll');
  scroll.addEventListener('mousedown', (e) => {
    const tr = e.target.closest('tr.sample-row');
    if (!tr) return;
    const id = +tr.dataset.id;
    if (e.target.closest('button, a, select, textarea')) return;
    const isCheckArea = e.target.closest('.sel-cell') || e.target.classList.contains('row-check');
    e.preventDefault();
    if (e.shiftKey && !isCheckArea) { rangeSelect(id); return; }
    if (isCheckArea) {
      const willSel = !S.selected.has(id);
      setSelected(id, willSel);
      S.lastClickId = id;
      dragState = { mode: willSel ? 'add' : 'remove', moved: true, startId: id, pending: false };
      document.body.classList.add('dragging-select');
    } else {
      dragState = { mode: null, moved: false, startId: id, pending: true, x: e.clientX, y: e.clientY };
    }
  });
  document.addEventListener('mousemove', (e) => {
    if (!dragState) return;
    if (dragState.pending) {
      if (Math.abs(e.clientX - dragState.x) + Math.abs(e.clientY - dragState.y) < 8) return;
      dragState.pending = false;
      dragState.moved = true;
      dragState.mode = S.selected.has(dragState.startId) ? 'remove' : 'add';
      setSelected(dragState.startId, dragState.mode === 'add');
      S.lastClickId = dragState.startId;
      document.body.classList.add('dragging-select');
    }
    if (dragState.mode) {
      const el = document.elementFromPoint(e.clientX, e.clientY);
      const row = el && el.closest ? el.closest('tr.sample-row') : null;
      if (row) {
        const id = +row.dataset.id;
        const want = dragState.mode === 'add';
        if (S.selected.has(id) !== want) setSelected(id, want);
      }
      // auto-scroll near edges while dragging
      const rect = scroll.getBoundingClientRect();
      if (e.clientY > rect.bottom - 36) scroll.scrollTop += 14;
      else if (e.clientY < rect.top + 44) scroll.scrollTop -= 14;
    }
  });
  document.addEventListener('mouseup', () => {
    if (!dragState) return;
    const d = dragState;
    dragState = null;
    document.body.classList.remove('dragging-select');
    if (d.pending && !d.moved) openDetail(d.startId);
  });
  // click delegation for file chips & select-all
  scroll.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-files]');
    if (chip) {
      e.stopPropagation();
      const tr = chip.closest('tr.sample-row');
      if (tr) openDetail(+tr.dataset.id, false, chip.dataset.files);
      return;
    }
    if (e.target.id === 'selAll') {
      const on = e.target.checked;
      if (on) S.rows.forEach((r) => S.selected.add(r.id)); else S.selected.clear();
      updateSelectionUi();
      const all = $('#selAll');
      if (all) all.indeterminate = false;
    }
  });
}

function debounce(fn, ms) {
  let t = null;
  return function () {
    const args = arguments;
    clearTimeout(t);
    t = setTimeout(() => fn.apply(this, args), ms);
  };
}

/* ---------- init samples view ---------- */
function initSamplesView() {
  if (S._samplesInit) return;
  S._samplesInit = true;
  loadPrefs();
  applyLayout();
  if (!has('samples.create')) $('#btnRegister').classList.add('hidden');
  if (!has('report.export')) { $('#btnExportViewed').classList.add('hidden'); $('#btnExportSelected').classList.add('hidden'); }

  // bulk button permissions
  const bulkPerms = { edit: 'samples.edit', status: null, assign: 'assign.analyst', comment: 'samples.edit.comment', delete: 'samples.delete' };
  $$('#bulkGroup [data-bulk]').forEach((b) => {
    const k = b.dataset.bulk;
    if (bulkPerms[k] && !has(bulkPerms[k])) b.classList.add('hidden');
    b.dataset.bulkPerm = bulkPerms[k] || '';
  });
  if (!has('samples.edit.comment')) $('#bulkGroup [data-bulk="comment"]').classList.add('hidden');

  $('#fQ').addEventListener('input', debounce(() => { S.filters.q = $('#fQ').value.trim(); reloadFirstPage(); }, 280));
  $('#fFrom').addEventListener('change', () => { S.filters.date_from = $('#fFrom').value; reloadFirstPage(); });
  $('#fTo').addEventListener('change', () => { S.filters.date_to = $('#fTo').value; reloadFirstPage(); });
  $('#fStage').addEventListener('change', () => { S.filters.stage = $('#fStage').value; reloadFirstPage(); });
  $('#fType').addEventListener('change', () => { S.filters.sample_type = $('#fType').value; reloadFirstPage(); });
  $('#fAssignee').addEventListener('change', () => { S.filters.assignee = $('#fAssignee').value; reloadFirstPage(); });
  $('#fClear').onclick = () => {
    S.filters = { q: '', date_from: '', date_to: '', statuses: [], stage: '', sample_type: '', assignee: '' };
    $('#fQ').value = ''; $('#fFrom').value = ''; $('#fTo').value = '';
    $('#fStage').value = ''; $('#fType').value = ''; $('#fAssignee').value = '';
    renderStatusChips();
    reloadFirstPage();
  };
  $('#fRefresh').onclick = () => { loadSamples(); if (S.detailId) openDetail(S.detailId, true); toast('Refreshed', 'success', '', 1500); };
  $('#pgFirst').onclick = () => gotoPage(1);
  $('#pgPrev').onclick = () => gotoPage((S.page || 1) - 1);
  $('#pgNext').onclick = () => gotoPage((S.page || 1) + 1);
  $('#pgLast').onclick = () => gotoPage(S.totalPages || 1);

  $('#btnRegister').onclick = openRegisterModal;
  $('#btnColumns').onclick = openColumnsModal;
  $('#btnExportViewed').onclick = () => openExportModal('viewed');
  $('#btnExportSelected').onclick = () => openExportModal('selected');

  $$('#bulkGroup [data-bulk]').forEach((b) => {
    b.onclick = () => {
      const ids = [...S.selected];
      if (!ids.length) return;
      const k = b.dataset.bulk;
      if (k === 'edit') openEditModal(ids);
      else if (k === 'status') openBulkStatusModal(ids);
      else if (k === 'assign') openAssignModal(ids);
      else if (k === 'comment') openBulkCommentModal(ids);
      else if (k === 'delete') bulkDelete(ids);
    };
  });

  initDragSelection();
  initDetailPanelEvents();

  // right/bottom/collapse dock buttons
  $('#dockRight').onclick = () => { layout.dock = 'right'; layout.collapsed = false; saveLayout(); updateDockButtons(); };
  $('#dockBottom').onclick = () => { layout.dock = 'bottom'; layout.collapsed = false; saveLayout(); updateDockButtons(); };
  $('#collapseDetail').onclick = () => { layout.collapsed = true; saveLayout(); };
  const reopen = $('#reopenDetail');
  if (reopen) reopen.onclick = () => { layout.collapsed = false; saveLayout(); updateDockButtons(); };
  window.addEventListener('resize', () => { applyLayout(); updateDockButtons(); });

  // splitter drag
  const splitter = $('#detailSplitter');
  splitter.addEventListener('mousedown', (e) => {
    e.preventDefault();
    const startX = e.clientX, startY = e.clientY;
    const startW = layout.width || 430, startH = layout.height || 320;
    const move = (ev) => {
      if (effectiveDock() === 'right') {
        layout.width = Math.max(300, Math.min(900, startW + (startX - ev.clientX)));
      } else {
        layout.height = Math.max(160, Math.min(window.innerHeight - 260, startH + (startY - ev.clientY)));
      }
      applyLayout();
    };
    const up = () => {
      document.removeEventListener('mousemove', move);
      document.removeEventListener('mouseup', up);
      saveLayout();
    };
    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  });
  updateDockButtons();
}

function updateDockButtons() {
  const dr = $('#dockRight'), db = $('#dockBottom');
  const dock = effectiveDock();
  if (dr) dr.classList.toggle('on', dock === 'right');
  if (db) db.classList.toggle('on', dock === 'bottom');
}

/* ---------- registration modal ---------- */
function expandBatchRange(from, to) {
  from = (from || '').trim();
  to = (to || '').trim();
  if (!from || !to) return [];
  if (from === to) return [from];
  const m1 = from.match(/^(.*?)(\d+)$/);
  const m2 = to.match(/^(.*?)(\d+)$/);
  if (!m1 || !m2 || m1[1] !== m2[1]) return null;
  let a = parseInt(m1[2], 10), b = parseInt(m2[2], 10);
  if (isNaN(a) || isNaN(b)) return null;
  if (b < a) { const t = a; a = b; b = t; }
  if (b - a > 2000) return null;
  const width = m1[2].length;
  const out = [];
  for (let i = a; i <= b; i++) out.push(m1[1] + String(i).padStart(width, '0'));
  return out;
}

function openRegisterModal() {
  const stages = S.meta.stages.filter((s) => s.active);
  const types = S.meta.types.filter((t) => t.active);
  const products = [...new Set(S.rows.map((r) => r.product_name).filter(Boolean))].sort();
  const body = `
    <datalist id="productList">${products.map((p) => `<option value="${esc(p)}"></option>`).join('')}</datalist>
    <div class="form-grid cols-2">
      <div class="field" style="grid-column:1/-1">
        <label>Product Name <span class="hint">(required) &mdash; start typing to pick an existing product</span></label>
        <input id="regProduct" list="productList" placeholder="e.g. Amoxicillin 500 mg Capsules" autocomplete="off">
      </div>
      <div class="field">
        <label>Stage of Sample <span class="hint">(required)</span></label>
        <select id="regStage">${stages.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join('')}</select>
      </div>
      <div class="field">
        <label>Sample Type <span class="hint">(required)</span></label>
        <select id="regType">${types.map((t) => `<option value="${esc(t.name)}">${esc(t.name)}</option>`).join('')}</select>
      </div>
      <div class="field">
        <label>Sample Type Detail <span class="hint" id="regSubHint"></span></label>
        <select id="regSub"></select>
      </div>
      <div class="field">
        <label>Registration Mode</label>
        <div class="seg" id="regMode">
          <button type="button" class="on" data-mode="single">Individual batch(es)</button>
          <button type="button" data-mode="range">Serial range (From &rarr; To)</button>
        </div>
      </div>
      <div class="field" style="grid-column:1/-1" id="regSingleWrap">
        <label>Batch Number(s) <span class="hint">one per line, or separated by commas</span></label>
        <textarea id="regBatches" rows="3" placeholder="B240101&#10;B240102"></textarea>
      </div>
      <div class="field" id="regRangeFromWrap" style="display:none">
        <label>Batch Number From</label>
        <input id="regFrom" placeholder="e.g. B-1001" autocomplete="off">
      </div>
      <div class="field" id="regRangeToWrap" style="display:none">
        <label>Batch Number To</label>
        <input id="regTo" placeholder="e.g. B-1005" autocomplete="off">
      </div>
      <div class="field">
        <label>Receiving Date</label>
        <input type="date" id="regDate" value="${todayLocal()}">
      </div>
      <div class="field">
        <label>Receiving Time</label>
        <input type="time" id="regTime" value="${timeLocal()}">
      </div>
      <div class="field" style="grid-column:1/-1">
        <label>Comment <span class="hint">(optional &mdash; written to every registered sample)</span></label>
        <textarea id="regComment" rows="2" placeholder="Optional comment for these batches..."></textarea>
      </div>
    </div>
    <div style="margin-top:4px;margin-bottom:4px" class="section-title">Preview <span class="line"></span></div>
    <div class="preview-box" id="regPreview">Enter batch numbers to see the preview.</div>
    <div class="err-list hidden" id="regErrors"></div>`;
  const m = openModal({
    title: 'Register Samples', size: 'lg', body,
    footer: `<span class="left muted" style="font-size:12px">The same product / batch may be registered again with a different Stage or Sample Type.</span>
             <button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button" id="regSubmit">Register Samples</button>`,
  });

  let mode = 'single';
  const fillSubtypes = () => {
    const t = S.meta.types.find((x) => x.name === $('#regType').value);
    const subs = t ? t.subtypes.filter((s) => s.active) : [];
    const sub = $('#regSub');
    if (subs.length) {
      sub.innerHTML = subs.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join('');
      sub.disabled = false;
      $('#regSubHint').textContent = '(required for ' + t.name + ')';
    } else {
      sub.innerHTML = '<option value="">\u2014 none \u2014</option>';
      sub.disabled = true;
      $('#regSubHint').textContent = '';
    }
  };
  const getBatches = () => {
    if (mode === 'single') {
      return $('#regBatches').value.split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean);
    }
    const list = expandBatchRange($('#regFrom').value, $('#regTo').value);
    return list === null ? null : list;
  };
  const updatePreview = () => {
    const box = $('#regPreview');
    const list = getBatches();
    if (list === null) {
      box.innerHTML = '<span style="color:#b91c1c">Invalid range. Both batch numbers must have the same prefix and end with a serial number (e.g. B-1001 and B-1005), and the range cannot exceed 2000 batches.</span>';
      return;
    }
    if (!list.length) { box.textContent = 'Enter batch numbers to see the preview.'; return; }
    const uniq = [...new Set(list)];
    const shown = uniq.slice(0, 14);
    box.innerHTML = `<b>${list.length} sample(s) will be registered</b> &mdash; ` +
      shown.map((b) => `<span class="pill">${esc(b)}</span>`).join('') +
      (uniq.length > shown.length ? ` <span class="muted">+${uniq.length - shown.length} more</span>` : '') +
      (list.length !== uniq.length ? ` <span style="color:#b45309">(${list.length - uniq.length} repeated value(s) will be skipped)</span>` : '');
  };
  fillSubtypes();
  $$('#regMode button', m.bodyEl).forEach((b) => {
    b.onclick = () => {
      mode = b.dataset.mode;
      $$('#regMode button', m.bodyEl).forEach((x) => x.classList.toggle('on', x === b));
      const single = mode === 'single';
      $('#regSingleWrap').style.display = single ? '' : 'none';
      $('#regRangeFromWrap').style.display = single ? 'none' : '';
      $('#regRangeToWrap').style.display = single ? 'none' : '';
      updatePreview();
    };
  });
  $('#regType').onchange = fillSubtypes;
  ['#regBatches', '#regFrom', '#regTo'].forEach((sel) => $(sel).addEventListener('input', updatePreview));
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();

  $('#regSubmit').onclick = async () => {
    const product = $('#regProduct').value.trim();
    const batches = getBatches();
    const errs = [];
    if (!product) errs.push('Product Name is required.');
    if (batches === null) errs.push('Batch range is invalid.');
    else if (!batches.length) errs.push('Add at least one batch number.');
    if (!$('#regDate').value) errs.push('Receiving date is required.');
    if (errs.length) {
      const eb = $('#regErrors');
      eb.classList.remove('hidden');
      eb.innerHTML = errs.map(esc).join('<br>');
      return;
    }
    const btn = $('#regSubmit');
    btn.disabled = true;
    try {
      const r = await api('/api/samples/register', {
        method: 'POST',
        json: {
          product_name: product, stage: $('#regStage').value, sample_type: $('#regType').value,
          subtype: $('#regSub').disabled ? '' : $('#regSub').value,
          date: $('#regDate').value, time: $('#regTime').value, comment: $('#regComment').value,
          batches,
        },
      });
      m.close();
      let msg = `${r.created.length} sample(s) registered successfully.`;
      if (r.skipped.length) {
        msg += ` ${r.skipped.length} skipped.`;
        const lines = r.skipped.slice(0, 30).map((s) => `\u2022 ${esc(s.batch)}: ${esc(s.reason)}`).join('<br>');
        openModal({
          title: 'Registration Summary', size: 'sm',
          body: `<div class="modal-msg"><b style="color:#166534">${r.created.length} sample(s) registered successfully.</b>
                 <div style="margin-top:8px"><b>${r.skipped.length} batch(es) skipped:</b></div>
                 <div style="margin-top:4px;font-weight:600;line-height:1.6">${lines}</div></div>`,
          footer: '<button class="btn primary" data-act="ok" type="button">OK</button>',
        }).footerEl.querySelector('[data-act="ok"]').onclick = () => closeTopModal();
      } else {
        toast(msg, 'success', 'Samples Registered');
      }
      S.page = 1;
      await loadSamples(true);
      if (S.view === 'samples') pollOnce();
    } catch (e) {
      const eb = $('#regErrors');
      eb.classList.remove('hidden');
      eb.innerHTML = esc(errText(e));
    } finally {
      btn.disabled = false;
    }
  };
  setTimeout(() => $('#regProduct').focus(), 60);
}

/* ---------- edit modal (single & bulk) ---------- */
function fieldPermissionsFor() {
  return has('samples.edit') ? EDIT_PERM : {};
}

function subtypeOptionsHtml(typeName, current) {
  const t = S.meta.types.find((x) => x.name === typeName);
  const subs = t ? t.subtypes.filter((s) => s.active || s.name === current) : [];
  if (!subs.length) return '<option value="">\u2014 none \u2014</option>';
  return subs.map((s) => `<option value="${esc(s.name)}" ${s.name === current ? 'selected' : ''}>${esc(s.name)}</option>`).join('');
}

async function openEditModal(ids) {
  if (!has('samples.edit')) { toast('You do not have permission to edit samples', 'error'); return; }
  const bulk = ids.length > 1;
  let d = null;
  if (!bulk) {
    try { d = await api('/api/samples/' + ids[0]); } catch (e) { toast(errText(e), 'error'); return; }
  }
  const s = d ? d.sample : {};
  const custom = (S.meta.custom_columns || []);
  const allowed = fieldPermissionsFor();
  const canEdit = (f) => has('samples.edit') && has(allowed[f]);
  const allStages = S.meta.stages.slice();
  const allTypes = S.meta.types.slice();

  const row = (f, label, control) => {
    const chk = bulk ? `<label class="checkbox-row" style="min-width:92px"><input type="checkbox" class="apply-chk" data-field="${f}"> Change</label>` : '';
    return `<div class="edit-row" data-field="${f}" style="display:flex;gap:10px;align-items:flex-start;padding:7px 0;border-bottom:1px dashed #e2e8f0">
      ${chk}<div style="flex:1;min-width:0"><label style="font-size:12px;font-weight:700;color:#334155;display:block;margin-bottom:3px">${esc(label)}</label>${control}</div></div>`;
  };
  let html = '';
  if (bulk) {
    html += `<div class="hint-box" style="margin-bottom:8px">Bulk edit: tick <b>Change</b> next to the fields you want to update on all <b>${ids.length}</b> selected samples. Unticked fields stay untouched.</div>`;
  }
  if (canEdit('product_name')) html += row('product_name', 'Product Name', `<input data-inp="product_name" style="width:100%" value="${esc(s.product_name || '')}">`);
  if (canEdit('batch_no')) html += row('batch_no', 'Batch Number', `<input data-inp="batch_no" style="width:100%" value="${esc(s.batch_no || '')}">`);
  if (canEdit('received_date') || canEdit('received_time')) {
    const ctl = `<div class="form-row">
      ${canEdit('received_date') ? `<input type="date" data-inp="received_date" value="${esc(s.received_date || '')}">` : ''}
      ${canEdit('received_time') ? `<input type="time" data-inp="received_time" value="${esc(s.received_time || '')}">` : ''}
    </div>`;
    html += `<div class="edit-row" data-field="datetime" style="display:flex;gap:10px;align-items:flex-start;padding:7px 0;border-bottom:1px dashed #e2e8f0">
      ${bulk ? `<label class="checkbox-row" style="min-width:92px"><input type="checkbox" class="apply-chk" data-field="datetime"> Change</label>` : ''}
      <div style="flex:1"><label style="font-size:12px;font-weight:700;color:#334155;display:block;margin-bottom:3px">Received Date / Time</label>${ctl}</div></div>`;
  }
  if (canEdit('stage')) {
    html += row('stage', 'Stage', `<select data-inp="stage" style="width:100%">${allStages.map((x) => `<option value="${esc(x.name)}" ${x.name === s.stage ? 'selected' : ''}>${esc(x.name)}${x.active ? '' : ' (disabled)'}</option>`).join('')}</select>`);
  }
  if (canEdit('sample_type')) {
    html += row('sample_type', 'Sample Type', `<select data-inp="sample_type" id="editType" style="width:100%">${allTypes.map((x) => `<option value="${esc(x.name)}" ${x.name === s.sample_type ? 'selected' : ''}>${esc(x.name)}${x.active ? '' : ' (disabled)'}</option>`).join('')}</select>`);
  }
  if (canEdit('subtype')) {
    const curType = s.sample_type || (S.meta.types.find((x) => x.active) || {}).name || '';
    html += row('subtype', 'Sample Type Detail', `<select data-inp="subtype" id="editSub" style="width:100%">${subtypeOptionsHtml(curType, s.subtype || '')}</select>`);
  }
  if (has('assign.analyst') || canEdit('assignee_id')) {
    const users = S.meta.users;
    html += row('assignee_id', 'Assigned Analyst', `<select data-inp="assignee_id" style="width:100%"><option value="">\u2014 Unassigned \u2014</option>${users.map((u) => `<option value="${u.id}" ${String(s.assignee_id || '') === String(u.id) ? 'selected' : ''}>${esc(u.full_name || u.username)}</option>`).join('')}</select>`);
  }
  if (canEdit('comment')) {
    html += row('comment', 'Comment', `<textarea data-inp="comment" rows="2" style="width:100%">${esc(s.comment || '')}</textarea>`);
  }
  if (canEdit('custom')) {
    for (const c of custom) {
      const cur = (s.custom || {})[c.key] || '';
      let ctl = '';
      if (c.field_type === 'select') ctl = `<select data-custom="${esc(c.key)}" style="width:100%"><option value="">\u2014</option>${c.options.map((o) => `<option value="${esc(o)}" ${o === cur ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
      else if (c.field_type === 'textarea') ctl = `<textarea data-custom="${esc(c.key)}" rows="2" style="width:100%">${esc(cur)}</textarea>`;
      else ctl = `<input type="${c.field_type === 'number' ? 'number' : c.field_type === 'date' ? 'date' : 'text'}" data-custom="${esc(c.key)}" style="width:100%" value="${esc(cur)}">`;
      html += row('custom:' + c.key, 'Custom: ' + c.label, ctl);
    }
  }
  if (!html) { toast('You do not have permission to edit any field', 'error'); return; }

  const m = openModal({
    title: bulk ? `Edit ${ids.length} Samples` : `Edit Sample #${ids[0]}`, size: 'md', body: html,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">Save Changes</button>`,
  });
  const sub = m.bodyEl.querySelector('#editSub');
  const typeSel = m.bodyEl.querySelector('#editType');
  if (typeSel && sub) {
    typeSel.addEventListener('change', () => {
      const cur = sub.value;
      const t = S.meta.types.find((x) => x.name === typeSel.value);
      const subs = t ? t.subtypes.filter((x) => x.active) : [];
      sub.innerHTML = subs.length ? subs.map((x) => `<option value="${esc(x.name)}">${esc(x.name)}</option>`).join('') : '<option value="">\u2014 none \u2014</option>';
      if (subs.some((x) => x.name === cur)) sub.value = cur;
      const applyChk = m.bodyEl.querySelector('.apply-chk[data-field="subtype"]');
      if (applyChk && !applyChk.checked) { applyChk.checked = true; }
    });
  }
  // in bulk mode, typing in an input automatically ticks its "Change" box
  if (bulk) {
    m.bodyEl.addEventListener('input', (e) => {
      if (e.target.classList.contains('apply-chk')) return;
      const rowEl = e.target.closest('.edit-row');
      if (!rowEl) return;
      const chk = rowEl.querySelector('.apply-chk');
      if (chk) chk.checked = true;
    });
  }
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const fields = {};
    const customVals = {};
    const errEl = m.bodyEl.querySelector('.err-list-dyn');
    if (bulk) {
      const checked = $$('.apply-chk', m.bodyEl).filter((c) => c.checked);
      for (const chk of checked) {
        const f = chk.dataset.field;
        if (f === 'datetime') {
          if (canEdit('received_date')) fields.received_date = m.bodyEl.querySelector('[data-inp="received_date"]').value;
          if (canEdit('received_time')) fields.received_time = m.bodyEl.querySelector('[data-inp="received_time"]').value;
        } else if (f.indexOf('custom:') === 0) {
          customVals[f.slice(7)] = m.bodyEl.querySelector(`[data-custom="${f.slice(7)}"]`).value;
        } else {
          const el = m.bodyEl.querySelector(`[data-inp="${f}"]`);
          if (!el) continue;
          fields[f] = f === 'assignee_id' ? (el.value ? +el.value : null) : el.value;
        }
      }
      if (Object.keys(customVals).length) fields.custom = customVals;
      if (!Object.keys(fields).length) { toast('Tick at least one field to change', 'error'); return; }
    } else {
      const orig = d.sample;
      $$('[data-inp]', m.bodyEl).forEach((el) => {
        const f = el.dataset.inp;
        let v = el.value;
        if (f === 'assignee_id') v = v ? +v : null;
        const ov = orig[f] === null || orig[f] === undefined ? '' : String(orig[f]);
        const nv = v === null ? '' : String(v);
        if (ov !== nv) fields[f] = v;
      });
      $$('[data-custom]', m.bodyEl).forEach((el) => {
        const k = el.dataset.custom;
        const cur = (orig.custom || {})[k] || '';
        if (String(cur) !== String(el.value)) customVals[k] = el.value;
      });
      if (Object.keys(customVals).length) fields.custom = customVals;
      if (!Object.keys(fields).length) { toast('No changes to save', 'info'); m.close(); return; }
    }
    try {
      if (bulk) {
        const r = await api('/api/samples/bulk/edit', { method: 'POST', json: { ids, fields } });
        if (r.errors && r.errors.length) {
          let el = m.bodyEl.querySelector('.err-list-dyn');
          if (!el) { el = document.createElement('div'); el.className = 'err-list err-list-dyn'; m.bodyEl.appendChild(el); }
          el.innerHTML = `<b>${r.updated.length} updated, ${r.errors.length} failed:</b><br>` + r.errors.slice(0, 20).map((x) => `#${x.id}: ${esc(x.error)}`).join('<br>');
          if (r.updated.length) toast(`${r.updated.length} sample(s) updated`, 'success');
          await afterSampleChange();
        } else {
          m.close();
          toast(`${r.updated.length} sample(s) updated`, 'success');
          await afterSampleChange();
        }
      } else {
        await api('/api/samples/' + ids[0], { method: 'PUT', json: { fields } });
        m.close();
        toast('Sample updated', 'success');
        await afterSampleChange();
      }
    } catch (e) {
      let el = m.bodyEl.querySelector('.err-list-dyn');
      if (!el) { el = document.createElement('div'); el.className = 'err-list err-list-dyn'; m.bodyEl.appendChild(el); }
      el.innerHTML = esc(errText(e));
    }
  };
}

async function afterSampleChange() {
  await loadSamples(true);
  if (S.detailId) await openDetail(S.detailId, true);
  pollOnce();
}

/* ---------- transition modal (single) ---------- */
function openTransitionModal(t, sampleId) {
  const c = t.to_color || '#64748b';
  const body = `
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:10px;flex-wrap:wrap">
      <span class="muted" style="font-weight:700">Sample #${sampleId}</span>
      <span class="muted">&rarr;</span>
      ${badgeHtml(t.to_name, c)}
    </div>
    <div class="modal-msg" style="margin-bottom:10px"><b>${esc(t.label)}</b>${t.records_reviewer ? ' &mdash; you will be recorded as the reviewer of this sample.' : ''}${t.records_approver ? ' &mdash; you will be recorded as the approver of this sample.' : ''}</div>
    <div class="field" style="margin-bottom:0">
      <label>Comment ${t.requires_comment ? '<span style="color:#dc2626">(required)</span>' : '<span class="hint">(optional)</span>'}</label>
      <textarea id="transComment" rows="3" placeholder="${t.requires_comment ? 'Write the reason / comment...' : 'Optional comment...'}"></textarea>
    </div>`;
  const m = openModal({
    title: 'Change Status', size: 'sm', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">Apply: ${esc(t.label)}</button>`,
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const comment = m.bodyEl.querySelector('#transComment').value.trim();
    if (t.requires_comment && !comment) { toast('A comment is required for this action', 'error'); return; }
    try {
      await api(`/api/samples/${sampleId}/transition`, { method: 'POST', json: { transition_id: t.id, comment } });
      m.close();
      toast(`Status changed to ${t.to_name}`, 'success');
      await afterSampleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
}

/* ---------- bulk status modal ---------- */
async function openBulkStatusModal(ids) {
  let r;
  try { r = await api('/api/samples/allowed-transitions', { method: 'POST', json: { ids } }); } catch (e) { toast(errText(e), 'error'); return; }
  const list = r.transitions || [];
  if (!list.length) { toast('No workflow action is available for all selected samples together.', 'info'); return; }
  let chosen = null;
  const body = `
    <div class="hint-box" style="margin-bottom:10px">Change the status of <b>${ids.length}</b> selected sample(s). Only actions allowed for <b>all</b> selected samples and permitted for your role are shown.</div>
    <div class="transition-list" id="bulkTransList">
      ${list.map((t) => {
        const c = t.to_color || '#64748b';
        return `<button type="button" class="transition-btn" data-tid="${t.id}" style="--tc:${esc(c)};--tc-bg:${hexToRgba(c, .1)};--tc-ring:${hexToRgba(c, .25)}">
          <span class="t-dot" style="background:${esc(c)}"></span>${esc(t.label)}<span class="t-sub">&rarr; ${esc(t.to_name)}${t.requires_comment ? ' \u00B7 comment required' : ''}${t.records_reviewer ? ' \u00B7 records reviewer' : ''}${t.records_approver ? ' \u00B7 records approver' : ''}</span></button>`;
      }).join('')}
    </div>
    <div class="field" id="bulkTransCommentWrap" style="margin-top:12px;display:none">
      <label id="bulkTransCommentLabel">Comment</label>
      <textarea id="bulkTransComment" rows="3" placeholder="Write a comment..."></textarea>
    </div>
    <div class="err-list hidden" id="bulkTransErrors"></div>`;
  const m = openModal({
    title: 'Change Status of Selected Samples', size: 'md', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button" id="bulkTransApply" disabled>Apply</button>`,
  });
  $$('#bulkTransList .transition-btn', m.bodyEl).forEach((b) => {
    b.onclick = () => {
      chosen = list.find((t) => String(t.id) === b.dataset.tid);
      $$('#bulkTransList .transition-btn', m.bodyEl).forEach((x) => x.classList.toggle('on', x === b));
      $('#bulkTransCommentWrap').style.display = '';
      $('#bulkTransCommentLabel').innerHTML = 'Comment ' + (chosen.requires_comment ? '<span style="color:#dc2626">(required)</span>' : '<span class="hint">(optional)</span>');
      $('#bulkTransApply').disabled = false;
      $('#bulkTransApply').textContent = 'Apply: ' + chosen.label;
    };
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  $('#bulkTransApply').onclick = async () => {
    const comment = $('#bulkTransComment').value.trim();
    if (chosen.requires_comment && !comment) { toast('A comment is required for this action', 'error'); return; }
    try {
      const res = await api('/api/samples/bulk/status', { method: 'POST', json: { ids, transition_id: chosen.id, comment } });
      if (res.errors && res.errors.length) {
        const el = $('#bulkTransErrors');
        el.classList.remove('hidden');
        el.innerHTML = `<b>${res.updated.length} updated, ${res.errors.length} failed:</b><br>` + res.errors.slice(0, 25).map((x) => `#${x.id}: ${esc(x.error)}`).join('<br>');
        toast(`${res.updated.length} sample(s) updated to ${chosen.to_name}`, res.updated.length ? 'success' : 'error');
        await afterSampleChange();
      } else {
        m.close();
        toast(`${res.updated.length} sample(s) updated to ${chosen.to_name}`, 'success');
        await afterSampleChange();
      }
    } catch (e) {
      const el = $('#bulkTransErrors');
      el.classList.remove('hidden');
      el.innerHTML = esc(errText(e));
    }
  };
}

/* ---------- assign / comment / delete ---------- */
function openAssignModal(ids) {
  if (!has('assign.analyst')) { toast('You do not have permission to assign samples', 'error'); return; }
  const users = S.meta.users;
  const body = `<div class="modal-msg" style="margin-bottom:10px">Assign <b>${ids.length}</b> sample(s) to an analyst. Once assigned, the sample appears in that analyst's session and can be moved to <b>Ongoing</b>.</div>
    <div class="field"><label>Analyst</label><select id="assignUser" style="width:100%">${users.map((u) => `<option value="${u.id}">${esc(u.full_name || u.username)} (${esc(u.username)})</option>`).join('')}</select></div>`;
  const m = openModal({
    title: ids.length > 1 ? `Assign ${ids.length} Samples` : `Assign Sample #${ids[0]}`, size: 'sm', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">Assign</button>`,
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const uid = +$('#assignUser').value;
    try {
      const r = await api('/api/samples/bulk/assign', { method: 'POST', json: { ids, user_id: uid } });
      m.close();
      toast(`${r.updated.length} sample(s) assigned`, r.errors && r.errors.length ? 'info' : 'success');
      await afterSampleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
}

function openBulkCommentModal(ids) {
  const body = `<div class="modal-msg" style="margin-bottom:10px">Add the same comment to <b>${ids.length}</b> selected sample(s). The comment is added to each sample's comment history.</div>
    <div class="field"><label>Comment</label><textarea id="bulkCommentText" rows="3" placeholder="Write your comment..."></textarea></div>`;
  const m = openModal({
    title: 'Add Comment to Selected Samples', size: 'sm', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">Add Comment</button>`,
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const text = $('#bulkCommentText').value.trim();
    if (!text) { toast('Comment text is empty', 'error'); return; }
    try {
      const r = await api('/api/samples/bulk/comment', { method: 'POST', json: { ids, text } });
      m.close();
      toast(`Comment added to ${r.updated.length} sample(s)`, 'success');
      await afterSampleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
}

async function bulkDelete(ids) {
  const ok = await confirmDialog('Delete Samples',
    `Move <b>${ids.length}</b> selected sample(s) to the <b>Recycle Bin</b>?<br><br>Deleted samples keep their complete history and can be restored later by an authorised user.`,
    'Delete (Move to Recycle Bin)', true);
  if (!ok) return;
  try {
    const r = await api('/api/samples/bulk/delete', { method: 'POST', json: { ids } });
    toast(`${r.updated.length} sample(s) moved to Recycle Bin`, 'success');
    await afterSampleChange();
  } catch (e) { toast(errText(e), 'error'); }
}

/* ---------- columns chooser ---------- */
function openColumnsModal() {
  const custom = (S.meta.custom_columns || []).map((c) => ({ key: 'custom:' + c.key, label: c.label + ' (custom)' }));
  const all = BUILTIN_COLS.map((c) => ({ key: c.key, label: c.label })).concat(custom);
  const visible = new Set(getVisibleCols().map((c) => c.key));
  const body = `<div class="hint-box" style="margin-bottom:10px">Tick the columns you want to see in the samples table. Your choice is remembered for this Windows user profile.</div>
    <div class="col-grid">${all.map((c) => `<label class="checkbox-row" style="font-weight:600"><input type="checkbox" class="col-chk" value="${esc(c.key)}" ${visible.has(c.key) ? 'checked' : ''}> ${esc(c.label)}</label>`).join('')}</div>`;
  const m = openModal({
    title: 'Choose Visible Columns', size: 'md', body,
    footer: `<button class="btn left" data-act="reset" type="button">Reset to Default</button>
             <button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">Apply</button>`,
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="reset"]').onclick = () => { colPrefs = null; localStorage.removeItem('fpwf_cols'); m.close(); renderSampleTable(); };
  m.footerEl.querySelector('[data-act="ok"]').onclick = () => {
    colPrefs = $$('.col-chk', m.bodyEl).filter((c) => c.checked).map((c) => c.value);
    if (!colPrefs.length) { toast('Select at least one column', 'error'); return; }
    localStorage.setItem('fpwf_cols', JSON.stringify(colPrefs));
    m.close();
    renderSampleTable();
  };
}

/* =====================================================================
   DETAIL PANEL
===================================================================== */

async function openDetail(id, silent, focusKind) {
  S.detailId = id;
  if (layout && layout.collapsed) { layout.collapsed = false; saveLayout(); updateDockButtons(); }
  markActiveRow();
  try {
    const d = await api('/api/samples/' + id);
    if (S.detailId !== id) return;
    S.detail = d;
    renderDetail();
    if (focusKind) {
      const el = document.querySelector(`.detail-body [data-section="${focusKind}"]`);
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  } catch (e) {
    if (!silent) toast(errText(e), 'error');
  }
}

function fileSectionHtml(kind, title, list, perms) {
  const canUp = kind === 'coa' ? perms.can_upload_coa : perms.can_upload_chart;
  const accept = kind === 'coa' ? '.xlsx,.xlsm,.xls,.csv' : '.pdf';
  const hint = kind === 'coa' ? 'Excel (.xlsx, .xlsm, .xls, .csv)' : 'PDF (.pdf)';
  let html = `<div class="section-title" data-section="${kind}">${kind === 'coa' ? '\uD83D\uDCC4' : '\uD83D\uDCC8'} ${esc(title)} (${list.length})
    <span class="line"></span>
    ${canUp ? `<button class="btn small accent" data-act="upload" data-kind="${kind}" data-accept="${accept}" title="Upload ${hint} files">&#43; Upload</button>` : ''}
  </div>`;
  if (!list.length) {
    html += `<div class="empty-small">No ${esc(title)} uploaded yet.${canUp ? ' Allowed format: ' + hint + '.' : ''}</div>`;
  } else {
    html += '<div class="file-list">' + list.map((f) => `
      <div class="file-item">
        <div class="f-ico ${kind}">${kind === 'coa' ? 'XLS' : 'PDF'}</div>
        <div class="f-info">
          <div class="f-name" title="${esc(f.original_name)}">${esc(f.original_name)}</div>
          <div class="f-meta">v${f.version || 1} \u00B7 ${fmtBytes(f.size)} \u00B7 ${esc(f.uploaded_by_name || '')} \u00B7 ${esc(f.uploaded_at || '')}</div>
        </div>
        <div class="f-actions">
          ${kind === 'coa'
            ? `<button class="mini-btn" data-file-preview="${f.id}" title="Preview spreadsheet contents">Preview</button>`
            : `<button class="mini-btn" data-file-open="${f.id}" title="Open PDF in viewer">Open</button>`}
          ${perms.can_download ? `<button class="mini-btn" data-file-download="${f.id}" title="Download">Download</button>` : ''}
          ${perms.can_replace ? `<button class="mini-btn" data-file-replace="${f.id}" title="Upload a new version replacing this file">Replace</button>` : ''}
          ${perms.can_delete_file ? `<button class="mini-btn danger" data-file-delete="${f.id}" title="Delete this file">Delete</button>` : ''}
        </div>
      </div>`).join('') + '</div>';
  }
  return html;
}

function renderDetail() {
  const d = S.detail;
  if (!d) return;
  const s = d.sample;
  const p = d.perms;
  const color = s.status_color || '#64748b';
  $('#detailTitle').textContent = `Sample #${s.id} \u00B7 Batch ${s.batch_no}`;
  const badge = badgeHtml(s.status_name || s.status_key, color);

  let html = '';
  html += `<div class="detail-top">
    <div style="flex:1;min-width:0">
      <div class="detail-prod">${esc(s.product_name)}</div>
      <div class="detail-batch">Batch ${esc(s.batch_no)}</div>
    </div>
    <div>${badge}</div>
  </div>`;

  if (s.deleted) {
    html += `<div class="err-list" style="margin-bottom:8px">This sample is in the Recycle Bin (deleted by ${esc(s.deleted_by_name || '?')} at ${esc(s.deleted_at || '')}). Restore it from the Recycle Bin tab.</div>`;
  }

  // workflow actions
  if (d.transitions && d.transitions.length) {
    html += `<div class="detail-actions">` + d.transitions.map((t) => {
      const c = t.to_color || '#64748b';
      return `<button type="button" class="transition-btn ${t.ok ? '' : 'disabled'}" data-trans="${t.id}" ${t.ok ? '' : 'disabled'}
        style="--tc:${esc(c)};--tc-bg:${hexToRgba(c, .1)};--tc-ring:${hexToRgba(c, .25)};padding:6px 10px;font-size:12.5px"
        title="${t.ok ? 'Click to apply this workflow action' : esc(t.reason)}">
        <span class="t-dot" style="background:${esc(c)}"></span>${esc(t.label)}${t.ok ? '' : `<span class="t-sub">${esc(t.reason)}</span>`}</button>`;
    }).join('') + `</div>`;
  }

  // management buttons
  const mgmt = [];
  if (p.editable_fields.length) mgmt.push(`<button class="btn small" data-act="edit-sample">&#9998; Edit Fields</button>`);
  if (p.can_assign) mgmt.push(`<button class="btn small" data-act="assign-sample">&#128100; Assign Analyst</button>`);
  if (p.can_delete) mgmt.push(`<button class="btn small danger" data-act="delete-sample">&#128465; Delete</button>`);
  if (mgmt.length) html += `<div class="detail-actions" style="margin-top:2px">${mgmt.join('')}</div>`;

  // info
  const cust = S.meta.custom_columns || [];
  const info = (k, v, wide) => `<div class="info-item ${wide ? 'wide' : ''}"><div class="k">${esc(k)}</div><div class="v">${v === '' || v === null || v === undefined ? '<span class="muted">\u2014</span>' : esc(v)}</div></div>`;
  html += `<div class="section-title">Sample Information <span class="line"></span></div><div class="info-grid">`;
  html += info('Stage', s.stage);
  html += info('Sample Type', s.sample_type);
  html += info('Type Detail', s.subtype);
  html += info('Status', s.status_name || s.status_key);
  html += info('Received Date', s.received_date);
  html += info('Received Time', s.received_time);
  html += info('Assigned Analyst', s.assignee_name || s.assignee_username || '');
  html += info('Assigned By', s.assigned_by_name ? `${s.assigned_by_name} \u00B7 ${s.assigned_at || ''}` : '');
  html += info('Reviewed By', s.reviewed_by_name ? `${s.reviewed_by_name} \u00B7 ${s.reviewed_at || ''}` : '');
  html += info('Approved By', s.approved_by_name ? `${s.approved_by_name} \u00B7 ${s.approved_at || ''}` : '');
  html += info('Registered By', s.created_by_name ? `${s.created_by_name} \u00B7 ${s.created_at || ''}` : '');
  html += info('Last Updated', s.updated_at || '');
  html += info('Comment', s.comment || '', true);
  for (const c of cust) {
    html += info('Custom: ' + c.label, (s.custom || {})[c.key] || '', true);
  }
  html += `</div>`;

  html += fileSectionHtml('coa', 'COA Files (Excel)', d.files.coa || [], p);
  html += fileSectionHtml('chart', 'Sample Charts (PDF)', d.files.chart || [], p);

  // comments
  html += `<div class="section-title" data-section="comments">\uD83D\uDCAC Comments (${(d.comments || []).length}) <span class="line"></span></div>`;
  if (d.comments && d.comments.length) {
    html += '<div class="comment-thread">' + d.comments.slice().reverse().map((c) => `
      <div class="comment-item"><div class="c-head">${esc(c.username || 'system')}<span>${esc(c.created_at || '')}</span></div>
      <div class="c-text">${esc(c.text)}</div></div>`).join('') + '</div>';
  } else {
    html += '<div class="empty-small">No comments yet.</div>';
  }
  if (p.can_comment) {
    html += `<div class="comment-form"><textarea id="detailCommentInput" rows="2" placeholder="Write a comment for this sample..."></textarea>
      <button class="btn primary small" data-act="add-comment" type="button">Add Comment</button></div>`;
  }

  // history
  html += `<div class="section-title" data-section="history">\uD83D\uDCDC History (${(d.history || []).length}) <span class="line"></span></div>`;
  if (d.history && d.history.length) {
    html += '<div class="history-list">' + d.history.map((h) => `
      <div class="history-item"><div class="h-time">${esc(h.ts)}</div><div class="h-body"><span class="h-user">${esc(h.username || 'system')}</span> <span class="h-sum">${esc(h.summary)}</span></div></div>`).join('') + '</div>';
  } else {
    html += '<div class="empty-small">No history recorded.</div>';
  }

  $('#detailBody').innerHTML = html;
}

function initDetailPanelEvents() {
  const box = $('#detailBody');
  box.addEventListener('click', async (e) => {
    const t = e.target;
    const transBtn = t.closest('[data-trans]');
    if (transBtn) {
      const tr = (S.detail.transitions || []).find((x) => String(x.id) === transBtn.dataset.trans);
      if (tr) openTransitionModal(tr, S.detail.sample.id);
      return;
    }
    const act = t.closest('[data-act]');
    if (act) {
      const a = act.dataset.act;
      const id = S.detail ? S.detail.sample.id : null;
      if (a === 'edit-sample') openEditModal([id]);
      else if (a === 'assign-sample') openAssignModal([id]);
      else if (a === 'delete-sample') deleteOneSample(id);
      else if (a === 'upload') pickFilesAndUpload(act.dataset.kind, act.dataset.accept);
      else if (a === 'add-comment') {
        const inp = $('#detailCommentInput');
        const text = inp.value.trim();
        if (!text) { toast('Comment text is empty', 'error'); return; }
        try {
          await api(`/api/samples/${id}/comment`, { method: 'POST', json: { text } });
          inp.value = '';
          toast('Comment added', 'success');
          await afterSampleChange();
        } catch (err) { toast(errText(err), 'error'); }
      }
      return;
    }
    const prev = t.closest('[data-file-preview]');
    if (prev) { previewCoa(+prev.dataset.filePreview); return; }
    const open = t.closest('[data-file-open]');
    if (open) { previewPdf(+open.dataset.fileOpen); return; }
    const dl = t.closest('[data-file-download]');
    if (dl) {
      const f = findFile(+dl.dataset.fileDownload);
      if (f) downloadProtected(`/api/files/${f.id}/download`, f.original_name);
      return;
    }
    const rep = t.closest('[data-file-replace]');
    if (rep) { replaceFile(+rep.dataset.fileReplace); return; }
    const del = t.closest('[data-file-delete]');
    if (del) { deleteFile(+del.dataset.fileDelete); return; }
  });
}

function findFile(fid) {
  if (!S.detail) return null;
  return (S.detail.files.coa || []).concat(S.detail.files.chart || []).find((f) => f.id === fid);
}

function pickFilesAndUpload(kind, accept) {
  const inp = document.createElement('input');
  inp.type = 'file';
  inp.multiple = true;
  inp.accept = accept || '';
  inp.onchange = () => uploadFiles(kind, inp.files);
  inp.click();
}

async function uploadFiles(kind, fileList) {
  if (!fileList || !fileList.length || !S.detailId) return;
  const fd = new FormData();
  fd.append('kind', kind);
  for (const f of fileList) fd.append('files', f);
  try {
    const r = await api(`/api/samples/${S.detailId}/files`, { method: 'POST', body: fd });
    if (r.errors && r.errors.length) {
      toast(r.errors.map((x) => `${x.name}: ${x.error}`).join(' | '), 'error', 'Some files were not uploaded', 7000);
    }
    if (r.saved && r.saved.length) toast(`${r.saved.length} ${kind === 'coa' ? 'COA' : 'Sample Chart'} file(s) uploaded`, 'success');
    await afterSampleChange();
  } catch (e) { toast(errText(e), 'error'); }
}

function replaceFile(fid) {
  const f = findFile(fid);
  if (!f) return;
  const inp = document.createElement('input');
  inp.type = 'file';
  inp.accept = f.kind === 'coa' ? '.xlsx,.xlsm,.xls,.csv' : '.pdf';
  inp.onchange = async () => {
    if (!inp.files.length) return;
    const fd = new FormData();
    fd.append('file', inp.files[0]);
    try {
      await api(`/api/files/${fid}/replace`, { method: 'POST', body: fd });
      toast(`"${f.original_name}" replaced with "${inp.files[0].name}"`, 'success');
      await afterSampleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
  inp.click();
}

async function deleteFile(fid) {
  const f = findFile(fid);
  if (!f) return;
  const ok = await confirmDialog('Delete File', `Delete <b>${esc(f.original_name)}</b> from Sample #${S.detail.sample.id}?<br><br>The deletion is recorded in the audit trail.`, 'Delete File', true);
  if (!ok) return;
  try {
    await api('/api/files/' + fid, { method: 'DELETE' });
    toast('File deleted', 'success');
    await afterSampleChange();
  } catch (e) { toast(errText(e), 'error'); }
}

async function previewCoa(fid) {
  try {
    const r = await api(`/api/files/${fid}/preview`);
    const sheets = r.sheets || [];
    if (!sheets.length) { toast('The spreadsheet contains no sheets', 'info'); return; }
    const renderSheet = (idx) => {
      const sh = sheets[idx];
      const rows = sh.rows || [];
      const maxCols = rows.reduce((m, rw) => Math.max(m, rw.length), 0);
      const html = `<div class="table-scroll" style="max-height:64vh;border:1px solid #dbe3ee;border-radius:9px"><table class="sheet-table"><tbody>` +
        rows.map((rw) => '<tr>' + Array.from({ length: maxCols }, (_, i) => `<td>${esc(rw[i] === undefined ? '' : rw[i])}</td>`).join('') + '</tr>').join('') +
        '</tbody></table></div>';
      const box = $('#coaPreviewBox');
      if (box) box.innerHTML = html;
      $$('.sheet-tab', box ? box.parentElement : document).forEach((b, i) => b.classList.toggle('on', i === idx));
    };
    const f = findFile(fid);
    const body = `<div class="modal-msg" style="margin-bottom:8px"><b>${esc(f ? f.original_name : 'COA Preview')}</b> <span class="muted">\u00B7 read-only preview of the spreadsheet${sheets.length > 1 ? ' \u00B7 ' + sheets.length + ' sheets' : ''}</span></div>
      <div class="sheet-tabs">${sheets.map((s, i) => `<button type="button" class="btn small sheet-tab ${i === 0 ? 'on' : ''}" data-sheet="${i}">${esc(s.name)}</button>`).join('')}</div>
      <div id="coaPreviewBox"></div>`;
    const m = openModal({ title: 'COA Preview', size: 'xl', body, footer: `<button class="btn" data-act="ok" type="button">Close</button>` });
    m.footerEl.querySelector('[data-act="ok"]').onclick = () => m.close();
    $$('.sheet-tab', m.bodyEl).forEach((b) => { b.onclick = () => renderSheet(+b.dataset.sheet); });
    renderSheet(0);
  } catch (e) { toast(errText(e), 'error'); }
}

async function previewPdf(fid) {
  const f = findFile(fid);
  if (!f) return;
  let url = null;
  try {
    const res = await api(`/api/files/${fid}/download?inline=1`);
    const blob = new Blob([await res.blob()], { type: 'application/pdf' });
    url = URL.createObjectURL(blob);
    const m = openModal({
      title: 'Sample Chart \u2014 ' + f.original_name, size: 'xl',
      body: `<iframe class="pdf-frame" src="${url}"></iframe><div class="muted" style="margin-top:6px;font-size:12px">If the preview does not appear, use the Download button after closing this window.</div>`,
      footer: `<button class="btn accent" data-act="dl" type="button">Download</button><button class="btn" data-act="ok" type="button">Close</button>`,
      onClose: () => { if (url) URL.revokeObjectURL(url); },
    });
    m.footerEl.querySelector('[data-act="ok"]').onclick = () => m.close();
    m.footerEl.querySelector('[data-act="dl"]').onclick = () => downloadProtected(`/api/files/${fid}/download`, f.original_name);
  } catch (e) { toast(errText(e), 'error'); }
}

async function deleteOneSample(id) {
  const s = S.detail ? S.detail.sample : { product_name: '', batch_no: '' };
  const ok = await confirmDialog('Delete Sample',
    `Move Sample <b>#${id}</b> (${esc(s.product_name)} / Batch ${esc(s.batch_no)}) to the <b>Recycle Bin</b>?<br><br>The sample and its history stay recoverable and can be restored later.`,
    'Delete (Move to Recycle Bin)', true);
  if (!ok) return;
  try {
    await api('/api/samples/' + id, { method: 'DELETE' });
    toast(`Sample #${id} moved to Recycle Bin`, 'success');
    S.detailId = null;
    S.detail = null;
    $('#detailTitle').textContent = 'Sample Details';
    $('#detailBody').innerHTML = '<div class="empty-state">Click a sample row to view its details.</div>';
    await afterSampleChange();
  } catch (e) { toast(errText(e), 'error'); }
}

/* ---------- export modal ---------- */
async function openExportModal(scope) {
  if (!has('report.export')) { toast('You do not have permission to export reports', 'error'); return; }
  if (scope === 'selected' && !S.selected.size) { toast('Select at least one sample first (drag across rows or tick checkboxes)', 'info'); return; }
  let data;
  try { data = await api('/api/report-templates'); } catch (e) { toast(errText(e), 'error'); return; }
  S.reportTemplates = data.templates;
  S.reportColumns = data.columns;
  const count = scope === 'selected' ? S.selected.size : S.rows.length;
  const body = `
    <div class="modal-msg" style="margin-bottom:10px">
      ${scope === 'selected'
        ? `Exporting the <b>${count} selected</b> sample(s) to PDF.`
        : `Exporting the <b>${count} currently viewed</b> sample(s) (your current search &amp; filters are applied to the report).`}
    </div>
    <div class="field">
      <label>Report Template <span class="hint">choose the layout designed in the Report Designer</span></label>
      <select id="expTemplate" style="width:100%">${S.reportTemplates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join('')}</select>
    </div>
    <div class="hint-box">The PDF report contains the sample table with the columns of the chosen template, the active filter description, the status summary and (if enabled in the template) a detail section per sample with comments, uploaded files and history. All report text is bold black for clear printing.</div>`;
  const m = openModal({
    title: scope === 'selected' ? 'Export Selected Samples (PDF)' : 'Export Viewed Samples (PDF)', size: 'md', body,
    footer: `<button class="btn left" data-act="designer" type="button" ${has('report.designer') ? '' : 'disabled'}>Open Report Designer</button>
             <button class="btn" data-act="preview" type="button">Preview PDF</button>
             <button class="btn accent" data-act="save" type="button">&#8681; Export PDF</button>`,
  });
  const buildPayload = () => ({
    template_id: +$('#expTemplate').value,
    scope,
    ids: [...S.selected],
    filters: {
      q: S.filters.q, date_from: S.filters.date_from, date_to: S.filters.date_to,
      statuses: S.filters.statuses.join(','), stage: S.filters.stage, sample_type: S.filters.sample_type, assignee: S.filters.assignee,
    },
  });
  const fetchPdf = async () => {
    const res = await fetch('/api/export/pdf', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + S.token },
      body: JSON.stringify(buildPayload()),
    });
    if (!res.ok) {
      let msg = 'Export failed';
      try { const j = await res.json(); if (j.error) msg = j.error; } catch (e) { /* ignore */ }
      throw new Error(msg);
    }
    return res.blob();
  };
  m.footerEl.querySelector('[data-act="designer"]').onclick = () => {
    const tid = +$('#expTemplate').value;
    m.close();
    if (typeof openDesignerForTemplate === 'function') { switchView('reports'); openDesignerForTemplate(tid); }
  };
  m.footerEl.querySelector('[data-act="preview"]').onclick = async () => {
    try {
      const blob = await fetchPdf();
      const url = URL.createObjectURL(blob);
      const pm = openModal({
        title: 'PDF Preview', size: 'xl', body: `<iframe class="pdf-frame" src="${url}"></iframe>`,
        footer: `<button class="btn accent" data-act="dl" type="button">&#8681; Export PDF</button><button class="btn" data-act="ok" type="button">Close</button>`,
        onClose: () => URL.revokeObjectURL(url),
      });
      pm.footerEl.querySelector('[data-act="ok"]').onclick = () => pm.close();
      pm.footerEl.querySelector('[data-act="dl"]').onclick = async () => {
        const b2 = await fetchPdf();
        await saveBlob(b2, `Sample_Flow_Report_${todayLocal()}.pdf`);
      };
    } catch (e) { toast(errText(e), 'error'); }
  };
  m.footerEl.querySelector('[data-act="save"]').onclick = async () => {
    try {
      const blob = await fetchPdf();
      const saved = await saveBlob(blob, `Sample_Flow_Report_${todayLocal()}.pdf`);
      if (saved) m.close();
    } catch (e) { toast(errText(e), 'error'); }
  };
}

/* ---------- boot ---------- */
const BOOT_RETRY_COUNT = 8;
const BOOT_RETRY_DELAY_MS = 1500;
const BOOT_BG_RETRIES = 1;
const BOOT_BG_RETRY_MS = 5000;

// A page reload (the quiet self-reload, or WebView2 restoring the page) must not throw
// away a valid sign-in because the service was briefly busy: a failed request is retried
// before the stored sign-in is given up. A 401 is a real expiry; forceLogout handles it.
async function resumeSession(maxTries = BOOT_RETRY_COUNT) {
  for (let attempt = 0; attempt < maxTries; attempt++) {
    if (!S.token) return false;
    try {
      const me = await api('/api/me', { timeoutMs: 8000 });
      setUser(me.user);
      await enterApp();
      return true;
    } catch (e) {
      if (!S.token) return false;
      if (window.console && console.warn) console.warn('Sign-in restore attempt ' + (attempt + 1) + ' failed:', e);
      if (attempt < maxTries - 1) await new Promise((r) => setTimeout(r, BOOT_RETRY_DELAY_MS));
    }
  }
  return false;
}

document.addEventListener('DOMContentLoaded', async () => {
  try { S.pub = await (await fetch('/api/public/config')).json(); } catch (e) { /* keep defaults */ }
  applyBranding();
  $('#loginForm').addEventListener('submit', doLogin);
  $('#logoutBtn').addEventListener('click', doLogout);
  if (S.token) {
    if (await resumeSession()) return;
    if (!S.token) return; // 401: forceLogout already cleared the session and reloads into the login screen
    // The service never answered: keep the stored sign-in, show why the login screen is
    // there, and keep trying quietly until the service answers again.
    showLogin();
    showStoredLoginMessage();
    const el = $('#loginError');
    if (el) el.textContent = 'Reconnecting to the background service...';
    let bgBusy = false;
    const bgRetry = setInterval(async () => {
      if (!S.token || S.user) { clearInterval(bgRetry); return; }
      if (bgBusy) return;
      bgBusy = true;
      try {
        if (await resumeSession(BOOT_BG_RETRIES)) {
          clearInterval(bgRetry);
          const le = $('#loginError');
          if (le) le.textContent = '';
        }
      } finally {
        bgBusy = false;
      }
    }, BOOT_BG_RETRY_MS);
    return;
  }
  showLogin();
  showStoredLoginMessage();
});
