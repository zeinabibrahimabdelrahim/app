'use strict';

/* =====================================================================
   CHAT VIEW
===================================================================== */

let chatInitDone = false;
let chatConvsCache = [];
let chatMsgMaxId = 0;
let chatLoadingPeer = null;
let chatServerEnabled = true;

function syncChatAdminUi() {
  const enabled = chatServerEnabled !== false && S.chatEnabled !== false;
  const admin = isAdminUser();
  const bar = $('#chatAdminBar');
  if (bar) bar.classList.toggle('hidden', !admin);
  const wrap = $('#chatToggleWrap');
  if (wrap) wrap.classList.toggle('hidden', !admin);
  const tg = $('#chatToggle');
  if (tg && !tg.disabled) tg.checked = enabled;
  const st = $('#chatState');
  if (st) st.textContent = enabled ? 'Chat is ON' : 'Chat is OFF for everyone';
  const banner = $('#chatOffBanner');
  if (banner) banner.classList.toggle('hidden', enabled);
  const canType = enabled && (canUseChat() || admin);
  const inp = $('#chatInput');
  const send = $('#chatSend');
  if (inp) {
    inp.disabled = !canType;
    inp.placeholder = canType ? 'Type a message and press Enter...' : (enabled ? 'You do not have permission to use chat' : 'Chat is turned off by the administrator');
  }
  if (send) send.disabled = !canType;
}

function onChatEnabledChange(was) {
  if (!S.chatEnabled) {
    S.unreadByConv = {};
    chatConvsCache = [];
    S.chatMessages = [];
    chatMsgMaxId = 0;
  }
  renderNav();
  updateChatBadgeDom(0);
  if (S.view !== 'chat') {
    toast(S.chatEnabled ? 'Chat has been enabled by the administrator' : 'Chat has been turned off by the administrator', S.chatEnabled ? 'success' : 'error');
    return;
  }
  if (!canUseChat() && !isAdminUser()) {
    switchView('samples');
    toast('Chat has been turned off by the administrator', 'error');
    return;
  }
  toast(S.chatEnabled ? 'Chat has been enabled by the administrator' : 'Chat has been turned off by the administrator', S.chatEnabled ? 'success' : 'error');
  if (typeof renderChatView === 'function') renderChatView();
}

function renderChatView() {
  if (!chatInitDone) {
    chatInitDone = true;
    $('#chatSend').onclick = sendChatMessage;
    $('#chatInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChatMessage(); }
    });
    $('#chatConvs').addEventListener('click', (e) => {
      const item = e.target.closest('.conv-item');
      if (item) selectChatPeer(item.dataset.peer);
    });
    $('#chatMsgs').addEventListener('click', async (e) => {
      const del = e.target.closest('.m-del');
      if (!del) return;
      const ok = await confirmDialog('Delete Message', 'Delete this chat message for everyone?', 'Delete', true);
      if (!ok) return;
      try {
        await api('/api/chat/messages/' + del.dataset.mid, { method: 'DELETE' });
        await loadChatMessages(true);
        toast('Message deleted', 'success');
      } catch (err) { toast(errText(err), 'error'); }
    });
    $('#chatToggle').addEventListener('change', async (e) => {
      const want = e.target.checked;
      e.target.disabled = true;
      try {
        const r = await api('/api/chat/setting', { method: 'PUT', json: { enabled: want } });
        chatServerEnabled = r.enabled !== false;
        S.chatEnabled = chatServerEnabled;
        toast(r.message || (want ? 'Chat enabled' : 'Chat disabled'), 'success');
        renderNav();
        if (!chatServerEnabled) {
          chatConvsCache = [];
          S.chatMessages = [];
          chatMsgMaxId = 0;
          S.unreadByConv = {};
          updateChatBadgeDom(0);
        }
        syncChatAdminUi();
        if (chatServerEnabled) {
          renderChatView();
        } else {
          renderChatConvs();
          renderChatMessages(false);
          $('#chatHeader').textContent = 'Chat is turned off';
          $('#chatHeaderSub').textContent = 'The administrator has disabled chat for everyone.';
          if (!isAdminUser() && S.view === 'chat') switchView('samples');
        }
      } catch (err) {
        e.target.checked = !want;
        toast(errText(err), 'error');
      } finally {
        e.target.disabled = false;
        if (!chatServerEnabled || !S.chatEnabled) syncChatAdminUi();
      }
    });
  }
  loadChatConversations(false).then(() => {
    if (!chatServerEnabled) {
      chatConvsCache = [];
      S.chatMessages = [];
      chatMsgMaxId = 0;
      renderChatConvs();
      renderChatMessages(false);
      $('#chatHeader').textContent = 'Chat is turned off';
      $('#chatHeaderSub').textContent = 'The administrator has disabled chat for everyone.';
      syncChatAdminUi();
      return;
    }
    if (!chatConvsCache.some((c) => c.peer === S.chatPeer)) {
      S.chatPeer = chatConvsCache.length ? chatConvsCache[0].peer : 'general';
    }
    renderChatHeader();
    syncChatAdminUi();
    loadChatMessages(false);
  }).catch((e) => toast(errText(e), 'error'));
}

async function loadChatConversations(quiet) {
  try {
    const r = await api('/api/chat/conversations');
    if (r && r.enabled !== undefined) {
      chatServerEnabled = r.enabled !== false;
      S.chatEnabled = chatServerEnabled;
    }
    chatConvsCache = r.conversations || [];
    renderChatConvs();
    syncChatAdminUi();
    return chatConvsCache;
  } catch (e) {
    if (!quiet) throw e;
  }
}

function convAvatarHtml(c) {
  if (c.kind === 'general') {
    return `<span class="avatar" style="background:linear-gradient(135deg,#2563eb,#0d9488)">#</span>`;
  }
  if (c.avatar_photo) {
    return `<span class="avatar" style="background-image:url('/api/media/avatar/${esc(c.avatar_photo)}')"></span>`;
  }
  return `<span class="avatar" style="background:${esc(c.avatar_color || '#64748b')}">${esc((c.name || '?').trim().charAt(0).toUpperCase())}</span>`;
}

function renderChatConvs() {
  const box = $('#chatConvs');
  if (!box) return;
  if (!chatConvsCache.length) {
    box.innerHTML = '<div class="empty-small">No conversations available.</div>';
    return;
  }
  box.innerHTML = chatConvsCache.map((c) => {
    const last = c.last_message ? `${c.last_message.sender_name || ''}: ${c.last_message.body || ''}` : 'No messages yet';
    const unread = Math.max(c.unread || 0, S.unreadByConv[c.peer] || 0);
    return `<div class="conv-item ${c.peer === S.chatPeer ? 'on' : ''}" data-peer="${esc(c.peer)}" title="${esc(c.name)}">
      ${convAvatarHtml(c)}
      <div style="flex:1;min-width:0">
        <div class="c-name">${esc(c.name)}</div>
        <div class="c-prev">${esc(truncate(last, 60))}</div>
      </div>
      <span class="c-unread ${unread ? '' : 'hidden'}" data-unread-for="${esc(c.peer)}">${unread > 99 ? '99+' : unread}</span>
    </div>`;
  }).join('');
}

function updateConvBadges() {
  $$('#chatConvs .conv-item').forEach((el) => {
    const peer = el.dataset.peer;
    const b = el.querySelector('.c-unread');
    if (!b) return;
    const n = S.unreadByConv[peer] || 0;
    b.textContent = n > 99 ? '99+' : String(n);
    b.classList.toggle('hidden', !n);
  });
}

function chatPeerInfo(peer) {
  return chatConvsCache.find((c) => c.peer === peer) || {
    peer, name: peer === 'general' ? 'General' : 'Private chat', kind: peer === 'general' ? 'general' : 'private',
  };
}

function renderChatHeader() {
  const info = chatPeerInfo(S.chatPeer);
  $('#chatHeader').textContent = info.kind === 'general' ? 'General Chat' : ('Private: ' + info.name + (info.username ? ' (' + info.username + ')' : ''));
  $('#chatHeaderSub').textContent = info.kind === 'general'
    ? 'Group conversation visible to every user allowed to use the General chat'
    : 'Private conversation \u2014 only you and ' + info.name + ' can read these messages';
}

function selectChatPeer(peer) {
  if (S.chatPeer === peer) return;
  S.chatPeer = peer;
  chatMsgMaxId = 0;
  chatConvsCache.forEach((c) => { if (c.peer === peer) c.unread = 0; });
  S.unreadByConv[peer] = 0;
  renderChatConvs();
  renderChatHeader();
  loadChatMessages(false);
}

