'use strict';

/* =====================================================================
   ADMIN CONSOLE
===================================================================== */

const ADMIN_TABS = [
  { id: 'users', label: '\uD83D\uDC65 Users', perm: 'admin.users' },
  { id: 'roles', label: '\uD83D\uDD10 Roles & Permissions', perm: 'admin.roles' },
  { id: 'workflow', label: '\uD83D\uDD00 Workflow', perm: 'admin.workflow' },
  { id: 'types', label: '\uD83D\uDCE6 Stages & Types', perm: 'admin.types' },
  { id: 'columns', label: '\uD83D\uDCCB Custom Columns', perm: 'admin.columns' },
  { id: 'appearance', label: '\uD83C\uDFA8 Appearance', perm: 'admin.appearance' },
  { id: 'data', label: '\uD83D\uDCBE Data & Backup', perm: 'admin.backup' },
];

const AVATAR_COLORS = ['#2563eb', '#0d9488', '#7c3aed', '#db2777', '#ea580c', '#ca8a04', '#16a34a', '#dc2626', '#0891b2', '#475569'];

function renderAdmin(tab) {
  const allowed = ADMIN_TABS.filter((t) => has(t.perm));
  if (!allowed.length) {
    $('#adminSubtabs').innerHTML = '';
    $('#adminBody').innerHTML = '<div class="card admin-card">You do not have permission to administer any section.</div>';
    return;
  }
  if (!allowed.some((t) => t.id === tab)) tab = allowed[0].id;
  S.adminTab = tab;
  $('#adminSubtabs').innerHTML = allowed.map((t) => `<button class="admin-subtab ${t.id === tab ? 'on' : ''}" data-atab="${t.id}" type="button">${t.label}</button>`).join('');
  $$('#adminSubtabs .admin-subtab').forEach((b) => { b.onclick = () => renderAdmin(b.dataset.atab); });
  const body = $('#adminBody');
  body.onclick = null;
  body.innerHTML = '<div class="card admin-card"><div class="muted" style="font-weight:600">Loading...</div></div>';
  const map = {
    users: renderAdminUsers, roles: renderAdminRoles, workflow: renderAdminWorkflow, types: renderAdminTypes,
    columns: renderAdminColumns, appearance: renderAdminAppearance, data: renderAdminData,
  };
  map[tab]();
}

function pill(text, cls) {
  return `<span class="pill-tag ${cls || ''}">${text}</span>`;
}

function adminAvatarHtml(u, size) {
  const st = size || 32;
  if (u.avatar_photo) {
    return `<span class="avatar" style="width:${st}px;height:${st}px;font-size:${Math.round(st * 0.42)}px;background-image:url('/api/media/avatar/${esc(u.avatar_photo)}')"></span>`;
  }
  return `<span class="avatar" style="width:${st}px;height:${st}px;font-size:${Math.round(st * 0.42)}px;background:${esc(u.avatar_color || '#64748b')}">${esc((u.full_name || u.username || '?').trim().charAt(0).toUpperCase())}</span>`;
}

async function loadPermGroups() {
  if (!S.adminPermGroups) {
    const r = await api('/api/admin/permissions');
    S.adminPermGroups = r.groups || [];
    S.adminPermsFlat = [];
    S.adminPermGroups.forEach((g) => g.permissions.forEach((p) => S.adminPermsFlat.push({ key: p.key, label: p.label, group: g.group })));
  }
  return S.adminPermGroups;
}

async function refreshMetaQuiet() {
  try {
    S.meta = await api('/api/meta');
  } catch (e) { /* ignore */ }
}

/* =====================================================================
   USERS
===================================================================== */

async function fetchAdminUsers() {
  const r = await api('/api/admin/users');
  S.adminUsers = r.users || [];
  return S.adminUsers;
}

async function fetchAdminRoles() {
  const r = await api('/api/admin/roles');
  S.adminRoles = r.roles || [];
  return S.adminRoles;
}

async function renderAdminUsers() {
  let users;
  try {
    const res = await Promise.all([fetchAdminUsers(), fetchAdminRoles()]);
    users = res[0];
  } catch (e) {
    $('#adminBody').innerHTML = `<div class="card admin-card"><div class="err-list">${esc(errText(e))}</div></div>`;
    return;
  }
  const body = $('#adminBody');
  const rows = users.map((u) => {
    const statusPill = u.deleted ? pill('Deleted', 'red') : (u.active ? pill('Active', 'green') : pill('Inactive', 'amber'));
    const overrides = (u.extra_permissions || []).length || (u.denied_permissions || []).length
      ? ` ${pill('+' + (u.extra_permissions || []).length + ' / \u2212' + (u.denied_permissions || []).length + ' personal', 'amber')}`
      : '';
    return `<tr>
      <td>${adminAvatarHtml(u)}</td>
      <td><b>${esc(u.username)}</b></td>
      <td>${esc(u.full_name || '')}</td>
      <td>${esc(u.role_name)}${u.role_is_admin ? ' ' + pill('Administrator', 'blue') : ''}</td>
      <td>${statusPill}</td>
      <td>${u.role_is_admin ? 'All permissions' : u.permissions.length + ' permission(s)'}${overrides}</td>
      <td style="white-space:nowrap">${esc(u.last_login || '\u2014')}</td>
      <td><div class="actions">
        <button class="btn small" data-uact="edit" data-uid="${u.id}" title="Edit name, role and colour">Edit</button>
        <button class="btn small" data-uact="perms" data-uid="${u.id}" title="Personal permission overrides (cross-role)">Permissions</button>
        <button class="btn small" data-uact="password" data-uid="${u.id}">Password</button>
        <button class="btn small" data-uact="avatar" data-uid="${u.id}" title="Avatar colour or photo">Avatar</button>
        <button class="btn small" data-uact="toggle" data-uid="${u.id}">${u.active ? 'Deactivate' : 'Activate'}</button>
        <button class="btn small danger" data-uact="delete" data-uid="${u.id}">Delete</button>
      </div></td>
    </tr>`;
  }).join('');
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83D\uDC65 Users</h3>
        <button class="btn primary" id="btnNewUser">&#43; New User</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Create accounts, set roles, activate / deactivate, reset passwords and control permissions per person.</span>
      </div>
      <div style="overflow:auto">
        <table class="admin-table">
          <thead><tr><th></th><th>Username</th><th>Full Name</th><th>Role</th><th>Status</th><th>Permissions</th><th>Last Login</th><th>Actions</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="8" class="muted">No users found.</td></tr>'}</tbody>
        </table>
      </div>
      <div class="hint-box" style="margin-top:10px"><b>Personal permissions:</b> the <b>Permissions</b> button opens the full list for a single user. "Allow" grants a permission on top of the role (cross-role override), "Deny" removes a permission the role would otherwise give. <b>Delete</b> lets you keep the username history or purge the account.</div>
    </div>`;
  $('#btnNewUser').onclick = () => openUserFormModal(null);
  body.onclick = (e) => {
    const btn = e.target.closest('[data-uact]');
    if (!btn) return;
    const u = users.find((x) => x.id === +btn.dataset.uid);
    if (!u) return;
    const act = btn.dataset.uact;
    if (act === 'edit') openUserFormModal(u);
    else if (act === 'perms') openUserPermsModal(u);
    else if (act === 'password') openUserPasswordModal(u);
    else if (act === 'avatar') openUserAvatarModal(u);
    else if (act === 'toggle') toggleUserActive(u);
    else if (act === 'delete') openUserDeleteModal(u);
  };
}

function roleOptionsHtml(selectedId) {
  return (S.adminRoles || []).map((r) => `<option value="${r.id}" ${r.id === selectedId ? 'selected' : ''}>${esc(r.name)}${r.is_admin ? ' (Administrator)' : ''}</option>`).join('');
}

function colorSwatchesHtml(selected) {
  return `<div class="color-swatches" id="colorSwatches">` + AVATAR_COLORS.map((c) =>
    `<span class="color-swatch ${c === selected ? 'on' : ''}" data-color="${c}" style="background:${c}" title="${c}"></span>`).join('') + `</div>`;
}

function bindColorPicker(root, initial) {
  const txt = root.querySelector('#colorText');
  const sw = root.querySelector('#colorSwatches');
  if (!txt) return;
  if (sw) {
    sw.addEventListener('click', (e) => {
      const s = e.target.closest('.color-swatch');
      if (!s) return;
      txt.value = s.dataset.color;
      sw.querySelectorAll('.color-swatch').forEach((x) => x.classList.toggle('on', x === s));
    });
  }
}

function openUserFormModal(u) {
  const isNew = !u;
  const color = u ? (u.avatar_color || '#2563eb') : '#2563eb';
  const body = `
    <div class="form-grid cols-2">
      <div class="field"><label>Username <span class="hint">${isNew ? '2-32 chars: letters, numbers, . _ -' : 'cannot be changed'}</span></label>
        <input id="uUsername" value="${esc(u ? u.username : '')}" ${isNew ? '' : 'disabled'} autocomplete="off"></div>
      <div class="field"><label>Full Name</label><input id="uFullName" value="${esc(u ? u.full_name : '')}" autocomplete="off"></div>
      ${isNew ? `<div class="field"><label>Password <span class="hint">at least 4 characters</span></label><input id="uPassword" type="password" autocomplete="new-password"></div>` : ''}
      <div class="field"><label>Role</label><select id="uRole">${roleOptionsHtml(u ? u.role_id : 0)}</select></div>
      <div class="field" style="grid-column:1/-1"><label>Avatar Colour <span class="hint">used for the initials avatar when no photo is set</span></label>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">${colorSwatchesHtml(color)}<input id="colorText" value="${esc(color)}" style="width:110px" maxlength="7"></div></div>
    </div>
    <div class="err-list hidden" id="uErr"></div>`;
  const m = openModal({
    title: isNew ? 'New User' : 'Edit User: ' + u.username, size: 'md', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">${isNew ? 'Create User' : 'Save Changes'}</button>`,
  });
  bindColorPicker(m.bodyEl, color);
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const err = $('#uErr');
    const payload = {
      full_name: $('#uFullName').value.trim(),
      role_id: +$('#uRole').value,
      avatar_color: $('#colorText').value.trim(),
    };
    try {
      if (isNew) {
        payload.username = $('#uUsername').value.trim();
        payload.password = $('#uPassword').value;
        await api('/api/admin/users', { method: 'POST', json: payload });
        toast('User created: ' + payload.username, 'success');
      } else {
        await api('/api/admin/users/' + u.id, { method: 'PUT', json: payload });
        toast('User updated', 'success');
      }
      m.close();
      await refreshMetaQuiet();
      renderAdminUsers();
    } catch (e) {
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
  setTimeout(() => { const el = isNew ? $('#uUsername') : $('#uFullName'); if (el) el.focus(); }, 50);
}