async function loadChatMessages(keepScroll) {
  const peer = S.chatPeer;
  chatLoadingPeer = peer;
  try {
    const r = await api(`/api/chat/messages?peer=${encodeURIComponent(peer)}&after_id=0`);
    if (chatLoadingPeer !== peer) return;
    chatMsgMaxId = r.max_id || 0;
    S.chatMessages = r.messages || [];
    renderChatMessages(keepScroll);
    const conv = chatConvsCache.find((c) => c.peer === peer);
    if (conv) conv.unread = 0;
    S.unreadByConv[peer] = 0;
    renderChatConvs();
    updateConvBadges();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function pollChatMessages() {
  const peer = S.chatPeer;
  if (!peer || chatServerEnabled === false) return;
  try {
    const r = await api(`/api/chat/messages?peer=${encodeURIComponent(peer)}&after_id=${chatMsgMaxId}`);
    if (chatLoadingPeer !== peer) return;
    const msgs = r.messages || [];
    if (msgs.length) {
      const known = new Set(S.chatMessages.map((m) => m.id));
      msgs.forEach((m) => { if (!known.has(m.id)) S.chatMessages.push(m); });
    }
    chatMsgMaxId = Math.max(chatMsgMaxId, r.max_id || 0);
    renderChatMessages(true);
    loadChatConversations(true);
  } catch (e) { /* ignore poll errors */ }
}

function renderChatMessages(keepScroll) {
  const box = $('#chatMsgs');
  if (!box) return;
  const me = S.user ? S.user.id : 0;
  const msgs = S.chatMessages || [];
  if (!msgs.length) {
    box.innerHTML = '<div class="empty-state">' + (chatServerEnabled === false ? 'Chat is turned off by the administrator.' : 'No messages yet. Say hello!') + '</div>';
    return;
  }
  let lastDay = '';
  let html = '';
  for (const m of msgs) {
    const day = String(m.created_at || '').slice(0, 10);
    if (day && day !== lastDay) {
      html += `<div class="chat-unread-sep">${esc(day)}</div>`;
      lastDay = day;
    }
    const mine = m.sender_id === me;
    const time = String(m.created_at || '').slice(11, 16);
    html += `<div class="msg ${mine ? 'mine' : ''}">
      <div class="m-head">${esc(m.sender_name || '')}<span>${esc(time)}</span>${(mine || has('chat.moderate')) ? `<button class="m-del" data-mid="${m.id}" title="Delete message">&#10005;</button>` : ''}</div>
      <div class="m-body">${esc(m.body)}</div>
    </div>`;
  }
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  box.innerHTML = html;
  if (!keepScroll || nearBottom) box.scrollTop = box.scrollHeight;
}

async function sendChatMessage() {
  if (S.chatEnabled === false || chatServerEnabled === false) {
    toast('Chat is turned off by the administrator', 'error');
    return;
  }
  const inp = $('#chatInput');
  const text = inp.value.trim();
  if (!text) return;
  const peer = S.chatPeer;
  try {
    await api('/api/chat/send', { method: 'POST', json: { peer, body: text } });
    inp.value = '';
    await loadChatMessages(false);
    loadChatConversations(true);
    inp.focus();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

/* =====================================================================
   REPORTS / DESIGNER VIEW
===================================================================== */

const PAPER_LIST = ['A4', 'A3', 'Letter'];
const DEFAULT_REPORT_COLS = ['id', 'product_name', 'batch_no', 'received_date', 'received_time', 'stage', 'sample_type', 'subtype', 'status_name', 'assignee_name', 'coa_count', 'chart_count', 'comment', 'created_at'];
let reportsInitDone = false;
let designerDirty = false;
let designerName = '';

const DEFAULT_DESIGNER_CONFIG = {
  title: 'Finished Product Samples Work Flow Report',
  subtitle: '',
  paper: 'A4',
  orientation: 'landscape',
  font_size: 8,
  show_logo: true,
  header_left: '',
  header_right: '',
  footer: 'Finished Product Samples Work Flow \u00B7 Quality Control',
  show_generated: true,
  summary: true,
  show_detail: true,
  detail_comments: true,
  detail_files: true,
  detail_history: true,
  extra_note: '',
  columns: DEFAULT_REPORT_COLS.slice(),
};

async function initReportsView() {
  if (!reportsInitDone) {
    reportsInitDone = true;
    $('#btnNewTemplate').onclick = newTemplate;
    $('#btnDuplicateTemplate').onclick = duplicateTemplate;
    $('#btnDeleteTemplate').onclick = deleteTemplate;
    $('#btnNewTemplate').classList.toggle('hidden', !has('report.designer'));
    $('#btnDuplicateTemplate').classList.toggle('hidden', !has('report.designer'));
    $('#btnDeleteTemplate').classList.toggle('hidden', !has('report.designer'));
  }
  await refreshTemplates();
  if (S.activeTemplateId === null || !S.reportTemplates.some((t) => t.id === S.activeTemplateId)) {
    S.activeTemplateId = S.reportTemplates.length ? S.reportTemplates[0].id : null;
  }
  openDesignerForTemplate(S.activeTemplateId);
}

async function refreshTemplates() {
  try {
    const data = await api('/api/report-templates');
    S.reportTemplates = data.templates || [];
    S.reportColumns = data.columns || [];
    renderTemplateList();
  } catch (e) {
    toast(errText(e), 'error');
  }
}

async function refreshTemplatesQuiet() {
  if (designerDirty) return;
  try {
    const data = await api('/api/report-templates');
    const before = JSON.stringify((S.reportTemplates || []).map((t) => [t.id, t.name, t.updated_at]));
    S.reportTemplates = data.templates || [];
    S.reportColumns = data.columns || [];
    const after = JSON.stringify(S.reportTemplates.map((t) => [t.id, t.name, t.updated_at]));
    if (before !== after) {
      renderTemplateList();
      const active = S.reportTemplates.find((t) => t.id === S.activeTemplateId);
      if (active) {
        designerName = active.name;
        S.designerConfig = Object.assign({}, DEFAULT_DESIGNER_CONFIG, JSON.parse(JSON.stringify(active.config || {})));
        renderDesigner();
      }
    }
  } catch (e) { /* ignore */ }
}

function renderTemplateList() {
  const box = $('#templateList');
  if (!box) return;
  if (!S.reportTemplates.length) {
    box.innerHTML = '<div class="empty-small">No report templates yet. Click "New Template" to create one.</div>';
    return;
  }
  box.innerHTML = S.reportTemplates.map((t) => {
    const cfg = t.config || {};
    return `<div class="template-item ${t.id === S.activeTemplateId ? 'on' : ''}" data-tid="${t.id}">
      <div class="t-name">${esc(t.name)} ${t.builtin ? '<span class="pill-tag blue">Built-in</span>' : ''}</div>
      <div class="t-meta">${esc(cfg.paper || 'A4')} \u00B7 ${esc(cfg.orientation || 'landscape')} \u00B7 ${(cfg.columns || []).length || 'all'} columns \u00B7 updated ${esc(t.updated_at || '')}</div>
    </div>`;
  }).join('');
  $$('.template-item', box).forEach((el) => {
    el.onclick = async () => {
      const tid = +el.dataset.tid;
      if (tid === S.activeTemplateId) return;
      if (designerDirty) {
        const ok = await confirmDialog('Unsaved Changes', 'You have unsaved changes in the current template. Discard them and open the other template?', 'Discard Changes', true);
        if (!ok) return;
      }
      openDesignerForTemplate(tid);
    };
  });
}

function openDesignerForTemplate(tid) {
  S.activeTemplateId = tid;
  const t = S.reportTemplates.find((x) => x.id === tid);
  renderTemplateList();
  if (!t) {
    $('#reportDesigner').innerHTML = '<div class="empty-state">Select or create a report template.</div>';
    $('#designerState').textContent = '';
    return;
  }
  designerName = t.name;
  S.designerConfig = Object.assign({}, JSON.parse(JSON.stringify(DEFAULT_DESIGNER_CONFIG)), JSON.parse(JSON.stringify(t.config || {})));
  if (!Array.isArray(S.designerConfig.columns)) S.designerConfig.columns = [];
  designerDirty = false;
  renderDesigner();
}

function markDesignerDirty() {
  designerDirty = true;
  $('#designerState').textContent = '\u00B7 unsaved changes';
}

function readDesigner() {
  const cfg = S.designerConfig;
  const v = (id) => { const el = $(id); return el ? el.value : ''; };
  const c = (id) => { const el = $(id); return el ? el.checked : false; };
  designerName = v('#dName').trim() || designerName;
  cfg.title = v('#dTitle');
  cfg.subtitle = v('#dSubtitle');
  cfg.extra_note = v('#dNote');
  cfg.paper = v('#dPaper');
  cfg.orientation = v('#dOrient');
  cfg.font_size = parseFloat(v('#dFont')) || 8;
  cfg.show_logo = c('#dLogo');
  cfg.header_left = v('#dHL');
  cfg.header_right = v('#dHR');
  cfg.footer = v('#dFooter');
  cfg.show_generated = c('#dGen');
  cfg.summary = c('#dSummary');
  cfg.show_detail = c('#dDetail');
  cfg.detail_comments = c('#dDetComments');
  cfg.detail_files = c('#dDetFiles');
  cfg.detail_history = c('#dDetHistory');
  cfg.columns = $$('.d-col').filter((x) => x.checked).map((x) => x.value);
}

function renderDesigner() {
  const cfg = S.designerConfig;
  const box = $('#reportDesigner');
  if (!box) return;
  const cols = S.reportColumns || [];
  const sel = new Set(cfg.columns || []);
  const chk = (id, label, checked) => `<label class="checkbox-row"><input type="checkbox" id="${id}" ${checked ? 'checked' : ''}> ${label}</label>`;
  box.innerHTML = `
    <div class="designer-section">
      <h4>Template &amp; Titles</h4>
      <div class="form-grid cols-2">
        <div class="field"><label>Template Name <span class="hint">(shown in the template list)</span></label><input id="dName" value="${esc(designerName)}"></div>
        <div class="field"><label>Report Title <span class="hint">(printed at the top of the PDF)</span></label><input id="dTitle" value="${esc(cfg.title || '')}"></div>
        <div class="field" style="grid-column:1/-1"><label>Subtitle <span class="hint">(optional second line, e.g. department / period)</span></label><input id="dSubtitle" value="${esc(cfg.subtitle || '')}"></div>
        <div class="field" style="grid-column:1/-1"><label>Extra Note <span class="hint">(printed under the header, e.g. SOP reference or attention note)</span></label><textarea id="dNote" rows="2">${esc(cfg.extra_note || '')}</textarea></div>
      </div>
    </div>

    <div class="designer-section">
      <h4>Page, Header &amp; Footer</h4>
      <div class="form-grid cols-2">
        <div class="field"><label>Paper Size</label><select id="dPaper">${PAPER_LIST.map((p) => `<option value="${p}" ${cfg.paper === p ? 'selected' : ''}>${p}</option>`).join('')}</select></div>
        <div class="field"><label>Orientation</label><select id="dOrient"><option value="landscape" ${cfg.orientation === 'landscape' ? 'selected' : ''}>Landscape</option><option value="portrait" ${cfg.orientation === 'portrait' ? 'selected' : ''}>Portrait</option></select></div>
        <div class="field"><label>Table Font Size (pt) <span class="hint">6 &ndash; 16</span></label><input type="number" id="dFont" min="6" max="16" step="0.5" value="${esc(cfg.font_size || 8)}"></div>
        <div class="field"><label>Report Header</label>${chk('dLogo', 'Show the application logo in the report header', cfg.show_logo !== false)}</div>
        <div class="field"><label>Running Header &mdash; Left</label><input id="dHL" value="${esc(cfg.header_left || '')}" placeholder="e.g. QC Department"></div>
        <div class="field"><label>Running Header &mdash; Right</label><input id="dHR" value="${esc(cfg.header_right || '')}" placeholder="e.g. Controlled document"></div>
        <div class="field" style="grid-column:1/-1"><label>Running Footer &mdash; Left <span class="hint">(page numbers "Page X of Y" are always printed on the right)</span></label><input id="dFooter" value="${esc(cfg.footer || '')}"></div>
      </div>
    </div>

    <div class="designer-section">
      <h4>Report Content</h4>
      <div class="col-grid">
        ${chk('dGen', 'Generated info line (date, user, scope, filters)', cfg.show_generated !== false)}
        ${chk('dSummary', 'Status summary counts', cfg.summary !== false)}
        ${chk('dDetail', 'Per-sample detail section', cfg.show_detail !== false)}
        ${chk('dDetComments', '&nbsp;&nbsp;&mdash; include comments', cfg.detail_comments !== false)}
        ${chk('dDetFiles', '&nbsp;&nbsp;&mdash; include uploaded file names', cfg.detail_files !== false)}
        ${chk('dDetHistory', '&nbsp;&nbsp;&mdash; include change history', cfg.detail_history !== false)}
      </div>
      <div class="hint-box" style="margin-top:10px">All report text is printed in <b>bold black</b> for clear photocopying and filing. Files, comments and history are listed for each sample when the detail section is enabled.</div>
    </div>

    <div class="designer-section">
      <h4>Table Columns</h4>
      <div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap">
        <button type="button" class="btn small" id="dColAll">Select all</button>
        <button type="button" class="btn small" id="dColDefault">Default columns</button>
        <button type="button" class="btn small" id="dColNone">Clear all</button>
        <span class="muted" style="font-size:12px;align-self:center">If nothing is ticked, the report prints all standard columns.</span>
      </div>
      <div class="col-grid">
        ${cols.map((c) => `<label class="checkbox-row"><input type="checkbox" class="d-col" value="${esc(c.key)}" ${sel.has(c.key) ? 'checked' : ''}> ${esc(c.label)}</label>`).join('')}
      </div>
    </div>

    <div class="designer-footer">
      <button type="button" class="btn primary" id="dSave">&#128190; Save Template</button>
      <button type="button" class="btn" id="dRevert">Revert Changes</button>
      <button type="button" class="btn accent" id="dPreview">&#128065; Preview PDF (viewed samples)</button>
      <span class="muted" id="dDirty" style="font-size:12.5px"></span>
    </div>`;

  box.addEventListener('input', onDesignerChange);
  box.addEventListener('change', onDesignerChange);
  $('#dColAll').onclick = () => { $$('.d-col', box).forEach((x) => { x.checked = true; }); markDesignerDirty(); };
  $('#dColDefault').onclick = () => { const s = new Set(DEFAULT_REPORT_COLS); $$('.d-col', box).forEach((x) => { x.checked = s.has(x.value); }); markDesignerDirty(); };
  $('#dColNone').onclick = () => { $$('.d-col', box).forEach((x) => { x.checked = false; }); markDesignerDirty(); };
  $('#dSave').onclick = saveDesigner;
  $('#dRevert').onclick = async () => {
    if (!designerDirty) return;
    const ok = await confirmDialog('Revert Changes', 'Discard all unsaved changes to this template?', 'Revert', true);
    if (ok) openDesignerForTemplate(S.activeTemplateId);
  };
  $('#dPreview').onclick = previewDesignerPdf;
  $('#designerState').textContent = '';
}

function onDesignerChange(e) {
  if (!e.target.closest('#reportDesigner')) return;
  markDesignerDirty();
  if (e.target.id === 'dDetail') {
    const on = e.target.checked;
    ['#dDetComments', '#dDetFiles', '#dDetHistory'].forEach((id) => { const el = $(id); if (el) el.disabled = !on; });
  }
}

function currentFilterPayload() {
  return {
    q: S.filters.q, date_from: S.filters.date_from, date_to: S.filters.date_to,
    statuses: S.filters.statuses.join(','), stage: S.filters.stage, sample_type: S.filters.sample_type,
    assignee: S.filters.assignee,
  };
}

async function saveDesigner() {
  readDesigner();
  if (!designerName) { toast('Template name is required', 'error'); return; }
  try {
    await api('/api/report-templates/' + S.activeTemplateId, { method: 'PUT', json: { name: designerName, config: S.designerConfig } });
    designerDirty = false;
    toast('Template saved', 'success');
    await refreshTemplates();
    openDesignerForTemplate(S.activeTemplateId);
  } catch (e) { toast(errText(e), 'error'); }
}

async function previewDesignerPdf() {
  readDesigner();
  try {
    const res = await fetch('/api/export/pdf', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + S.token },
      body: JSON.stringify({ config: S.designerConfig, scope: 'viewed', filters: currentFilterPayload() }),
    });
    if (!res.ok) {
      let msg = 'Preview failed';
      try { const j = await res.json(); if (j.error) msg = j.error; } catch (e) { /* ignore */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const m = openModal({
      title: 'Report Preview (currently viewed samples, unsaved template settings)', size: 'xl',
      body: `<iframe class="pdf-frame" src="${url}"></iframe>`,
      footer: `<button class="btn accent" data-act="dl" type="button">&#8681; Export PDF</button><button class="btn" data-act="ok" type="button">Close</button>`,
      onClose: () => URL.revokeObjectURL(url),
    });
    m.footerEl.querySelector('[data-act="ok"]').onclick = () => m.close();
    m.footerEl.querySelector('[data-act="dl"]').onclick = () => saveBlob(blob, `Sample_Flow_Report_${todayLocal()}.pdf`);
  } catch (e) { toast(errText(e), 'error'); }
}