async function openUserPermsModal(u) {
  let groups;
  try { groups = await loadPermGroups(); } catch (e) { toast(errText(e), 'error'); return; }
  await refreshMetaQuiet();
  const role = (S.adminRoles || []).find((r) => r.id === u.role_id) || {};
  const roleIsAdmin = !!role.is_admin;
  const rolePerms = new Set(role.permissions || []);
  const extra = new Set(u.extra_permissions || []);
  const denied = new Set(u.denied_permissions || []);
  const modeOf = (k) => (extra.has(k) ? 'allow' : (denied.has(k) ? 'deny' : 'default'));
  const isEff = (k, mode) => roleIsAdmin ? true : (mode === 'deny' ? false : (rolePerms.has(k) || mode === 'allow'));
  const groupHtml = groups.map((g) => `
    <div class="perm-group">
      <h5>${esc(g.group)}</h5>
      ${g.permissions.map((p) => {
        const mode = modeOf(p.key);
        const eff = isEff(p.key, mode);
        const inRole = rolePerms.has(p.key);
        return `<div class="perm-row" data-prow="${esc(p.key)}" data-inrole="${inRole ? 1 : 0}">
          <span class="p-label">${esc(p.label)} <span class="p-key">${esc(p.key)}${inRole ? ' \u00B7 in role' : ''}</span></span>
          <span class="pill-tag ${eff ? 'green' : 'red'} p-eff">${eff ? 'Allowed' : 'Denied'}</span>
          <select class="perm-sel" data-key="${esc(p.key)}" style="padding:3px 6px;font-size:12px" ${roleIsAdmin ? 'disabled' : ''}>
            <option value="default" ${mode === 'default' ? 'selected' : ''}>Role default${inRole ? ' (allowed)' : ' (not allowed)'}</option>
            <option value="allow" ${mode === 'allow' ? 'selected' : ''}>Allow for this user (+)</option>
            <option value="deny" ${mode === 'deny' ? 'selected' : ''}>Deny for this user (\u2212)</option>
          </select>
        </div>`;
      }).join('')}
    </div>`).join('');
  const body = `
    <div class="modal-msg" style="margin-bottom:10px">
      <b>${esc(u.full_name || u.username)}</b> (${esc(u.username)}) &mdash; role: <b>${esc(u.role_name)}</b>.
      <div class="muted" style="margin-top:3px">Effective permissions: <b>${u.permissions.length}</b>. Overrides below apply to this user only, whatever their role is.</div>
    </div>
    ${roleIsAdmin ? '<div class="hint-box" style="margin-bottom:10px">This user has an <b>Administrator</b> role, which always grants every permission (including permissions for statuses and features added later). Overrides are not needed.</div>' : ''}
    <div class="perm-groups">${groupHtml}</div>
    <div class="err-list hidden" id="upErr"></div>`;
  const m = openModal({
    title: 'Personal Permissions \u2014 ' + u.username, size: 'xl', body,
    footer: `<button class="btn left" data-act="reset" type="button" ${roleIsAdmin ? 'disabled' : ''}>Clear All Overrides</button>
             <button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button" ${roleIsAdmin ? 'disabled' : ''}>Save Permissions</button>`,
  });
  m.bodyEl.addEventListener('change', (e) => {
    const sel = e.target.closest('.perm-sel');
    if (!sel) return;
    const row = sel.closest('.perm-row');
    const inRole = row.dataset.inrole === '1';
    const mode = sel.value;
    const eff = mode === 'deny' ? false : (inRole || mode === 'allow');
    const tag = row.querySelector('.p-eff');
    tag.textContent = eff ? 'Allowed' : 'Denied';
    tag.className = 'pill-tag p-eff ' + (eff ? 'green' : 'red');
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="reset"]').onclick = () => {
    $$('.perm-sel', m.bodyEl).forEach((s) => {
      s.value = 'default';
      const row = s.closest('.perm-row');
      const eff = row.dataset.inrole === '1';
      const tag = row.querySelector('.p-eff');
      tag.textContent = eff ? 'Allowed' : 'Denied';
      tag.className = 'pill-tag p-eff ' + (eff ? 'green' : 'red');
    });
  };
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const extraList = [], deniedList = [];
    $$('.perm-sel', m.bodyEl).forEach((s) => {
      if (s.value === 'allow') extraList.push(s.dataset.key);
      else if (s.value === 'deny') deniedList.push(s.dataset.key);
    });
    try {
      await api('/api/admin/users/' + u.id, { method: 'PUT', json: { extra_permissions: extraList, denied_permissions: deniedList } });
      m.close();
      toast('Personal permissions saved for ' + u.username, 'success');
      await refreshMetaQuiet();
      renderAdminUsers();
    } catch (e) {
      const err = $('#upErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

function openUserPasswordModal(u) {
  const body = `
    <div class="modal-msg" style="margin-bottom:10px">Set a new password for <b>${esc(u.username)}</b> (${esc(u.full_name || '')}). The user\'s open sessions will be signed out.</div>
    <div class="field"><label>New Password <span class="hint">at least 4 characters</span></label><input id="pw1" type="password" autocomplete="new-password"></div>
    <div class="field"><label>Confirm New Password</label><input id="pw2" type="password" autocomplete="new-password"></div>
    <div class="err-list hidden" id="pwErr"></div>`;
  const m = openModal({
    title: 'Change Password', size: 'sm', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">Change Password</button>`,
  });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const p1 = $('#pw1').value, p2 = $('#pw2').value;
    if (p1.length < 4) { toast('Password must be at least 4 characters', 'error'); return; }
    if (p1 !== p2) { toast('The two passwords do not match', 'error'); return; }
    try {
      await api(`/api/admin/users/${u.id}/password`, { method: 'POST', json: { password: p1 } });
      m.close();
      toast('Password changed for ' + u.username, 'success');
      if (u.id === S.user.id) { forceLogout('Your password was changed. Please sign in again.'); }
    } catch (e) {
      const err = $('#pwErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
  setTimeout(() => $('#pw1').focus(), 50);
}

function openUserAvatarModal(u) {
  const color = u.avatar_color || '#2563eb';
  const cur = u.avatar_photo ? `<span class="avatar" style="width:64px;height:64px;font-size:26px;background-image:url('/api/media/avatar/${esc(u.avatar_photo)}')"></span>` : adminAvatarHtml(u, 64);
  const body = `
    <div style="display:flex;align-items:center;gap:16px;margin-bottom:12px">
      <div id="avPreview">${cur}</div>
      <div><b>${esc(u.full_name || u.username)}</b><div class="muted" style="font-size:12.5px">${u.avatar_photo ? 'Profile photo is set.' : 'No photo \u2014 initials on the avatar colour are shown.'}</div></div>
    </div>
    <div class="field"><label>Avatar Colour</label>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">${colorSwatchesHtml(color)}<input id="colorText" value="${esc(color)}" style="width:110px" maxlength="7"></div></div>
    <div class="field"><label>Profile Photo <span class="hint">PNG or JPG</span></label>
      <input type="file" id="avFile" accept=".png,.jpg,.jpeg"></div>
    <div class="err-list hidden" id="avErr"></div>`;
  const m = openModal({
    title: 'Avatar \u2014 ' + u.username, size: 'sm', body,
    footer: `${u.avatar_photo ? '<button class="btn left danger" data-act="rm" type="button">Remove Photo</button>' : ''}
             <button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">Save</button>`,
  });
  bindColorPicker(m.bodyEl, color);
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  const rm = m.footerEl.querySelector('[data-act="rm"]');
  if (rm) rm.onclick = async () => {
    try {
      await api(`/api/admin/users/${u.id}/avatar`, { method: 'DELETE' });
      m.close();
      toast('Profile photo removed', 'success');
      await refreshMetaQuiet();
      renderAdminUsers();
    } catch (e) { toast(errText(e), 'error'); }
  };
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const file = $('#avFile').files[0];
    const c = $('#colorText').value.trim();
    try {
      if (/^#[0-9a-fA-F]{6}$/.test(c) && c !== u.avatar_color) {
        await api('/api/admin/users/' + u.id, { method: 'PUT', json: { avatar_color: c } });
      }
      if (file) {
        const fd = new FormData();
        fd.append('photo', file);
        await api(`/api/admin/users/${u.id}/avatar`, { method: 'POST', body: fd });
      }
      m.close();
      toast('Avatar updated', 'success');
      if (u.id === S.user.id) {
        try { const me = await api('/api/me'); setUser(me.user); renderUserChip(); } catch (e) { /* ignore */ }
      }
      await refreshMetaQuiet();
      renderAdminUsers();
    } catch (e) {
      const err = $('#avErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

async function toggleUserActive(u) {
  const on = !u.active;
  if (!on) {
    const ok = await confirmDialog('Deactivate User', `Deactivate <b>${esc(u.username)}</b>? They will not be able to sign in and their open sessions end. The account and its history are kept, and you can activate it again at any time.`, 'Deactivate', true);
    if (!ok) return;
  }
  try {
    await api('/api/admin/users/' + u.id, { method: 'PUT', json: { active: on } });
    toast(`User ${on ? 'activated' : 'deactivated'}: ${u.username}`, 'success');
    await refreshMetaQuiet();
    renderAdminUsers();
  } catch (e) { toast(errText(e), 'error'); }
}

function openUserDeleteModal(u) {
  const body = `
    <div class="modal-msg" style="margin-bottom:10px">Delete the user account <b>${esc(u.username)}</b> (${esc(u.full_name || '')})? Choose how history should be treated:</div>
    <label class="checkbox-row" style="display:flex;align-items:flex-start;padding:9px 10px;border:1.5px solid #93c5fd;border-radius:9px;background:#eff6ff;margin-bottom:8px">
      <input type="radio" name="delMode" value="keep" checked style="margin-top:3px">
      <span><b>Keep username history</b><br><span class="muted" style="font-weight:500;font-size:12.5px">The account is removed from the user list and can no longer sign in, but the username stays on all samples, comments, files and audit records so the history remains readable.</span></span>
    </label>
    <label class="checkbox-row" style="display:flex;align-items:flex-start;padding:9px 10px;border:1.5px solid #fecaca;border-radius:9px;background:#fef2f2">
      <input type="radio" name="delMode" value="purge" style="margin-top:3px">
      <span><b>Purge account permanently</b><br><span class="muted" style="font-weight:500;font-size:12.5px">Deletes the account record completely and clears it from samples (assignee, reviewer, approver, creator), files and comments (history rows keep the recorded username text). The username becomes free to use again.</span></span>
    </label>
    <label class="checkbox-row" id="eraseWrap" style="margin-top:9px;display:none"><input type="checkbox" id="eraseAudit"> Also erase this user's audit-log entries (purge only)</label>
    <div class="err-list hidden" id="udErr"></div>`;
  const m = openModal({
    title: 'Delete User', size: 'md', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn danger solid" data-act="ok" type="button">Delete User</button>`,
  });
  const sync = () => {
    const mode = m.bodyEl.querySelector('input[name="delMode"]:checked').value;
    $('#eraseWrap').style.display = mode === 'purge' ? '' : 'none';
  };
  $$('input[name="delMode"]', m.bodyEl).forEach((r) => { r.onchange = sync; });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const mode = m.bodyEl.querySelector('input[name="delMode"]:checked').value;
    const erase = $('#eraseAudit').checked ? 1 : 0;
    try {
      await api(`/api/admin/users/${u.id}?mode=${mode}&erase_audit=${erase}`, { method: 'DELETE' });
      m.close();
      toast(mode === 'purge' ? `User ${u.username} purged` : `User ${u.username} deleted (history kept)`, 'success');
      await refreshMetaQuiet();
      renderAdminUsers();
    } catch (e) {
      const err = $('#udErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

/* =====================================================================
   ROLES & PERMISSIONS
===================================================================== */

async function renderAdminRoles() {
  let roles;
  try {
    const res = await Promise.all([fetchAdminRoles(), loadPermGroups()]);
    roles = res[0];
  } catch (e) {
    $('#adminBody').innerHTML = `<div class="card admin-card"><div class="err-list">${esc(errText(e))}</div></div>`;
    return;
  }
  const body = $('#adminBody');
  const totalPerms = (S.adminPermsFlat || []).length;
  const cards = roles.map((r) => `
    <div class="role-card" data-rid="${r.id}">
      <div class="r-name">${esc(r.name)}
        ${r.is_admin ? pill('Administrator', 'blue') : ''}
        ${r.builtin ? pill('Built-in', '') : pill('Custom', 'green')}
      </div>
      <div class="r-desc">${esc(r.description || 'No description.')}</div>
      <div style="font-size:12.5px;font-weight:700;color:#334155">${r.is_admin ? 'All permissions (' + totalPerms + ')' : r.permissions.length + ' of ' + totalPerms + ' permissions'} \u00B7 ${r.user_count} user(s)</div>
      <div class="r-actions">
        <button class="btn small primary" data-ract="edit" data-rid="${r.id}">Edit Permissions</button>
        ${r.builtin ? '' : `<button class="btn small danger" data-ract="delete" data-rid="${r.id}">Delete</button>`}
      </div>
    </div>`).join('');
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83D\uDD10 Roles &amp; Permissions</h3>
        <button class="btn primary" id="btnNewRole">&#43; New Role</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Every action in the program is controlled by a permission. Edit what each role can do, or create new roles / positions.</span>
      </div>
      <div class="role-grid">${cards}</div>
      <div class="hint-box" style="margin-top:12px">Roles give a starting set of permissions to everyone with that role. Individual exceptions (allow or deny per person) are set in <b>Users &rarr; Permissions</b>. The <b>Administrator</b> role always has all permissions and can change any data.</div>
    </div>`;
  $('#btnNewRole').onclick = () => openRoleModal(null);
  body.onclick = async (e) => {
    const btn = e.target.closest('[data-ract]');
    if (!btn) return;
    const role = roles.find((r) => r.id === +btn.dataset.rid);
    if (!role) return;
    if (btn.dataset.ract === 'edit') openRoleModal(role);
    else if (btn.dataset.ract === 'delete') {
      const ok = await confirmDialog('Delete Role', `Delete the role <b>${esc(role.name)}</b>?`, 'Delete Role', true);
      if (!ok) return;
      try {
        await api('/api/admin/roles/' + role.id, { method: 'DELETE' });
        toast('Role deleted', 'success');
        renderAdminRoles();
      } catch (err) { toast(errText(err), 'error'); }
    }
  };
}

function openRoleModal(role) {
  const isNew = !role;
  const isAdmin = role && role.is_admin;
  const groups = S.adminPermGroups || [];
  const cur = new Set(role ? role.permissions : []);
  const groupsHtml = groups.map((g) => `
    <div class="perm-group">
      <h5>${esc(g.group)}</h5>
      ${g.permissions.map((p) => `<label class="perm-row" style="cursor:pointer"><input type="checkbox" class="role-perm" value="${esc(p.key)}" ${cur.has(p.key) ? 'checked' : ''}><span class="p-label">${esc(p.label)}</span><span class="p-key">${esc(p.key)}</span></label>`).join('')}
    </div>`).join('');
  const body = `
    <div class="form-grid cols-2" style="margin-bottom:10px">
      <div class="field"><label>Role Name</label><input id="rName" value="${esc(role ? role.name : '')}" ${role && role.builtin ? 'disabled' : ''} placeholder="e.g. QA Reviewer"></div>
      <div class="field"><label>Description</label><input id="rDesc" value="${esc(role ? (role.description || '') : '')}" placeholder="Short description of this position"></div>
    </div>
    ${isAdmin
      ? '<div class="hint-box">This is an <b>Administrator</b> role: it always has every permission, including statuses and features added in the future. Only the name, description and assigned users can be changed.</div>'
      : `<div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap;align-items:center">
           <button type="button" class="btn small" id="rpAll">Select all</button>
           <button type="button" class="btn small" id="rpNone">Clear all</button>
           <span class="muted" style="font-size:12px" id="rpCount"></span>
         </div>
         <div class="perm-groups">${groupsHtml}</div>`}
    <div class="err-list hidden" id="rErr"></div>`;
  const m = openModal({
    title: isNew ? 'New Role' : 'Edit Role: ' + role.name, size: 'lg', body,
    footer: `${isNew ? '' : `<button class="btn left danger" data-act="del" type="button" ${(role.builtin || role.user_count > 0) ? 'disabled title="Built-in roles and roles in use cannot be deleted"' : ''}>Delete Role</button>`}
             <button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">${isNew ? 'Create Role' : 'Save Role'}</button>`,
  });
  const updCount = () => {
    const n = $$('.role-perm', m.bodyEl).filter((c) => c.checked).length;
    const el = $('#rpCount');
    if (el) el.textContent = n + ' permission(s) selected';
  };
  if (!isAdmin) {
    m.bodyEl.addEventListener('change', updCount);
    const all = $('#rpAll'), none = $('#rpNone');
    if (all) all.onclick = () => { $$('.role-perm', m.bodyEl).forEach((c) => { c.checked = true; }); updCount(); };
    if (none) none.onclick = () => { $$('.role-perm', m.bodyEl).forEach((c) => { c.checked = false; }); updCount(); };
    updCount();
  }
  const delBtn = m.footerEl.querySelector('[data-act="del"]');
  if (delBtn) delBtn.onclick = async () => {
    const ok = await confirmDialog('Delete Role', `Delete the role <b>${esc(role.name)}</b>?`, 'Delete Role', true);
    if (!ok) return;
    try {
      await api('/api/admin/roles/' + role.id, { method: 'DELETE' });
      m.close();
      toast('Role deleted', 'success');
      renderAdminRoles();
    } catch (e) { toast(errText(e), 'error'); }
  };
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const name = $('#rName').value.trim();
    const description = $('#rDesc').value.trim();
    if (!name) { toast('Role name is required', 'error'); return; }
    const payload = { name, description };
    if (!isAdmin) payload.permissions = $$('.role-perm', m.bodyEl).filter((c) => c.checked).map((c) => c.value);
    try {
      if (isNew) await api('/api/admin/roles', { method: 'POST', json: payload });
      else await api('/api/admin/roles/' + role.id, { method: 'PUT', json: payload });
      m.close();
      toast(isNew ? 'Role created' : 'Role updated', 'success');
      renderAdminRoles();
    } catch (e) {
      const err = $('#rErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

/* =====================================================================
   WORKFLOW (statuses + transitions)
===================================================================== */

const FLAG_LABELS = {
  requires_comment: 'Comment required', requires_assignee: 'Analyst required', requires_coa: 'COA required',
  records_reviewer: 'Records reviewer', records_approver: 'Records approver',
};

async function renderAdminWorkflow() {
  try {
    S.adminPermGroups = null;
    await Promise.all([loadMeta(), loadPermGroups()]);
  } catch (e) {
    $('#adminBody').innerHTML = `<div class="card admin-card"><div class="err-list">${esc(errText(e))}</div></div>`;
    return;
  }
  const statuses = S.meta.statuses || [];
  const transitions = S.meta.transitions || [];
  const stByKey = {};
  statuses.forEach((s) => { stByKey[s.key] = s; });
  const permLabel = {};
  (S.adminPermsFlat || []).forEach((p) => { permLabel[p.key] = p.label; });

  const stRows = statuses.map((st) => `
    <tr>
      <td>${st.sort}</td>
      <td><span style="display:inline-block;width:18px;height:18px;border-radius:50%;background:${esc(st.color)};border:2px solid #fff;box-shadow:0 0 0 1px #cbd5e1;vertical-align:middle"></span></td>
      <td><b>${esc(st.name)}</b></td>
      <td><code>${esc(st.key)}</code></td>
      <td>${st.is_initial ? pill('Initial', 'green') : ''}</td>
      <td>${st.active ? pill('Active', 'green') : pill('Inactive', 'amber')}</td>
      <td><div class="actions">
        <button class="btn small" data-stact="edit" data-key="${esc(st.key)}">Edit</button>
        ${st.is_initial ? '' : `<button class="btn small danger" data-stact="delete" data-key="${esc(st.key)}">Delete</button>`}
      </div></td>
    </tr>`).join('');

  const trRows = transitions.map((t) => {
    const fromHtml = t.from_status === '*'
      ? pill('Any status', '')
      : badgeHtml(t.from_name || t.from_status, (stByKey[t.from_status] || {}).color || '#64748b');
    const toHtml = badgeHtml(t.to_name || t.to_status, t.to_color || '#64748b');
    const flags = ['requires_comment', 'requires_assignee', 'requires_coa', 'records_reviewer', 'records_approver']
      .filter((f) => t[f]).map((f) => pill(FLAG_LABELS[f], f === 'records_reviewer' || f === 'records_approver' ? 'blue' : 'amber')).join(' ');
    return `<tr style="${t.active ? '' : 'opacity:.55'}">
      <td>${t.sort}</td>
      <td>${fromHtml}</td>
      <td style="font-weight:800">\u2192</td>
      <td>${toHtml}</td>
      <td><b>${esc(t.label)}</b></td>
      <td><code>${esc(t.permission)}</code><div class="muted" style="font-size:11px">${esc(permLabel[t.permission] || '')}</div></td>
      <td>${flags || '<span class="muted">\u2014</span>'}</td>
      <td>${t.active ? pill('Active', 'green') : pill('Inactive', 'amber')}</td>
      <td><div class="actions">
        <button class="btn small" data-tract="edit" data-tid="${t.id}">Edit</button>
        <button class="btn small danger" data-tract="delete" data-tid="${t.id}">Delete</button>
      </div></td>
    </tr>`;
  }).join('');

  const body = $('#adminBody');
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83C\uDFF7 Statuses</h3>
        <button class="btn primary" id="btnNewStatus">&#43; Add Status</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Status colours are used on rows, badges and filter chips. Each status has its own permission so you can decide who may move samples into it.</span>
      </div>
      <div style="overflow:auto">
        <table class="admin-table">
          <thead><tr><th>Order</th><th>Colour</th><th>Status Name</th><th>Key</th><th>Initial</th><th>Active</th><th>Actions</th></tr></thead>
          <tbody>${stRows}</tbody>
        </table>
      </div>
    </div>
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83D\uDD00 Workflow Actions (Transitions)</h3>
        <button class="btn primary" id="btnNewTrans">&#43; Add Workflow Action</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Each action connects a From status to a To status and defines the button text, the required permission and its rules.</span>
      </div>
      <div style="overflow:auto">
        <table class="admin-table">
          <thead><tr><th>Order</th><th>From</th><th></th><th>To</th><th>Action Label</th><th>Required Permission</th><th>Rules</th><th>Active</th><th>Actions</th></tr></thead>
          <tbody>${trRows || '<tr><td colspan="9" class="muted">No workflow actions defined.</td></tr>'}</tbody>
        </table>
      </div>
      <div class="hint-box" style="margin-top:10px">To build a new flow: first add the status here, then add workflow actions that move samples into and out of it. "Any status" actions (like OOS and Awaiting) are available from every status.</div>
    </div>`;

  $('#btnNewStatus').onclick = () => openStatusModal(null);
  $('#btnNewTrans').onclick = () => openAdminTransitionModal(null);
  body.onclick = async (e) => {
    const sb = e.target.closest('[data-stact]');
    if (sb) {
      const st = statuses.find((s) => s.key === sb.dataset.key);
      if (!st) return;
      if (sb.dataset.stact === 'edit') openStatusModal(st);
      else {
        const ok = await confirmDialog('Delete Status', `Delete the status <b>${esc(st.name)}</b> and all workflow actions that use it?<br><br>Only possible when no sample uses this status.`, 'Delete Status', true);
        if (!ok) return;
        try {
          await api('/api/admin/statuses/' + encodeURIComponent(st.key), { method: 'DELETE' });
          toast('Status deleted', 'success');
          S.adminPermGroups = null;
          renderAdminWorkflow();
        } catch (err) { toast(errText(err), 'error'); }
      }
      return;
    }
    const tb = e.target.closest('[data-tract]');
    if (tb) {
      const t = transitions.find((x) => x.id === +tb.dataset.tid);
      if (!t) return;
      if (tb.dataset.tract === 'edit') openAdminTransitionModal(t);
      else {
        const ok = await confirmDialog('Delete Workflow Action', `Delete the action <b>${esc(t.label)}</b> (${esc(t.from_name || 'Any')} \u2192 ${esc(t.to_name || t.to_status)})?`, 'Delete Action', true);
        if (!ok) return;
        try {
          await api('/api/admin/transitions/' + t.id, { method: 'DELETE' });
          toast('Workflow action deleted', 'success');
          renderAdminWorkflow();
        } catch (err) { toast(errText(err), 'error'); }
      }
    }
  };
}

function openStatusModal(st) {
  const isNew = !st;
  const c = st ? st.color : '#64748b';
  const body = `
    <div class="form-grid cols-2">
      <div class="field" style="grid-column:1/-1"><label>Status Name</label><input id="stName" value="${esc(st ? st.name : '')}" placeholder="e.g. Archived" autocomplete="off"></div>
      <div class="field"><label>Colour <span class="hint">used for badges, row edge and chips</span></label>
        <div style="display:flex;align-items:center;gap:8px"><input type="color" id="stColor" value="${esc(c)}" style="width:52px;height:36px;padding:2px;cursor:pointer"><input id="stHex" value="${esc(c)}" style="width:110px" maxlength="7"></div></div>
      <div class="field"><label>Display Order <span class="hint">lower number = first</span></label><input type="number" id="stSort" value="${st ? st.sort : 50}"></div>
      <div class="field" style="grid-column:1/-1">
        <label class="checkbox-row"><input type="checkbox" id="stInitial" ${st && st.is_initial ? 'checked' : ''}> Use as the <b>initial status</b> for newly registered samples</label>
      </div>
      ${isNew ? '<div class="field" style="grid-column:1/-1"><div class="hint-box">A new permission <code>status.to.&lt;key&gt;</code> will be created for this status. Grant it to the roles or users who may move samples into it (Roles &amp; Permissions tab), then add workflow actions on the Workflow tab.</div></div>'
        : `<div class="field" style="grid-column:1/-1"><label class="checkbox-row"><input type="checkbox" id="stActive" ${st.active ? 'checked' : ''}> Active (visible in filters and workflow selectors)</label></div>`}
    </div>
    <div class="err-list hidden" id="stErr"></div>`;
  const m = openModal({
    title: isNew ? 'Add Status' : 'Edit Status: ' + st.name, size: 'md', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">${isNew ? 'Add Status' : 'Save Changes'}</button>`,
  });
  const col = $('#stColor'), hex = $('#stHex');
  col.addEventListener('input', () => { hex.value = col.value; });
  hex.addEventListener('input', () => { if (/^#[0-9a-fA-F]{6}$/.test(hex.value)) col.value = hex.value; });
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const name = $('#stName').value.trim();
    if (!name) { toast('Status name is required', 'error'); return; }
    const payload = { name, color: /^#[0-9a-fA-F]{6}$/.test(hex.value) ? hex.value : col.value, sort: parseInt($('#stSort').value, 10) || 0, is_initial: $('#stInitial').checked };
    if (!isNew) payload.active = $('#stActive').checked;
    try {
      if (isNew) {
        const r = await api('/api/admin/statuses', { method: 'POST', json: payload });
        toast(`Status "${name}" added. Permission ${r.permission} was created \u2014 grant it in Roles & Permissions.`, 'success', '', 7000);
      } else {
        await api('/api/admin/statuses/' + encodeURIComponent(st.key), { method: 'PUT', json: payload });
        toast('Status updated', 'success');
      }
      m.close();
      S.adminPermGroups = null;
      renderAdminWorkflow();
    } catch (e) {
      const err = $('#stErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

function openAdminTransitionModal(t) {
  const isNew = !t;
  const statuses = S.meta.statuses || [];
  const groups = S.adminPermGroups || [];
  const fromVal = t ? t.from_status : (statuses[0] ? statuses[0].key : '*');
  const permSel = groups.map((g) => `<optgroup label="${esc(g.group)}">${g.permissions.map((p) => `<option value="${esc(p.key)}" ${t && t.permission === p.key ? 'selected' : ''}>${esc(p.label)} (${esc(p.key)})</option>`).join('')}</optgroup>`).join('');
  const flagChk = (f) => `<label class="checkbox-row"><input type="checkbox" id="tr_${f}" ${t && t[f] ? 'checked' : ''}> ${FLAG_LABELS[f]}</label>`;
  const body = `
    <div class="form-grid cols-2">
      <div class="field"><label>From Status <span class="hint">"Any status" = available from every status</span></label>
        <select id="trFrom"><option value="*" ${fromVal === '*' ? 'selected' : ''}>Any status (*)</option>${statuses.map((s) => `<option value="${esc(s.key)}" ${fromVal === s.key ? 'selected' : ''}>${esc(s.name)}${s.active ? '' : ' (inactive)'}</option>`).join('')}</select></div>
      <div class="field"><label>To Status <span class="hint">the status after the action</span></label>
        <select id="trTo">${statuses.map((s) => `<option value="${esc(s.key)}" ${t && t.to_status === s.key ? 'selected' : ''}>${esc(s.name)}${s.active ? '' : ' (inactive)'}</option>`).join('')}</select></div>
      <div class="field"><label>Action Label <span class="hint">the text on the button, e.g. "Receive", "Send to Review"</span></label>
        <input id="trLabel" value="${esc(t ? t.label : '')}" placeholder="e.g. Send to Review" autocomplete="off"></div>
      <div class="field"><label>Required Permission <span class="hint">who can use this action</span></label>
        <select id="trPerm">${permSel}</select></div>
      <div class="field"><label>Display Order</label><input type="number" id="trSort" value="${t ? t.sort : 50}"></div>
      <div class="field"><label>State</label><label class="checkbox-row"><input type="checkbox" id="trActive" ${!t || t.active ? 'checked' : ''}> Active (shown in the workflow)</label></div>
      <div class="field" style="grid-column:1/-1"><label>Rules for this action</label>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:9px;padding:9px 11px">
          ${flagChk('requires_comment')}${flagChk('requires_assignee')}${flagChk('requires_coa')}${flagChk('records_reviewer')}${flagChk('records_approver')}
        </div>
        <span class="hint">Requires comment: user must type a comment. Requires analyst / COA: blocked until an analyst is assigned / a COA file is uploaded. Records reviewer / approver: saves the user and time as Reviewed By / Approved By.</span>
      </div>
    </div>
    <div class="err-list hidden" id="trErr"></div>`;
  const m = openModal({
    title: isNew ? 'Add Workflow Action' : 'Edit Workflow Action', size: 'lg', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">${isNew ? 'Add Action' : 'Save Changes'}</button>`,
  });
  if (isNew && statuses.length) {
    // keep selected target; default permission to first "status." permission if available
    const firstStatusPerm = (S.adminPermsFlat || []).find((p) => p.key.indexOf('status.') === 0);
    if (firstStatusPerm) $('#trPerm').value = firstStatusPerm.key;
  }
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const payload = {
      from_status: $('#trFrom').value, to_status: $('#trTo').value,
      label: $('#trLabel').value.trim(), permission: $('#trPerm').value,
      sort: parseInt($('#trSort').value, 10) || 0, active: $('#trActive').checked,
    };
    ['requires_comment', 'requires_assignee', 'requires_coa', 'records_reviewer', 'records_approver'].forEach((f) => {
      payload[f] = $('#tr_' + f).checked;
    });
    if (!payload.label) { toast('Action label is required', 'error'); return; }
    if (payload.from_status === payload.to_status) { toast('From and To status must be different', 'error'); return; }
    try {
      if (isNew) await api('/api/admin/transitions', { method: 'POST', json: payload });
      else await api('/api/admin/transitions/' + t.id, { method: 'PUT', json: payload });
      m.close();
      toast(isNew ? 'Workflow action added' : 'Workflow action updated', 'success');
      renderAdminWorkflow();
    } catch (e) {
      const err = $('#trErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

/* =====================================================================
   STAGES & SAMPLE TYPES
===================================================================== */

async function renderAdminTypes() {
  try {
    await loadMeta();
  } catch (e) {
    $('#adminBody').innerHTML = `<div class="card admin-card"><div class="err-list">${esc(errText(e))}</div></div>`;
    return;
  }
  const stages = S.meta.stages || [];
  const types = S.meta.types || [];
  const body = $('#adminBody');
  const stageRows = stages.map((s) => `
    <tr>
      <td>${esc(s.name)}</td>
      <td>${s.active ? pill('Active', 'green') : pill('Disabled', 'amber')}</td>
      <td><div class="actions">
        <button class="btn small" data-gact="editstage" data-id="${s.id}">Edit</button>
        <button class="btn small danger" data-gact="delstage" data-id="${s.id}">Delete</button>
      </div></td>
    </tr>`).join('');
  const typeCards = types.map((t) => `
    <div class="type-block" data-tid="${t.id}">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <b style="font-size:14px">${esc(t.name)}</b>
        ${t.active ? pill('Active', 'green') : pill('Disabled', 'amber')}
        <span class="muted" style="font-size:12px">${t.subtypes.length} detail(s)</span>
        <span class="spacer"></span>
        <button class="btn small accent" data-gact="addsub" data-tid="${t.id}">&#43; Add Detail</button>
        <button class="btn small" data-gact="edittype" data-tid="${t.id}">Edit</button>
        <button class="btn small danger" data-gact="deltype" data-tid="${t.id}">Delete</button>
      </div>
      <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap">
        ${t.subtypes.length ? t.subtypes.map((s) => `
          <span class="pill-tag ${s.active ? 'blue' : ''}" style="display:inline-flex;align-items:center;gap:6px;padding:4px 8px;font-size:12px">
            ${esc(s.name)}${s.active ? '' : ' (disabled)'}
            <button class="mini-btn" data-gact="editsub" data-sid="${s.id}" data-tid="${t.id}">Edit</button>
            <button class="mini-btn danger" data-gact="delsub" data-sid="${s.id}" data-tid="${t.id}">Delete</button>
          </span>`).join('') : '<span class="muted" style="font-size:12px">No details for this type.</span>'}
      </div>
    </div>`).join('');
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83D\uDCE6 Stages</h3>
        <button class="btn primary" id="btnNewStage">&#43; Add Stage</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Stages classify where each sample comes from (Finished Product, Semi-Finished Product, Process Validation, Bulk &hellip;).</span>
      </div>
      <table class="admin-table">
        <thead><tr><th>Stage Name</th><th>Status</th><th>Actions</th></tr></thead>
        <tbody>${stageRows}</tbody>
      </table>
    </div>
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83E\uDDEA Sample Types &amp; Details</h3>
        <button class="btn primary" id="btnNewType">&#43; Add Sample Type</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Types: Production Batch, Process Validation, Hold Time Study &hellip; Details are the sub-options (Initial/Final Sample, Bulk 10 Samples, Bulk Filling, Stripping &hellip;).</span>
      </div>
      ${typeCards}
      <div class="hint-box">Renaming a stage, type or detail updates existing samples automatically. Items that are used by samples are disabled instead of deleted so the history stays intact.</div>
    </div>`;

  $('#btnNewStage').onclick = () => adminStageModal(null);
  $('#btnNewType').onclick = () => adminTypeModal(null);
  body.onclick = async (e) => {
    const btn = e.target.closest('[data-gact]');
    if (!btn) return;
    const act = btn.dataset.gact;
    try {
      if (act === 'editstage') adminStageModal(stages.find((s) => s.id === +btn.dataset.id));
      else if (act === 'delstage') {
        const st = stages.find((s) => s.id === +btn.dataset.id);
        if (!st) return;
        if (!(await confirmDialog('Delete Stage', `Delete the stage <b>${esc(st.name)}</b>? If samples already use it, it will be disabled instead.`, 'Delete Stage', true))) return;
        const r = await api('/api/admin/stages/' + st.id, { method: 'DELETE' });
        toast(r.disabled ? r.message : 'Stage deleted', r.disabled ? 'info' : 'success');
        renderAdminTypes();
      } else if (act === 'edittype') adminTypeModal(types.find((t) => t.id === +btn.dataset.tid));
      else if (act === 'deltype') {
        const t = types.find((x) => x.id === +btn.dataset.tid);
        if (!t) return;
        if (!(await confirmDialog('Delete Sample Type', `Delete the sample type <b>${esc(t.name)}</b> and its details? If samples already use it, it will be disabled instead.`, 'Delete Sample Type', true))) return;
        const r = await api('/api/admin/sample-types/' + t.id, { method: 'DELETE' });
        toast(r.disabled ? r.message : 'Sample type deleted', r.disabled ? 'info' : 'success');
        renderAdminTypes();
      } else if (act === 'addsub') {
        const t = types.find((x) => x.id === +btn.dataset.tid);
        if (t) adminSubtypeModal(t, null);
      } else if (act === 'editsub') {
        const t = types.find((x) => x.id === +btn.dataset.tid);
        const s = t ? t.subtypes.find((x) => x.id === +btn.dataset.sid) : null;
        if (t && s) adminSubtypeModal(t, s);
      } else if (act === 'delsub') {
        const t = types.find((x) => x.id === +btn.dataset.tid);
        const s = t ? t.subtypes.find((x) => x.id === +btn.dataset.sid) : null;
        if (!s) return;
        if (!(await confirmDialog('Delete Detail', `Delete the detail <b>${esc(s.name)}</b> from ${esc(t.name)}? If samples already use it, it will be disabled instead.`, 'Delete Detail', true))) return;
        const r = await api('/api/admin/subtypes/' + s.id, { method: 'DELETE' });
        toast(r.disabled ? r.message : 'Detail deleted', r.disabled ? 'info' : 'success');
        renderAdminTypes();
      }
    } catch (err) { toast(errText(err), 'error'); }
  };
}

function simpleNameModal(title, opts) {
  // opts: {label, value, active (bool|null), placeholder, onSave}
  const body = `
    <div class="field"><label>${esc(opts.label)}</label><input id="snName" value="${esc(opts.value || '')}" placeholder="${esc(opts.placeholder || '')}" autocomplete="off"></div>
    ${opts.active !== null && opts.active !== undefined ? `<div class="field"><label class="checkbox-row"><input type="checkbox" id="snActive" ${opts.active ? 'checked' : ''}> Active (selectable for new registrations)</label></div>` : ''}
    <div class="err-list hidden" id="snErr"></div>`;
  const m = openModal({
    title, size: 'sm', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">Save</button>`,
  });
  setTimeout(() => { const el = $('#snName'); if (el) { el.focus(); el.select(); } }, 50);
  const submit = async () => {
    const name = $('#snName').value.trim();
    if (!name) { toast(opts.label + ' is required', 'error'); return; }
    const activeEl = $('#snActive');
    try {
      await opts.onSave(name, activeEl ? activeEl.checked : true);
      m.close();
    } catch (e) {
      const err = $('#snErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = submit;
  $('#snName').addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
}

function adminStageModal(st) {
  simpleNameModal(st ? 'Edit Stage' : 'Add Stage', {
    label: 'Stage Name', value: st ? st.name : '', placeholder: 'e.g. Stability Study', active: st ? !!st.active : null,
    onSave: async (name, active) => {
      if (st) await api('/api/admin/stages/' + st.id, { method: 'PUT', json: { name, active } });
      else await api('/api/admin/stages', { method: 'POST', json: { name } });
      toast(st ? 'Stage updated' : 'Stage added', 'success');
      await loadMeta();
      renderAdminTypes();
    },
  });
}

function adminTypeModal(t) {
  simpleNameModal(t ? 'Edit Sample Type' : 'Add Sample Type', {
    label: 'Sample Type Name', value: t ? t.name : '', placeholder: 'e.g. Stability Sample', active: t ? !!t.active : null,
    onSave: async (name, active) => {
      if (t) await api('/api/admin/sample-types/' + t.id, { method: 'PUT', json: { name, active } });
      else await api('/api/admin/sample-types', { method: 'POST', json: { name } });
      toast(t ? 'Sample type updated' : 'Sample type added', 'success');
      await loadMeta();
      renderAdminTypes();
    },
  });
}

function adminSubtypeModal(type, sub) {
  simpleNameModal(sub ? 'Edit Detail' : 'Add Detail to ' + type.name, {
    label: 'Detail Name', value: sub ? sub.name : '', placeholder: 'e.g. Bulk Filling', active: sub ? !!sub.active : null,
    onSave: async (name, active) => {
      if (sub) await api('/api/admin/subtypes/' + sub.id, { method: 'PUT', json: { name, active } });
      else await api('/api/admin/subtypes', { method: 'POST', json: { type_id: type.id, name } });
      toast(sub ? 'Detail updated' : 'Detail added', 'success');
      await loadMeta();
      renderAdminTypes();
    },
  });
}

/* =====================================================================
   CUSTOM COLUMNS
===================================================================== */

const CUSTOM_TYPES = [['text', 'Text'], ['number', 'Number'], ['date', 'Date'], ['select', 'Select list'], ['textarea', 'Long text']];

async function renderAdminColumns() {
  try { await loadMeta(); } catch (e) { /* keep old */ }
  const cols = (S.meta && S.meta.custom_columns) || [];
  const body = $('#adminBody');
  const rows = cols.map((c) => `
    <tr>
      <td><b>${esc(c.label)}</b></td>
      <td><code>${esc(c.key)}</code></td>
      <td>${pill(esc((CUSTOM_TYPES.find((t) => t[0] === c.field_type) || [c.field_type, c.field_type])[1]), 'blue')}</td>
      <td>${c.options && c.options.length ? esc(c.options.join(', ')) : '<span class="muted">\u2014</span>'}</td>
      <td>${c.show_in_table ? pill('Shown', 'green') : pill('Hidden', 'amber')}</td>
      <td><div class="actions">
        <button class="btn small" data-cact="edit" data-cid="${c.id}">Edit</button>
        <button class="btn small danger" data-cact="delete" data-cid="${c.id}">Delete</button>
      </div></td>
    </tr>`).join('');
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83D\uDCCB Custom Columns</h3>
        <button class="btn primary" id="btnNewColumn">&#43; Add Custom Column</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Add your own data fields. Values are entered in the sample Edit dialog, can be shown in the table and included in PDF reports.</span>
      </div>
      <table class="admin-table">
        <thead><tr><th>Label</th><th>Key</th><th>Type</th><th>Options</th><th>In Table</th><th>Actions</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="6" class="muted">No custom columns yet.</td></tr>'}</tbody>
      </table>
      <div class="hint-box" style="margin-top:10px">Every user can show or hide columns for themselves with the <b>Columns</b> button on the Samples tab. Deleting a custom column only removes it from display; stored values remain in the database.</div>
    </div>`;
  $('#btnNewColumn').onclick = () => openColumnModal(null);
  body.onclick = async (e) => {
    const btn = e.target.closest('[data-cact]');
    if (!btn) return;
    const c = cols.find((x) => x.id === +btn.dataset.cid);
    if (!c) return;
    if (btn.dataset.cact === 'edit') openColumnModal(c);
    else {
      const ok = await confirmDialog('Delete Custom Column', `Delete the custom column <b>${esc(c.label)}</b>? It will no longer be shown in the table, edit dialog or reports.`, 'Delete Column', true);
      if (!ok) return;
      try {
        await api('/api/admin/custom-columns/' + c.id, { method: 'DELETE' });
        toast('Custom column deleted', 'success');
        renderAdminColumns();
      } catch (err) { toast(errText(err), 'error'); }
    }
  };
}

function openColumnModal(c) {
  const isNew = !c;
  const body = `
    <div class="form-grid cols-2">
      <div class="field"><label>Column Label <span class="hint">shown as the column header and field label</span></label>
        <input id="colLabel" value="${esc(c ? c.label : '')}" placeholder="e.g. Sampling Point" autocomplete="off"></div>
      <div class="field"><label>Field Type</label>
        <select id="colType">${CUSTOM_TYPES.map((t) => `<option value="${t[0]}" ${c && c.field_type === t[0] ? 'selected' : ''}>${t[1]}</option>`).join('')}</select></div>
      <div class="field" style="grid-column:1/-1" id="colOptWrap"><label>Select Options <span class="hint">one option per line (only for Select list)</span></label>
        <textarea id="colOpts" rows="4" placeholder="Option A&#10;Option B">${esc(c && c.options ? c.options.join('\n') : '')}</textarea></div>
      <div class="field" style="grid-column:1/-1"><label class="checkbox-row"><input type="checkbox" id="colShow" ${!c || c.show_in_table ? 'checked' : ''}> Show this column in the samples table by default</label></div>
    </div>
    ${isNew ? '<div class="hint-box">A key such as <code>c_sampling_point</code> will be generated automatically.</div>' : `<div class="hint-box">Column key: <code>${esc(c.key)}</code></div>`}
    <div class="err-list hidden" id="colErr"></div>`;
  const m = openModal({
    title: isNew ? 'Add Custom Column' : 'Edit Custom Column', size: 'md', body,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button><button class="btn primary" data-act="ok" type="button">${isNew ? 'Add Column' : 'Save Changes'}</button>`,
  });
  const typeSel = $('#colType');
  const syncOpts = () => { $('#colOptWrap').style.display = typeSel.value === 'select' ? '' : 'none'; };
  typeSel.addEventListener('change', syncOpts);
  syncOpts();
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = async () => {
    const payload = {
      label: $('#colLabel').value.trim(), field_type: typeSel.value,
      options: $('#colOpts').value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean),
      show_in_table: $('#colShow').checked,
    };
    if (!payload.label) { toast('Column label is required', 'error'); return; }
    if (payload.field_type === 'select' && !payload.options.length) { toast('Add at least one option for a Select column', 'error'); return; }
    try {
      if (isNew) {
        await api('/api/admin/custom-columns', { method: 'POST', json: payload });
        toast(`Custom column "${payload.label}" added`, 'success');
      } else {
        await api('/api/admin/custom-columns/' + c.id, { method: 'PUT', json: payload });
        toast('Custom column updated', 'success');
      }
      m.close();
      renderAdminColumns();
    } catch (e) {
      const err = $('#colErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };
}

/* =====================================================================
   APPEARANCE
===================================================================== */

function renderAdminAppearance() {
  const p = S.pub || {};
  const body = $('#adminBody');
  const name = p.app_name || 'Finished Product Samples Work Flow';
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head"><h3>\uD83C\uDFA8 Appearance</h3><span class="spacer"></span><span class="muted" style="font-size:12.5px">Application name, logo and background image are shared by every user and every window.</span></div>
      <div class="designer-section">
        <h4>Application Name</h4>
        <div class="field" style="max-width:520px"><label>Name shown in the top bar, login screen, window title and report default footer</label>
          <input id="apName" value="${esc(name)}" maxlength="80"></div>
        <button class="btn primary" id="apSaveName">Save Name</button>
      </div>
      <div class="designer-section">
        <h4>Logo</h4>
        <div class="branding-preview">
          <img class="branding-thumb" src="${esc(p.logo_url || '/api/branding/logo')}" alt="logo">
          <div style="flex:1;min-width:240px">
            <div class="field"><label>Upload a custom logo <span class="hint">PNG or JPG \u2014 square images look best; used in the program and in PDF report headers</span></label>
              <input type="file" id="apLogo" accept=".png,.jpg,.jpeg"></div>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button class="btn primary" id="apSaveLogo">Upload Logo</button>
              <button class="btn danger" id="apRemoveLogo" ${p.has_custom_logo ? '' : 'disabled'}>Reset to Default Logo</button>
            </div>
          </div>
        </div>
      </div>
      <div class="designer-section">
        <h4>Background Image</h4>
        <div class="branding-preview">
          ${p.background_url ? `<img class="branding-thumb bg" src="${esc(p.background_url)}" alt="background">` : '<div class="branding-thumb bg" style="display:flex;align-items:center;justify-content:center;color:#94a3b8;font-weight:700;font-size:12px">No image</div>'}
          <div style="flex:1;min-width:240px">
            <div class="field"><label>Upload a background image <span class="hint">PNG, JPG, WEBP, GIF or BMP \u2014 shown behind the program and on the login screen</span></label>
              <input type="file" id="apBg" accept=".png,.jpg,.jpeg,.webp,.gif,.bmp"></div>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button class="btn primary" id="apSaveBg">Upload Background</button>
              <button class="btn danger" id="apRemoveBg" ${p.background_url ? '' : 'disabled'}>Remove Background</button>
            </div>
          </div>
        </div>
      </div>
      <div class="designer-section">
        <h4>Copyright Notice</h4>
        <div class="field" style="max-width:520px"><label>Permanent copyright shown on the login screen, top bar, Help page and footer of every PDF report</label>
          <input id="apCopyright" value="${esc(p.copyright || '\u00a9 Abdo')}" readonly disabled></div>
        <div class="hint-box" style="margin-top:8px">The copyright notice <b>${esc(p.copyright || '\u00a9 Abdo')}</b> is built into the protected program and is <b>permanently locked</b>: it cannot be edited, removed or replaced by any user, role or administrator.</div>
      </div>
      <div class="hint-box">Status colours are edited in <b>Workflow</b>. Each user's avatar colour and photo are edited in <b>Users</b>.</div>
      <div class="err-list hidden" id="apErr" style="margin-top:10px"></div>
    </div>`;

  const post = async (fd, okMsg) => {
    try {
      await api('/api/admin/appearance', { method: 'POST', body: fd });
      await refreshBranding();
      toast(okMsg, 'success');
      renderAdminAppearance();
    } catch (e) {
      const err = $('#apErr');
      err.classList.remove('hidden');
      err.innerHTML = esc(errText(e));
    }
  };

  $('#apSaveName').onclick = () => {
    const fd = new FormData();
    fd.append('app_name', $('#apName').value.trim());
    if (!$('#apName').value.trim()) { toast('Application name cannot be empty', 'error'); return; }
    post(fd, 'Application name updated');
  };
  $('#apSaveLogo').onclick = () => {
    const f = $('#apLogo').files[0];
    if (!f) { toast('Choose a logo image file first', 'info'); return; }
    const fd = new FormData();
    fd.append('logo', f);
    post(fd, 'Logo updated');
  };
  $('#apRemoveLogo').onclick = async () => {
    if (!(await confirmDialog('Reset Logo', 'Reset the logo back to the default application logo?', 'Reset Logo', true))) return;
    const fd = new FormData();
    fd.append('remove_logo', '1');
    post(fd, 'Logo reset to default');
  };
  $('#apSaveBg').onclick = () => {
    const f = $('#apBg').files[0];
    if (!f) { toast('Choose a background image file first', 'info'); return; }
    const fd = new FormData();
    fd.append('background', f);
    post(fd, 'Background image updated');
  };
  $('#apRemoveBg').onclick = async () => {
    if (!(await confirmDialog('Remove Background', 'Remove the background image?', 'Remove Background', true))) return;
    const fd = new FormData();
    fd.append('remove_background', '1');
    post(fd, 'Background image removed');
  };
}

/* =====================================================================
   DATA & BACKUP
===================================================================== */

async function renderAdminData() {
  let d;
  try { d = await api('/api/admin/data'); } catch (e) {
    $('#adminBody').innerHTML = `<div class="card admin-card"><div class="err-list">${esc(errText(e))}</div></div>`;
    return;
  }
  const body = $('#adminBody');
  const rows = (d.backups || []).map((b) => `
    <tr>
      <td><code>${esc(b.name)}</code></td>
      <td>${fmtBytes(b.size)}</td>
      <td style="white-space:nowrap">${esc(b.created_at)}</td>
      <td><div class="actions">
        <button class="btn small" data-bact="download" data-name="${esc(b.name)}">Download</button>
        <button class="btn small accent" data-bact="restore" data-name="${esc(b.name)}">Restore</button>
        <button class="btn small danger" data-bact="delete" data-name="${esc(b.name)}">Delete</button>
      </div></td>
    </tr>`).join('');
  body.innerHTML = `
    <div class="card admin-card">
      <div class="admin-head"><h3>\uD83D\uDCBE Data Location</h3></div>
      <div class="data-path">${esc(d.data_dir)}</div>
      ${d.moved_from ? `<div class="hint-box" style="margin-top:10px;background:#ecfdf5;color:#065f46"><b>Application moved:</b> on this launch the previous data folder was copied automatically from <code>${esc(d.moved_from)}</code> to the new location beside the program, and the program is now working in the new location.</div>` : ''}
      <div class="hint-box" style="margin-top:10px">All data is saved beside the program in the folder <code>FinishedProductWF_Data</code>: the database (<code>fpwf.db</code>), uploaded COA and Sample Chart files, branding images, avatars, backups and the window profile. When the program file is moved to another folder, its data is copied automatically next to the new location on the next launch.</div>
    </div>

    <div class="card admin-card">
      <div class="admin-head">
        <h3>\u23F1 Automatic Backup</h3>
        <button class="btn accent" id="btnBackupNow">&#8681; Backup Now</button>
        <span class="spacer"></span>
        <span class="muted" style="font-size:12.5px">Last backup: <b>${esc(d.last_backup_at || 'never')}</b> &middot; Next automatic backup: <b>${esc(d.next_backup_at || 'off')}</b></span>
      </div>
      <div class="form-grid cols-2" style="max-width:640px">
        <div class="field"><label>Backup Period <span class="hint">0 = automatic backup off</span></label>
          <div class="period-row">
            <input type="number" id="bkPeriodValue" min="0" step="1" value="${esc(d.period_value)}" title="Number of periods between automatic backups">
            <select id="bkPeriodUnit" title="Period unit">
              ${[['hours', 'Hours'], ['days', 'Days'], ['weeks', 'Weeks'], ['months', 'Months'], ['years', 'Years']].map(([v, l]) => `<option value="${v}"${d.period_unit === v ? ' selected' : ''}>${l}</option>`).join('')}
            </select>
          </div>
        </div>
        <div class="field"><label>Archives to Keep <span class="hint">older archives are removed automatically</span></label><input type="number" id="bkKeep" min="1" step="1" value="${esc(d.keep)}"></div>
      </div>
      <div class="muted" style="font-size:12.5px;margin:0 0 10px">Current schedule: <b>${esc(d.period_text)}</b></div>
      <button class="btn primary" id="btnSaveBackupSettings">Save Backup Settings</button>
      ${d.last_error ? `<div class="err-list">Last backup error: ${esc(d.last_error)}</div>` : ''}
      <div class="hint-box" style="margin-top:10px">Each backup is a single <b>.zip</b> archive containing the database and all uploaded COA files and Sample Charts. Keep a copy on a USB drive or network folder with the <b>Download</b> button for disaster recovery.</div>
    </div>

    <div class="card admin-card">
      <div class="admin-head">
        <h3>\uD83D\uDCE6 Backup Archives (${(d.backups || []).length})</h3>
        <span class="spacer"></span>
        <button class="btn" id="btnImportArchive">Import Archive File&hellip;</button>
        <button class="btn danger" id="btnRestoreFile">Restore from Archive File&hellip;</button>
      </div>
      <div style="overflow:auto">
        <table class="admin-table">
          <thead><tr><th>Archive Name</th><th>Size</th><th>Created</th><th>Actions</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="4" class="muted">No backups yet. Press "Backup Now" to create the first one.</td></tr>'}</tbody>
        </table>
      </div>
      <div class="hint-box" style="margin-top:10px"><b>Restore</b> replaces the current database and uploaded files with the archive contents (a safety archive of the current state is created first). The program reloads afterwards. <b>Import Archive File</b> copies a .zip archive into this list without restoring it.</div>
    </div>
    ${(S.user && S.user.role_is_admin) ? `
    <div class="card admin-card danger-zone">
      <div class="admin-head"><h3>\u26A0 Factory Reset (Administrators Only)</h3></div>
      <div class="hint-box" style="margin-top:10px">The <b>Factory Reset</b> button erases <b>all application data</b>: every sample, uploaded COA / Sample Chart / validation file, avatar and branding image, backup archive, user, role, chat message, audit entry and setting. The database is recreated fresh with the default administrator account (<code>admin</code> / <code>admin123</code>) and all users are signed out.<br><br><b>This cannot be undone.</b></div>
      <div style="margin-top:12px"><button class="btn danger solid" id="btnFactoryReset" type="button">\u26A0 Factory Reset&hellip;</button></div>
    </div>` : ''}`;

  const frBtn = $('#btnFactoryReset');
  if (frBtn) frBtn.onclick = () => openFactoryResetModal();

  const reload = () => renderAdminData();
  $('#btnSaveBackupSettings').onclick = async () => {
    const unit = $('#bkPeriodUnit').value;
    const value = parseFloat($('#bkPeriodValue').value);
    if (Number.isNaN(value) || value < 0) { toast('Enter a backup period of 0 or more (0 = automatic backup off)', 'error'); return; }
    if ((unit === 'months' || unit === 'years') && !Number.isInteger(value)) { toast('A backup period in months or years must be a whole number', 'error'); return; }
    try {
      await api('/api/admin/backup-settings', { method: 'PUT', json: { period_unit: unit, period_value: value, keep: parseInt($('#bkKeep').value, 10) } });
      toast('Backup settings saved', 'success');
      reload();
    } catch (e) { toast(errText(e), 'error'); }
  };
  $('#btnBackupNow').onclick = async () => {
    const btn = $('#btnBackupNow');
    btn.disabled = true;
    try {
      const r = await api('/api/admin/backup-now', { method: 'POST', json: {} });
      toast(`Backup created: ${r.name} (${fmtBytes(r.size)})`, 'success');
      reload();
    } catch (e) { toast(errText(e), 'error'); btn.disabled = false; }
  };
  const restoreAndReload = async (fn, okMsg) => {
    try {
      await fn();
      toast(okMsg + ' Reloading the program...', 'success', '', 4000);
      setTimeout(() => location.reload(), 1200);
    } catch (e) { toast(errText(e), 'error'); }
  };
  $('#btnImportArchive').onclick = () => {
    const inp = document.createElement('input');
    inp.type = 'file'; inp.accept = '.zip';
    inp.onchange = async () => {
      if (!inp.files.length) return;
      const fd = new FormData(); fd.append('file', inp.files[0]);
      try {
        const r = await api('/api/admin/backups/upload', { method: 'POST', body: fd });
        toast(`Archive imported into the backup library: ${r.name}`, 'success');
        reload();
      } catch (e) { toast(errText(e), 'error'); }
    };
    inp.click();
  };
  $('#btnRestoreFile').onclick = () => {
    const inp = document.createElement('input');
    inp.type = 'file'; inp.accept = '.zip';
    inp.onchange = async () => {
      if (!inp.files.length) return;
      const ok = await confirmDialog('Restore from Archive File',
        `Restore the backup <b>${esc(inp.files[0].name)}</b>?<br><br>The current database and uploaded files will be replaced with the archive contents. A safety archive of the current state is created first.`,
        'Restore Backup', true);
      if (!ok) return;
      const fd = new FormData(); fd.append('file', inp.files[0]);
      restoreAndReload(() => api('/api/admin/backups/restore-upload', { method: 'POST', body: fd }), 'Backup restored.');
    };
    inp.click();
  };
  body.onclick = async (e) => {
    const btn = e.target.closest('[data-bact]');
    if (!btn) return;
    const name = btn.dataset.name;
    const act = btn.dataset.bact;
    if (act === 'download') {
      downloadProtected('/api/admin/backups/' + encodeURIComponent(name) + '/download', name);
    } else if (act === 'restore') {
      const ok = await confirmDialog('Restore Backup',
        `Restore the backup <b>${esc(name)}</b>?<br><br>The current database and uploaded COA / Chart files will be replaced with the archive contents. A safety archive of the current state is created first.`,
        'Restore Backup', true);
      if (!ok) return;
      restoreAndReload(() => api('/api/admin/backups/' + encodeURIComponent(name) + '/restore', { method: 'POST', json: {} }), 'Backup restored.');
    } else if (act === 'delete') {
      const ok = await confirmDialog('Delete Backup Archive', `Delete the backup archive <b>${esc(name)}</b>? The archive file is removed permanently.`, 'Delete Archive', true);
      if (!ok) return;
      try {
        await api('/api/admin/backups/' + encodeURIComponent(name), { method: 'DELETE' });
        toast('Backup archive deleted', 'success');
        reload();
      } catch (err) { toast(errText(err), 'error'); }
    }
  };
}

function openFactoryResetModal() {
  const m = openModal({
    title: '\u26A0 Factory Reset \u2014 Erase All Data',
    size: 'sm',
    dismissible: false,
    body: `<div class="modal-msg">
        <div class="hint-box" style="background:#fef2f2;border:1px solid #fecaca;color:#7f1d1d;font-size:13px">
          This permanently erases <b>all application data</b>: samples, uploaded COA / Sample Chart / validation files, avatars, branding, backups, users, roles, chat, audit trail and settings. A fresh database is created with the default administrator account <code>admin</code> / <code>admin123</code>, and everyone is signed out.<br><br><b>This cannot be undone.</b>
        </div>
        <div class="field" style="margin-top:12px"><label>Verification step 1: type <code>DELETE ALL DATA</code> to confirm</label><input id="frConfirm" autocomplete="off" placeholder="DELETE ALL DATA"></div>
        <div class="field"><label>Verification step 2: your administrator password</label><input id="frPass" type="password" autocomplete="current-password"></div>
        <div class="err-list hidden" id="frErr"></div>
      </div>`,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn danger solid" data-act="ok" type="button" disabled>Erase All Data</button>`,
  });
  const inp = m.bodyEl.querySelector('#frConfirm');
  const pass = m.bodyEl.querySelector('#frPass');
  const err = m.bodyEl.querySelector('#frErr');
  const okBtn = m.footerEl.querySelector('[data-act="ok"]');
  const refresh = () => {
    okBtn.disabled = !(inp.value.trim().toUpperCase() === 'DELETE ALL DATA' && pass.value.length > 0);
  };
  inp.addEventListener('input', refresh);
  pass.addEventListener('input', refresh);
  setTimeout(() => inp.focus(), 40);
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  okBtn.onclick = async () => {
    if (okBtn.disabled) return;
    err.classList.add('hidden');
    okBtn.disabled = true;
    okBtn.textContent = 'Erasing...';
    try {
      const r = await api('/api/admin/factory-reset', { method: 'POST', json: { confirm: inp.value.trim(), password: pass.value } });
      m.close();
      toast(r.message || 'Factory reset complete. Sign in with admin / admin123.', 'success', 'Factory Reset Complete', 7000);
      S.validationProducts = [];
      S.validationProductId = null;
      S.validationTotalFiles = 0;
      if (typeof refreshBranding === 'function') refreshBranding();
      forceLogout('Factory reset complete. Sign in with the default administrator account: admin / admin123.');
    } catch (e) {
      err.textContent = errText(e);
      err.classList.remove('hidden');
      okBtn.disabled = false;
      okBtn.textContent = 'Erase All Data';
    }
  };
}