async function newTemplate() {
  if (!has('report.designer')) return;
  const name = await promptDialog('New Report Template', 'Template name', 'New Specialised Report');
  if (name === null) return;
  const nm = name.trim();
  if (!nm) { toast('Template name is required', 'error'); return; }
  try {
    const cfg = JSON.parse(JSON.stringify(DEFAULT_DESIGNER_CONFIG));
    const r = await api('/api/report-templates', { method: 'POST', json: { name: nm, config: cfg } });
    await refreshTemplates();
    S.activeTemplateId = r.id;
    openDesignerForTemplate(r.id);
    toast('Template created', 'success');
  } catch (e) { toast(errText(e), 'error'); }
}

async function duplicateTemplate() {
  if (!has('report.designer')) return;
  readDesigner();
  try {
    const r = await api('/api/report-templates', { method: 'POST', json: { name: designerName + ' (Copy)', config: S.designerConfig } });
    await refreshTemplates();
    S.activeTemplateId = r.id;
    openDesignerForTemplate(r.id);
    toast('Template duplicated', 'success');
  } catch (e) { toast(errText(e), 'error'); }
}

async function deleteTemplate() {
  if (!has('report.designer')) return;
  const t = S.reportTemplates.find((x) => x.id === S.activeTemplateId);
  if (!t) return;
  if (t.builtin) { toast('The built-in template cannot be deleted (you can edit it)', 'info'); return; }
  const ok = await confirmDialog('Delete Template', `Delete the report template <b>${esc(t.name)}</b>?`, 'Delete Template', true);
  if (!ok) return;
  try {
    await api('/api/report-templates/' + t.id, { method: 'DELETE' });
    toast('Template deleted', 'success');
    S.activeTemplateId = null;
    designerDirty = false;
    await refreshTemplates();
    S.activeTemplateId = S.reportTemplates.length ? S.reportTemplates[0].id : null;
    openDesignerForTemplate(S.activeTemplateId);
  } catch (e) { toast(errText(e), 'error'); }
}

/* =====================================================================
   AUDIT TRAIL VIEW
===================================================================== */

let auditInitDone = false;

const ACTION_TAGS = {
  create: 'green', register: 'green', user_create: 'green', role_create: 'green', status_create: 'green',
  stage_create: 'green', type_create: 'green', subtype_create: 'green', column_create: 'green', transition_create: 'green',
  template_create: 'green', backup_create: 'green',
  delete: 'red', user_delete: 'red', role_delete: 'red', status_delete: 'red', stage_delete: 'red', type_delete: 'red',
  subtype_delete: 'red', column_delete: 'red', transition_delete: 'red', template_delete: 'red', backup_delete: 'red',
  recycle: 'red', chat_delete: 'red', purge: 'red', restore_backup: 'red',
  status: 'blue', transition_edit: 'blue', edit: 'blue', bulk_edit: 'blue', assign: 'blue',
  file_upload: 'amber', file_replace: 'amber', file_delete: 'amber', comment: 'amber',
  restore: 'green', backup: 'amber', backup_import: 'amber', settings: 'amber', appearance: 'amber',
  password_change: 'amber', user_permissions: 'amber',
  validation_product_create: 'green', validation_product_edit: 'blue', validation_product_delete: 'red',
  validation_file_upload: 'amber', validation_file_replace: 'amber', validation_file_delete: 'red',
  factory_reset: 'red', audit_clear: 'red', audit_toggle: 'amber', chat_toggle: 'amber',
};

function initAuditView() {
  if (auditInitDone) return;
  auditInitDone = true;
  $('#auditQ').addEventListener('input', debounce(() => loadAudit(1), 300));
  $('#auditAction').addEventListener('change', () => loadAudit(1));
  $('#auditFrom').addEventListener('change', () => loadAudit(1));
  $('#auditTo').addEventListener('change', () => loadAudit(1));
  $('#auditClear').onclick = () => {
    $('#auditQ').value = ''; $('#auditAction').value = ''; $('#auditFrom').value = ''; $('#auditTo').value = '';
    loadAudit(1);
  };
  $('#auditToggle').addEventListener('change', async (e) => {
    const want = e.target.checked;
    e.target.disabled = true;
    try {
      const r = await api('/api/audit/setting', { method: 'PUT', json: { enabled: want } });
      toast(r.message || (want ? 'Audit trail enabled' : 'Audit trail disabled'), 'success');
      await loadAudit(S.auditPage || 1);
    } catch (err) {
      e.target.checked = !want;
      toast(errText(err), 'error');
    } finally {
      e.target.disabled = false;
    }
  });
  $('#auditPurge').onclick = () => openAuditClearModal();
  $('#auditPrev').onclick = () => { if (S.auditPage > 1) loadAudit(S.auditPage - 1); };
  $('#auditNext').onclick = () => { if (S.auditPage < (S.auditPages || 1)) loadAudit(S.auditPage + 1); };
  $('#auditTable tbody').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-goto-sample]');
    if (!btn) return;
    const sid = +btn.dataset.gotoSample;
    switchView('samples');
    openDetail(sid);
  });
}

function syncAuditAdminUi(enabled) {
  const admin = !!(S.user && S.user.role_is_admin);
  const canClear = has('audit.clear');
  $('#auditAdminBar').classList.toggle('hidden', !admin && !canClear);
  $('#auditToggleWrap').classList.toggle('hidden', !admin);
  $('#auditPurge').classList.toggle('hidden', !canClear);
  const tg = $('#auditToggle');
  if (!tg.disabled) tg.checked = enabled;
  $('#auditState').textContent = enabled ? 'Audit trail recording is ON' : 'Audit trail recording is OFF';
  $('#auditOffBanner').classList.toggle('hidden', enabled);
}

function openAuditClearModal() {
  const m = openModal({
    title: '\u26A0 Clear Audit Trail',
    size: 'sm',
    dismissible: false,
    body: `<div class="modal-msg">
        <div class="hint-box" style="background:#fef2f2;border:1px solid #fecaca;color:#7f1d1d;font-size:13px">
          This permanently deletes <b>all audit trail records</b>, including the per-sample history shown in sample details and PDF reports. Samples, comments, files and chat messages are not deleted.<br><br><b>This cannot be undone.</b>
        </div>
        <div class="field" style="margin-top:12px"><label>Verification step 1: type <code>CLEAR AUDIT TRAIL</code> to confirm</label><input id="acConfirm" autocomplete="off" placeholder="CLEAR AUDIT TRAIL"></div>
        <div class="field"><label>Verification step 2: your password</label><input id="acPass" type="password" autocomplete="current-password"></div>
        <div class="err-list hidden" id="acErr"></div>
      </div>`,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn danger solid" data-act="ok" type="button" disabled>Clear Audit Trail</button>`,
  });
  const inp = m.bodyEl.querySelector('#acConfirm');
  const pass = m.bodyEl.querySelector('#acPass');
  const errBox = m.bodyEl.querySelector('#acErr');
  const okBtn = m.footerEl.querySelector('[data-act="ok"]');
  const refresh = () => {
    okBtn.disabled = !(inp.value.trim().toUpperCase() === 'CLEAR AUDIT TRAIL' && pass.value.length > 0);
  };
  inp.addEventListener('input', refresh);
  pass.addEventListener('input', refresh);
  setTimeout(() => inp.focus(), 40);
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  okBtn.onclick = async () => {
    if (okBtn.disabled) return;
    errBox.classList.add('hidden');
    okBtn.disabled = true;
    okBtn.textContent = 'Clearing...';
    try {
      const r = await api('/api/audit/clear', { method: 'POST', json: { confirm: inp.value.trim(), password: pass.value } });
      m.close();
      toast(r.message || 'Audit trail cleared.', 'success');
      $('#auditQ').value = ''; $('#auditAction').value = ''; $('#auditFrom').value = ''; $('#auditTo').value = '';
      S.auditPage = 1;
      await loadAudit(1);
    } catch (e) {
      errBox.textContent = errText(e);
      errBox.classList.remove('hidden');
      okBtn.disabled = false;
      okBtn.textContent = 'Clear Audit Trail';
    }
  };
}

async function loadAudit(page, silent) {
  initAuditView();
  const p = new URLSearchParams();
  p.set('page', String(page || 1));
  const q = $('#auditQ').value.trim();
  if (q) p.set('q', q);
  if ($('#auditAction').value) p.set('action', $('#auditAction').value);
  if ($('#auditFrom').value) p.set('date_from', $('#auditFrom').value);
  if ($('#auditTo').value) p.set('date_to', $('#auditTo').value);
  try {
    const r = await api('/api/audit?' + p.toString());
    S.auditPage = r.page;
    S.auditPages = r.pages;
    syncAuditAdminUi(r.enabled !== false);
    const selAction = $('#auditAction');
    const cur = selAction.value;
    selAction.innerHTML = '<option value="">All actions</option>' + (r.actions || []).map((a) => `<option value="${esc(a)}">${esc(a)}</option>`).join('');
    selAction.value = cur;
    $('#auditInfo').textContent = `${r.total} log entr${r.total === 1 ? 'y' : 'ies'}`;
    $('#auditPage').textContent = `Page ${r.page} of ${r.pages}`;
    $('#auditPrev').disabled = r.page <= 1;
    $('#auditNext').disabled = r.page >= r.pages;
    const tbody = $('#auditTable tbody');
    if (!r.rows.length) {
      tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:#64748b;font-weight:600;padding:26px">No audit entries match the current filters.</td></tr>';
      return;
    }
    tbody.innerHTML = r.rows.map((h) => {
      const tag = ACTION_TAGS[h.action] || '';
      const ent = h.entity_type === 'sample'
        ? `<button class="link-btn" data-goto-sample="${h.entity_id}" title="Open this sample">sample #${h.entity_id}</button>`
        : `${esc(h.entity_type)}${h.entity_id ? ' #' + h.entity_id : ''}`;
      return `<tr>
        <td style="white-space:nowrap">${esc(h.ts)}</td>
        <td><b>${esc(h.username || 'system')}</b></td>
        <td><span class="pill-tag ${tag}">${esc(h.action)}</span></td>
        <td>${ent}</td>
        <td>${esc(h.summary || '')}</td>
        <td>${esc(h.field || '')}</td>
        <td title="${esc(h.old_value || '')}">${esc(truncate(h.old_value || '', 60))}</td>
        <td title="${esc(h.new_value || '')}">${esc(truncate(h.new_value || '', 60))}</td>
      </tr>`;
    }).join('');
  } catch (e) {
    if (!silent) toast(errText(e), 'error');
  }
}

/* =====================================================================
   RECYCLE BIN VIEW
===================================================================== */

let recycleInitDone = false;
let recycleAll = new Set();

function initRecycleView() {
  if (recycleInitDone) return;
  recycleInitDone = true;
  const bar = $('#view-recycle .actions-bar-inner');
  const restoreBtn = document.createElement('button');
  restoreBtn.className = 'btn'; restoreBtn.id = 'btnRecRestore'; restoreBtn.textContent = '\u21BA Restore Selected';
  const purgeBtn = document.createElement('button');
  purgeBtn.className = 'btn danger'; purgeBtn.id = 'btnRecPurge'; purgeBtn.textContent = '\u2716 Delete Selected Permanently';
  bar.insertBefore(restoreBtn, $('#btnEmptyRecycle'));
  bar.insertBefore(purgeBtn, $('#btnEmptyRecycle'));
  if (!has('samples.restore')) restoreBtn.classList.add('hidden');
  if (!has('samples.purge')) { purgeBtn.classList.add('hidden'); $('#btnEmptyRecycle').classList.add('hidden'); }

  $('#btnRecycleRefresh').onclick = () => loadRecycle();
  $('#btnRecRestore').onclick = async () => {
    const ids = [...S.recycleSelected];
    if (!ids.length) { toast('Select samples to restore first', 'info'); return; }
    try {
      const r = await api('/api/samples/bulk/restore', { method: 'POST', json: { ids } });
      toast(`${r.restored.length} sample(s) restored`, 'success');
      if (r.errors && r.errors.length) toast(r.errors.length + ' sample(s) could not be restored', 'error');
      S.recycleSelected.clear();
      await afterRecycleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
  $('#btnRecPurge').onclick = async () => {
    const ids = [...S.recycleSelected];
    if (!ids.length) { toast('Select samples first', 'info'); return; }
    const ok = await confirmDialog('Delete Permanently',
      `Permanently delete <b>${ids.length}</b> sample(s) with their files, comments and history?<br><br><b style="color:#b91c1c">This cannot be undone.</b>`, 'Delete Permanently', true);
    if (!ok) return;
    try {
      const r = await api('/api/samples/bulk/purge', { method: 'POST', json: { ids } });
      toast(`${r.purged.length} sample(s) permanently deleted`, 'success');
      S.recycleSelected.clear();
      await afterRecycleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
  $('#btnEmptyRecycle').onclick = async () => {
    const ok = await confirmDialog('Empty Recycle Bin',
      `Permanently delete <b>all ${S.recycleRows.length}</b> sample(s) in the Recycle Bin with their files, comments and history?<br><br><b style="color:#b91c1c">This cannot be undone.</b>`, 'Empty Recycle Bin', true);
    if (!ok) return;
    try {
      const r = await api('/api/recycle/empty', { method: 'POST', json: {} });
      toast(`${r.purged.length} sample(s) permanently deleted`, 'success');
      S.recycleSelected.clear();
      await afterRecycleChange();
    } catch (e) { toast(errText(e), 'error'); }
  };
  const table = $('#recycleTable');
  table.querySelector('tbody').addEventListener('click', async (e) => {
    if (e.target.id === 'recAll') {
      if (e.target.checked) S.recycleRows.forEach((r) => recycleAll.add(r.id)); else recycleAll.clear();
      S.recycleSelected = new Set(recycleAll);
      updateRecycleUi();
      return;
    }
    const chk = e.target.closest('.rec-check');
    if (chk) {
      const id = +chk.dataset.id;
      if (chk.checked) recycleAll.add(id); else recycleAll.delete(id);
      S.recycleSelected = new Set(recycleAll);
      updateRecycleUi();
      return;
    }
    const btn = e.target.closest('[data-rec-act]');
    if (!btn) {
      const tr = e.target.closest('tr[data-id]');
      if (tr) {
        const id = +tr.dataset.id;
        if (recycleAll.has(id)) recycleAll.delete(id); else recycleAll.add(id);
        S.recycleSelected = new Set(recycleAll);
        updateRecycleUi();
      }
      return;
    }
    const id = +btn.dataset.id;
    if (btn.dataset.recAct === 'restore') {
      try {
        await api(`/api/samples/${id}/restore`, { method: 'POST', json: {} });
        toast(`Sample #${id} restored`, 'success');
        recycleAll.delete(id);
        S.recycleSelected = new Set(recycleAll);
        await afterRecycleChange();
      } catch (err) { toast(errText(err), 'error'); }
    } else if (btn.dataset.recAct === 'purge') {
      const ok = await confirmDialog('Delete Permanently', `Permanently delete Sample <b>#${id}</b> with its files, comments and history?<br><br><b style="color:#b91c1c">This cannot be undone.</b>`, 'Delete Permanently', true);
      if (!ok) return;
      try {
        await api(`/api/samples/${id}/purge`, { method: 'DELETE' });
        toast(`Sample #${id} permanently deleted`, 'success');
        recycleAll.delete(id);
        S.recycleSelected = new Set(recycleAll);
        await afterRecycleChange();
      } catch (err) { toast(errText(err), 'error'); }
    } else if (btn.dataset.recAct === 'view') {
      switchView('samples');
      openDetail(id);
    }
  });
}

async function loadRecycle(silent) {
  initRecycleView();
  try {
    const r = await api('/api/samples?deleted=1&page_size=500');
    S.recycleRows = r.rows || [];
    S.recycleTotal = r.total != null ? r.total : S.recycleRows.length;
    const ids = new Set(S.recycleRows.map((x) => x.id));
    recycleAll = new Set([...recycleAll].filter((id) => ids.has(id)));
    S.recycleSelected = new Set(recycleAll);
    renderRecycleTable();
  } catch (e) {
    if (!silent) toast(errText(e), 'error');
  }
}

function renderRecycleTable() {
  const table = $('#recycleTable');
  const head = table.querySelector('thead');
  const body = table.querySelector('tbody');
  head.innerHTML = `<tr><th class="sel-cell"><input type="checkbox" id="recAll"></th><th>#</th><th>Product Name</th><th>Batch No</th><th>Stage</th><th>Sample Type</th><th>Status</th><th>Comment</th><th>Deleted By</th><th>Deleted At</th><th>Actions</th></tr>`;
  body.innerHTML = S.recycleRows.map((r) => {
    const color = r.status_color || '#64748b';
    const sel = recycleAll.has(r.id);
    return `<tr data-id="${r.id}" style="--st:#ef4444" class="${sel ? 'selected-row' : ''}">
      <td class="sel-cell"><input type="checkbox" class="rec-check" data-id="${r.id}" ${sel ? 'checked' : ''}></td>
      <td class="muted">#${r.id}</td>
      <td class="prod-cell">${esc(r.product_name)}</td>
      <td class="batch-cell">${esc(r.batch_no)}</td>
      <td>${esc(r.stage)}</td>
      <td>${esc(r.sample_type)}${r.subtype ? ' <span class="sub-cell">(' + esc(r.subtype) + ')</span>' : ''}</td>
      <td>${badgeHtml(r.status_name || r.status_key, color)}</td>
      <td title="${esc(r.comment || '')}">${r.comment ? esc(truncate(r.comment, 40)) : '<span class="muted">\u2014</span>'}</td>
      <td>${esc(r.deleted_by_name || '\u2014')}</td>
      <td style="white-space:nowrap">${esc(r.deleted_at || '\u2014')}</td>
      <td><div class="actions">
        <button class="mini-btn" data-rec-act="view" data-id="${r.id}" title="Open the full sample details">View</button>
        ${has('samples.restore') ? `<button class="mini-btn" data-rec-act="restore" data-id="${r.id}">Restore</button>` : ''}
        ${has('samples.purge') ? `<button class="mini-btn danger" data-rec-act="purge" data-id="${r.id}">Delete Permanently</button>` : ''}
      </div></td>
    </tr>`;
  }).join('');
  $('#recycleEmpty').classList.toggle('hidden', S.recycleRows.length > 0);
  updateRecycleUi();
}

function updateRecycleUi() {
  const n = S.recycleSelected.size;
  const all = $('#recAll');
  if (all) {
    all.checked = S.recycleRows.length > 0 && S.recycleRows.every((r) => S.recycleSelected.has(r.id));
    all.indeterminate = !all.checked && S.recycleRows.some((r) => S.recycleSelected.has(r.id));
  }
  $$('#recycleTable tbody tr').forEach((tr) => {
    const on = S.recycleSelected.has(+tr.dataset.id);
    tr.classList.toggle('selected-row', on);
    const c = tr.querySelector('.rec-check');
    if (c) c.checked = on;
  });
  const b1 = $('#btnRecRestore'), b2 = $('#btnRecPurge');
  if (b1) b1.disabled = n === 0;
  if (b2) b2.disabled = n === 0;
  const t = $('.recycle-title');
  if (t) {
    const tot = S.recycleTotal != null ? S.recycleTotal : S.recycleRows.length;
    const shown = tot > S.recycleRows.length ? ` \u00b7 showing the newest ${S.recycleRows.length}` : '';
    t.textContent = `Deleted samples are kept here with their complete history (${tot} in the bin${shown}${n ? ', ' + n + ' selected' : ''}). Restore them or delete them permanently.`;
  }
}

async function afterRecycleChange() {
  await loadRecycle(true);
  loadSamples(true);
  pollOnce();
}

/* =====================================================================
   HELP VIEW
===================================================================== */

const HELP_SECTIONS = [
  {
    t: '\uD83E\uDDEA Getting Started & Signing In',
    items: [
      '<b>Sign In:</b> every open application window is an independent session. Sign in with your own username and password. Opening the program again starts a second window so several users can work at the same time on the same computer or network share.',
      '<b>Default administrator account:</b> username <code>admin</code>, password <code>admin123</code>. Change this password from <b>Admin &rarr; Users</b> right after the first sign-in.',
      '<b>Tabs:</b> Samples, Chat, Excel Validation, Recycle Bin, Audit Trail, Reports, Admin and Help. Tabs only appear when your role has the permission for them, and they wrap automatically when the window is resized or scaled.',
      '<b>Live pill:</b> the indicator shows whether the local service is reachable and data refresh is working. Sample lists, open details, history, recycle bin, audit trail and chat refresh every few seconds without pressing anything. If the service answers but a data poll fails, the pill says Retrying rather than Offline. Offline appears only after both the poll and the independent health check fail three times; it returns to Live automatically. If the service remains unreachable for about 35 seconds, the window reloads quietly and keeps the sign-in.',
      '<b>Logout:</b> ends your session in this window so another user can sign in.',
    ],
  },
  {
    t: '\uD83D\uDCDD Registering Samples (Receiving Department)',
    items: [
      '<b>Product Name:</b> required. Start typing to pick a product that was registered before from the suggestion list, or type a new one.',
      '<b>Stage of Sample:</b> required. Classifies where the sample comes from &mdash; by default <b>Finished Product</b>, <b>Semi-Finished Product</b>, <b>Process Validation</b> or <b>Bulk</b>. The administrator can add, rename, disable or delete stages.',
      '<b>Sample Type:</b> required. The category of the sample &mdash; by default <b>Production Batch</b>, <b>Process Validation</b> or <b>Hold Time Study</b>. The administrator can add, rename, disable or delete sample types.',
      '<b>Sample Type Detail:</b> shown for types that have sub-details. For <b>Hold Time Study</b> choose <b>Initial Sample</b> or <b>Final Sample</b>; for <b>Process Validation</b> choose <b>Bulk 10 Samples</b>, <b>Bulk Filling</b> or <b>Stripping</b>. It is optional for other types.',
      '<b>Individual batch(es) mode:</b> type one batch number per line (or separate them with commas) to register several separate batches in one go.',
      '<b>Serial range (From &rarr; To) mode:</b> batch numbers are serials, so enter the first serial and the last serial (for example <code>B-1001</code> and <code>B-1005</code>). The program keeps the common prefix and zero-padding and creates every serial in between (B-1001, B-1002 &hellip; B-1005). The preview box shows exactly which batches will be created. Both values must share the same prefix and end with a number, and the range is limited to 2000 batches.',
      '<b>Receiving Date / Receiving Time:</b> when the samples were received. They default to today and the current time.',
      '<b>Comment:</b> optional note written to every sample registered in this operation. It appears in the Comment column, the sample details and the history.',
      '<b>Duplicates:</b> the same Product + Batch cannot be registered twice with the same Stage and Sample Type. Registering the same batch again is allowed when the <b>Stage</b> or the <b>Sample Type</b> (or both) are different &mdash; for example a Hold Time Study final sample of a batch that already exists as a production batch. Skipped batches are listed with the reason after registering.',
      '<b>New samples</b> start in the initial workflow status (by default <b>Registered</b>) and immediately appear in the session of users whose role can see all samples (for example the Finished Product Supervisor).',
    ],
  },
  {
    t: '\uD83D\uDD0E Finding, Filtering and Selecting Samples',
    items: [
      '<b>Search box:</b> matches product name, batch number, status, stage, sample type, type detail, analyst, received date, comment and sample number.',
      '<b>From / To dates:</b> limit the list to samples received between two dates (inclusive).',
      '<b>Stage / Type / Analyst dropdowns:</b> narrow the list by stage, sample type or assigned analyst. "Assigned to me" shows only your samples; "Unassigned" shows samples without an analyst.',
      '<b>Status chips:</b> the coloured chips are the legend of status colours and also the status filter. Click one or more chips to show several statuses at the same time (multi-status filter). The number on each chip is the count for that status. "All statuses" clears the status filter.',
      '<b>Click and drag:</b> press the mouse on a row (or its checkbox) and drag across rows to select many samples at once; press the checkbox column to add/remove. <span class="kbd">Shift</span> + click selects a range. Selected rows stay selected during live refresh.',
      '<b>Click a row</b> to open its details in the side panel. Click the green <b>XLS n</b> or red <b>PDF n</b> chips to jump straight to the COA or Sample Chart files.',
      '<b>Columns button:</b> choose which columns are visible in the table. The choice is remembered on this Windows profile. Administrator-defined custom columns appear in the list too.',
      '<b>Refresh button:</b> forces an immediate reload; normally the list refreshes by itself.',
    ],
  },
  {
    t: '\u2699 Sample Details Panel',
    items: [
      '<b>Panel size &amp; location:</b> drag the splitter between the table and the panel to resize it. Use the buttons in the panel header to dock it on the <b>right</b>, dock it at the <b>bottom</b>, or <b>collapse</b> it. The layout is remembered.',
      '<b>Workflow buttons:</b> the coloured buttons at the top of the panel are the status changes allowed for this sample with your permissions. A greyed button shows why it cannot be used right now (for example "Assign an analyst first" or "Upload at least one COA first").',
      '<b>Edit Fields:</b> change the sample data. You only see the fields you are permitted to edit.',
      '<b>Assign Analyst:</b> give the sample to an analyst; it then appears in that analyst\'s session.',
      '<b>Sample Information:</b> stage, type, type detail, status, received date/time, assigned analyst and who assigned it, who reviewed it, who approved it and when, who registered it, last update, the latest comment and all custom column values.',
      '<b>Comments:</b> a comment thread per sample. Adding a comment also updates the latest comment shown in the table and is written to the history.',
      '<b>History:</b> every change to the sample (status changes, edits with old and new values, file uploads/replacements/deletions, comments, assignments, deletion) with the exact time and user.',
    ],
  },
  {
    t: '\uD83D\uDD04 Workflow & Statuses',
    items: [
      '<b>Default flow:</b> Registered &rarr; Received &rarr; Pending &rarr; (assigned to analyst) &rarr; Ongoing &rarr; (analyst uploads COA) &rarr; Completed &rarr; Reviewed &rarr; Approved.',
      '<b>Registered:</b> set automatically when the Receiving Analyst registers the sample.',
      '<b>Received:</b> the Finished Product Supervisor receives the samples; they appear automatically in her session.',
      '<b>Pending:</b> the supervisor marks the sample as pending (for example while waiting for something) before or after assigning it.',
      '<b>Assign:</b> the supervisor assigns the sample to an analyst. Assigned samples appear in the analyst\'s session.',
      '<b>Ongoing:</b> the analyst starts working on the sample. Requires an assigned analyst.',
      '<b>Completed:</b> the analyst finishes and uploads the COA first (at least one COA file is required).',
      '<b>Reviewed:</b> the supervisor reviews the completed sample and can add a comment. The supervisor who clicks Review is recorded as "Reviewed By" with the time.',
      '<b>Approved:</b> the Section Head approves a reviewed sample. The Section Head is recorded as "Approved By" with the time.',
      '<b>Revise / Return:</b> the supervisor or Section Head can send a sample back to In Progress or Pending with a required comment describing the problem.',
      '<b>OOS:</b> can be set from any status by the supervisor or Section Head. A comment is mandatory.',
      '<b>Awaiting:</b> can be set from any status by the supervisor or Section Head. A comment is mandatory.',
      '<b>Status colours:</b> each status has its own colour, used on the table row edge, the status badge and the filter chips. The administrator can change colours, add new statuses and add or remove workflow transitions in <b>Admin &rarr; Workflow</b>.',
    ],
  },
  {
    t: '\u270F Bulk Actions',
    items: [
      '<b>Selecting:</b> drag across rows or tick the checkboxes. The counter shows how many samples are selected.',
      '<b>Edit:</b> change the same field on all selected samples. Tick "Change" next to each field you want to apply. Fields you cannot edit are hidden.',
      '<b>Status:</b> shows only the workflow actions that are allowed for every selected sample and permitted for you, then applies the action (with one shared comment if required) to all of them.',
      '<b>Assign:</b> assign all selected samples to one analyst.',
      '<b>Comment:</b> add the same comment to all selected samples.',
      '<b>Delete:</b> move all selected samples to the Recycle Bin (they can be restored).',
    ],
  },
  {
    t: '\uD83D\uDCC1 COA & Sample Chart Files',
    items: [
      '<b>COA files:</b> Certificate of Analysis spreadsheets. Multiple files per sample are allowed. Allowed formats: Excel <code>.xlsx</code>, <code>.xlsm</code>, <code>.xls</code> or <code>.csv</code>.',
      '<b>Sample Chart files:</b> chromatograms / charts in <code>.pdf</code> format. Multiple files per sample are allowed.',
      '<b>Upload:</b> use the <b>+ Upload</b> button in the COA or Sample Charts section of the detail panel. You can choose several files at once. Anyone with the upload permission (including any analyst for COA) can upload.',
      '<b>Preview / Open:</b> COA spreadsheets can be previewed inside the program (first 5 sheets, 250 rows, 30 columns). PDF charts open in the built-in PDF viewer.',
      '<b>Download:</b> downloads the file using the native Windows Save dialog.',
      '<b>Replace:</b> uploads a new version of the file; the old file is kept as an inactive earlier version and the version number increases.',
      '<b>Delete:</b> removes the file and records the deletion in the sample history.',
      '<b>Table columns:</b> the COA and Charts columns show how many active files each sample has.',
    ],
  },
  {
    t: '\uD83D\uDCC4 Excel Sheet Validation',
    items: [
      '<b>Purpose:</b> a separate section for the product Excel Sheet Validation files. Each product has its own folder of validation files, kept independently from the samples list.',
      '<b>Who can use it:</b> the <b>Finished Product Supervisor</b> and <b>Section Head</b> roles have all Validation permissions by default. The administrator can grant or remove them for any role in <b>Admin &rarr; Roles &amp; Permissions</b> (group "Validation"), or per user in <b>Admin &rarr; Users &rarr; Permissions</b>.',
      '<b>Register a product:</b> open the <b>Excel Validation</b> tab, press <b>+ Register Product</b> and type the product name. Product names are unique (case-insensitive). Use <b>Rename</b> to correct the name.',
      '<b>Upload files:</b> select a product and press <b>Upload Files</b>. You can select several files at once. Allowed formats: <b>Excel</b> (<code>.xlsx</code>, <code>.xlsm</code>, <code>.xls</code>, <code>.csv</code>) or <b>PDF</b> (<code>.pdf</code>). A product can hold any number of files.',
      '<b>Download:</b> saves the file through the native Windows Save dialog.',
      '<b>Replace:</b> uploads a new file in place of an existing one (the old file is removed).',
      '<b>Delete:</b> removes a single file, or <b>Delete Product</b> removes the product together with all of its files (with confirmation).',
      '<b>Permissions:</b> <code>validation.view</code> (open the tab), <code>validation.upload</code> (register/rename products, upload files), <code>validation.replace</code> (replace files), <code>validation.delete</code> (delete files and products), <code>validation.download</code> (download files).',
      '<b>Storage &amp; backup:</b> validation files are stored in <code>FinishedProductWF_Data\\uploads\\validation\\</code> and are included in every backup archive. All actions are recorded in the Audit Trail.',
    ],
  },
  {
    t: '\uD83D\uDCCA Reports, PDF Export & Report Designer',
    items: [
      '<b>Export Viewed PDF:</b> exports the samples currently shown in the table with the current search and filters applied.',
      '<b>Export Selected PDF:</b> exports only the ticked / selected samples.',
      '<b>Export dialog:</b> choose the report template, press <b>Preview PDF</b> to view it inside the program, then <b>Export PDF</b> to save it through the native Windows Save dialog.',
      '<b>Print style:</b> all report text is printed in <b>bold black</b> for clear printing and filing. Reports include the title, generated-by line, scope, filter description, status summary, the sample table, and per-sample details (comments, file names, history) when enabled.',
      '<b>Report Designer (Reports tab):</b> create specialised reports. Set the template name, report title, subtitle, extra note, paper size (A4 / A3 / Letter), orientation, table font size, logo on/off, running header left/right, running footer, which content blocks to print (generated line, status summary, per-sample details, comments, files, history) and which table columns to include.',
      '<b>Templates:</b> New Template, Duplicate and Delete (the built-in template can be edited but not deleted). Save stores the template for everyone. Preview uses the current unsaved settings against the currently viewed samples.',
      '<b>Permissions:</b> report.export allows exporting; report.designer allows creating/editing templates.',
    ],
  },
  {
    t: '\uD83D\uDCDC Audit Trail & History',
    items: [
      '<b>Per-sample history:</b> shown in the details panel History section &mdash; every change to that sample with time and user.',
      '<b>Audit Trail tab:</b> the complete log of the system: logins, sample registration and edits (with old and new values), status changes, comments, file uploads/replacements/deletions, line deletions and restores, user/role/permission changes, workflow and type changes, appearance changes, backup and restore operations.',
      '<b>Filters:</b> search text, action type, date range. Click the sample number in the Entity column to open that sample. Use Previous / Next to move between pages (100 entries per page).',
      '<b>Audit trail on / off (administrator only):</b> the <b>Audit trail recording</b> switch at the top of the Audit Trail tab turns recording on or off for everyone. While it is off no new audit entries are written (existing entries remain visible and a banner reminds you that recording is off). The switch is visible and accepted only for Administrator accounts.',
      '<b>Clear Audit Trail:</b> the red <b>Clear Audit Trail</b> button permanently deletes all audit trail records, including the per-sample history shown in sample details and reports. It is available to Administrator accounts and to any role or person the administrator grants the <code>audit.clear</code> permission. It requires typing <code>CLEAR AUDIT TRAIL</code> plus your password. When recording is on, the clear operation itself is recorded; this cannot be undone.',
    ],
  },
  {
    t: '\uD83D\uDDD1 Recycle Bin',
    items: [
      '<b>Deleting a sample</b> does not destroy it: it moves to the Recycle Bin with its files, comments and history kept intact.',
      '<b>Restore:</b> returns the sample to the normal list exactly as it was.',
      '<b>Delete Permanently:</b> destroys the sample, its files, comments and its history. This cannot be undone. Requires the purge permission.',
      '<b>Empty Recycle Bin:</b> permanently deletes every sample in the bin.',
      '<b>View:</b> opens the sample in the details panel so you can inspect it before restoring or purging.',
      'The deletion itself (who deleted it and when) is always recorded in the Audit Trail.',
    ],
  },
  {
    t: '\uD83D\uDCAC Chat',
    items: [
      '<b>Chat on / off (administrator only):</b> the <b>Chat enabled</b> switch at the top of the Chat tab turns chat on or off for <b>everyone</b>. While it is off nobody can open chats or send messages (existing messages are kept and reappear when chat is turned back on), and a banner reminds users. Only Administrator accounts see and can use this switch; every change is written to the Audit Trail.',
      '<b>Who can use chat:</b> besides the global switch, the administrator controls access per role (<b>Admin &rarr; Roles</b>) and per person (<b>Admin &rarr; Users &rarr; Permissions</b>) using the chat permissions: <code>chat.use</code> (open the Chat section), <code>chat.general</code> (General room), <code>chat.private</code> (private one-to-one chats) and <code>chat.moderate</code> (delete any message). A user needs <code>chat.use</code> plus general and/or private; a per-person deny always wins.',
      '<b>General chat:</b> a group conversation for all users allowed to use the general chat.',
      '<b>Private chat:</b> one-to-one conversation with any other user. Only the two participants can read it.',
      '<b>Unread counter:</b> the Chat tab badge shows the total number of unread messages; each conversation shows its own counter.',
      '<b>Notifications:</b> new messages raise a pop-up notification in the corner &mdash; click it to open the conversation.',
      '<b>Sending:</b> type a message and press <span class="kbd">Enter</span> (use <span class="kbd">Shift</span>+<span class="kbd">Enter</span> for a new line).',
      '<b>Moderation:</b> everyone can delete their own messages; users with the chat.moderate permission can delete any message.',
    ],
  },
  {
    t: '\uD83D\uDC65 Admin &rarr; Users',
    items: [
      '<b>Create user:</b> username (2&ndash;32 characters: letters, numbers, dot, dash, underscore), full name, password, role and avatar colour.',
      '<b>Edit:</b> change full name, role, avatar colour, upload or remove a profile photo, activate / deactivate the account, and change the password.',
      '<b>Personal permissions (cross-role overrides):</b> the "Permissions" button on a user opens the full permission list. Ticked items marked "extra" are granted to this user on top of the role; items marked "denied" are removed from this user even if the role allows them. This lets you control permissions individually per person, regardless of role.',
      '<b>Deactivate:</b> blocks sign-in immediately and ends the user\'s open sessions, but keeps the account and its history.',
      '<b>Delete user:</b> choose <b>Keep username history</b> (the account is deactivated and removed from lists, while its username stays in the audit history) or <b>Purge account</b> (removes the account record and clears references to it; optionally also erases its audit log entries).',
      '<b>Protections:</b> you cannot deactivate or delete yourself, and the last active Administrator cannot be deactivated, deleted or moved to another role.',
      '<b>Administrator role:</b> roles flagged as Administrator always have every permission, including any status or feature added later.',
    ],
  },
  {
    t: '\uD83D\uDD10 Admin &rarr; Roles & Permissions',
    items: [
      '<b>Roles:</b> Receiving Analyst, Finished Product Supervisor, Analyst, Section Head and Administrator are built in (editable permissions, cannot be renamed or deleted). Use <b>New Role</b> to create any additional position with exactly the permissions you choose.',
      '<b>Permission groups:</b> Samples (view all, create, delete, restore, purge, view/edit fields, assign analyst), Workflow (each status change and every status added later), Files (upload COA, upload chart, download, replace, delete), Validation (open the Excel Sheet Validation section, download, upload, replace, delete), Reports (export, designer), Chat (use chat, general, private, delete any message), Audit (view, clear audit trail), Admin (users, roles, workflow, types, columns, appearance, backup).',
      '<b>Editing a role:</b> open the role and tick / untick permissions, then Save. Changes apply to all users with that role at their next action (effective permissions are recalculated on every request).',
      '<b>samples.view.all off:</b> a user then sees only samples assigned to them or registered by them.',
    ],
  },
  {
    t: '\uD83D\uDD00 Admin &rarr; Workflow (Statuses & Transitions)',
    items: [
      '<b>Statuses:</b> add a new status with its name and colour. Every new status gets its own permission (<code>status.to.&lt;key&gt;</code>) that you can grant to roles or users. Edit names/colours/order at any time; mark a status as the initial status used for new registrations. A status that is in use by samples cannot be deleted.',
      '<b>Transitions:</b> the workflow actions. Each transition has a From status (or "Any status" for actions like OOS / Awaiting), a To status, an action label (the button text), the permission required, and options: <b>requires comment</b>, <b>requires assignee</b>, <b>requires COA</b>, <b>records reviewer</b> (writes Reviewed By/At), <b>records approver</b> (writes Approved By/At). Transitions can be deactivated instead of deleted.',
      '<b>Combining / editing the workflow:</b> add, edit, reorder or remove transitions to design any flow you need. Examples: add a direct "Approved &rarr; Archived" action, allow "Reviewed &rarr; Ongoing" for rework, or create an entirely new status with your own actions.',
    ],
  },
  {
    t: '\uD83D\uDCE6 Admin &rarr; Stages, Sample Types & Custom Columns',
    items: [
      '<b>Stages:</b> add, rename, disable or delete sample stages. Renaming updates existing samples; a stage that is in use is disabled instead of deleted so history stays intact.',
      '<b>Sample Types &amp; details:</b> add, rename, disable or delete sample types. Under each type manage its details (subtypes) &mdash; for example Hold Time Study &rarr; Initial Sample / Final Sample, Process Validation &rarr; Bulk 10 Samples / Bulk Filling / Stripping. You can add new details to any type.',
      '<b>Custom columns:</b> add your own data columns (text, number, date, select list or long text). The key is generated automatically. Values are entered in the sample Edit dialog and can be shown in the table (Columns button / "Show in table") and included in PDF reports.',
    ],
  },
  {
    t: '\uD83C\uDFA8 Admin &rarr; Appearance',
    items: [
      '<b>Application name:</b> the name shown in the top bar, login screen, window title and report default footer. Default: "Finished Product Samples Work Flow".',
      '<b>Logo:</b> upload your own logo (PNG or JPG). It replaces the default flask logo in the top bar, on the login screen and in PDF report headers. Reset removes the custom logo.',
      '<b>Background image:</b> upload a photo or image used as the background of the program and login screen. Reset removes it.',
      '<b>Status colours:</b> changed in Admin &rarr; Workflow.',
      '<b>Avatar colour / photo:</b> set per user in Admin &rarr; Users.',
    ],
  },
  {
    t: '\uD83D\uDCBE Data Location, Backup & Restore',
    items: [
      '<b>Data beside the application:</b> all data is stored in the folder <code>FinishedProductWF_Data</code> next to the program file: the database <code>fpwf.db</code>, uploaded COA and Sample Chart files, branding images, avatars, backups and the window profile.',
      '<b>Moving the application:</b> if you move the program file to another folder, the next time it opens it detects the new location and automatically copies the previous data folder next to the program, then continues working there. This happens every time the program is moved.',
      '<b>Automatic backup:</b> a .zip archive containing the database, COA files and charts is created periodically. Set the period in <b>Admin &rarr; Data &amp; Backup</b> as a number of hours, days, weeks, months or years (0 turns automatic backup off; for example 12 hours, 7 days, 2 weeks, 1 month or 1 year), and how many archives to keep. The next automatic backup date and time is shown at the top of the Automatic Backup card.',
      '<b>Backup now:</b> creates an archive immediately.',
      '<b>Download / Copy archive:</b> download any archive to a USB drive or network folder for safekeeping.',
      '<b>Restore:</b> restore from any archive in the list, or upload an archive from another computer / older backup. A safety archive of the current state is created automatically before restoring.',
      '<b>Import archive:</b> copies an archive file into the backup library without restoring it.',
      '<b>Factory Reset (administrators only):</b> the red <b>Factory Reset</b> button at the bottom of <b>Admin &rarr; Data &amp; Backup</b> erases <b>all</b> application data: samples, uploaded COA / chart / validation / avatar / branding files, users, roles, chat, audit trail, backups and settings. The database is recreated fresh with the default administrator account <code>admin</code> / <code>admin123</code>, and everyone is signed out. The button is visible and accepted only for administrator accounts, and requires typing the confirmation phrase <code>DELETE ALL DATA</code> plus the administrator password. This cannot be undone.',
    ],
  },
  {
    t: '\u00A9 About, Copyright &amp; Protection',
    items: [
      '<b>Application:</b> {{app_name}} &mdash; version {{version}}. The same version is shown at the bottom of the sign-in screen and as <b>File version</b> in the program file\'s Properties &rarr; Details (1.1.3 = multi-window build that repairs the shared database index automatically if several windows leave it out of step, and closes a window stuck on the loading screen cleanly so no temporary-folder warning appears).',
      '<b>Copyright:</b> {{copyright}} &mdash; {{copyright_notice}}.',
      '<b>Permanent notice:</b> the copyright notice is built into the protected program code. It is shown on the login screen, the top bar, this Help page and in the footer of every PDF report, and it <b>cannot be edited, changed or removed</b> by any user, role or administrator.',
      '<b>Locked code:</b> the program verifies its own code and interface files on every start and before serving pages. If any protected file is modified outside the owner build tool, the application refuses to start or serve the modified file.',
    ],
  },
];

let helpInitDone = false;
let helpResolved = [];

function resolveHelp() {
  const p = S.pub || {};
  const vars = {
    app_name: p.app_name || 'Finished Product Samples Work Flow',
    version: p.version || '1.0.0',
    copyright: p.copyright || '\u00a9 Abdo',
    copyright_notice: p.copyright_notice || 'Copyright \u00a9 Abdo \u2014 All rights reserved.',
  };
  const sub = (text) => String(text).replace(/\{\{(\w+)\}\}/g, (m, k) => (k in vars ? vars[k] : m));
  return HELP_SECTIONS.map((sec) => ({ t: sub(sec.t), items: sec.items.map(sub) }));
}

function renderHelp() {
  const box = $('#helpBody');
  if (!box) return;
  if (!helpInitDone) {
    helpInitDone = true;
    helpResolved = resolveHelp();
    box.innerHTML = helpResolved.map((sec, i) => `
      <details class="help-section" data-idx="${i}" ${i < 2 ? 'open' : ''}>
        <summary>${sec.t}</summary>
        <div class="help-items">${sec.items.map((it) => `<div class="help-item">${it}</div>`).join('')}</div>
      </details>`).join('');
    $('#helpSearch').addEventListener('input', filterHelp);
  }
  filterHelp();
}

function filterHelp() {
  const q = ($('#helpSearch').value || '').trim().toLowerCase();
  $$('#helpBody .help-section').forEach((d) => {
    const sec = helpResolved[+d.dataset.idx] || { t: '', items: [] };
    if (!q) {
      d.style.display = '';
      d.querySelectorAll('.help-item').forEach((it) => { it.style.display = ''; });
      return;
    }
    let any = false;
    d.querySelectorAll('.help-item').forEach((it, j) => {
      const hit = (sec.items[j] || '').replace(/<[^>]+>/g, ' ').toLowerCase().includes(q);
      it.style.display = hit ? '' : 'none';
      if (hit) any = true;
    });
    if (sec.t.toLowerCase().includes(q)) { d.querySelectorAll('.help-item').forEach((it) => { it.style.display = ''; }); any = true; }
    d.style.display = any ? '' : 'none';
    if (any) d.open = true;
  });
}
