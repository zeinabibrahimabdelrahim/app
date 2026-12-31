'use strict';

/* =====================================================================
   EXCEL SHEET VALIDATION (Validation products & files)
===================================================================== */

let valInitDone = false;

const VAL_ACCEPT = '.xlsx,.xlsm,.xls,.csv,.pdf,application/pdf,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

function valSelectedProduct() {
  return (S.validationProducts || []).find((p) => p.id === S.validationProductId) || null;
}

function valKindPill(kind) {
  return kind === 'pdf'
    ? '<span class="pill-tag red">PDF</span>'
    : '<span class="pill-tag green">Excel</span>';
}

function initValidationView() {
  if (valInitDone) { loadValidation(); return; }
  valInitDone = true;
  const q = $('#valQ');
  q.addEventListener('input', debounce(() => loadValidation(), 300));
  $('#valRefresh').onclick = () => loadValidation();
  const addBtn = $('#valAddProduct');
  if (!has('validation.upload')) addBtn.classList.add('hidden');
  addBtn.onclick = () => openValidationProductModal();
  $('#valProductList').addEventListener('click', (e) => {
    const item = e.target.closest('[data-pid]');
    if (!item) return;
    S.validationProductId = +item.dataset.pid;
    renderValidation();
  });
  $('#valDetail').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-vact]');
    if (!btn) return;
    const act = btn.dataset.vact;
    if (act === 'upload') openValidationUploadPicker();
    else if (act === 'rename') openValidationRenameModal();
    else if (act === 'delete-product') deleteValidationProduct();
    else if (act === 'download') downloadProtected('/api/validation/files/' + btn.dataset.fid + '/download', btn.dataset.name || 'file');
    else if (act === 'replace') openValidationReplacePicker(+btn.dataset.fid);
    else if (act === 'delete-file') deleteValidationFile(+btn.dataset.fid, btn.dataset.name || '');
  });
  loadValidation();
}

async function loadValidation(silent) {
  const qi = $('#valQ');
  const q = qi ? qi.value.trim() : '';
  try {
    const r = await api('/api/validation/products' + (q ? '?q=' + encodeURIComponent(q) : ''));
    S.validationProducts = r.products || [];
    S.validationTotalFiles = r.total_files || 0;
    if (!S.validationProducts.some((p) => p.id === S.validationProductId)) {
      S.validationProductId = S.validationProducts.length ? S.validationProducts[0].id : null;
    }
    renderValidation();
  } catch (e) {
    if (!silent) {
      const list = $('#valProductList');
      if (list) list.innerHTML = `<div class="val-empty">${esc(errText(e))}</div>`;
      const detail = $('#valDetail');
      if (detail) detail.innerHTML = '';
    }
  }
}

function renderValidation() {
  const list = $('#valProductList');
  const detail = $('#valDetail');
  if (!list || !detail) return;
  const products = S.validationProducts || [];
  const listScroll = list.scrollTop;
  $('#valCount').textContent = products.length
    ? `${products.length} product(s) \u00b7 ${S.validationTotalFiles || 0} file(s)`
    : '';

  if (!products.length) {
    const hasQ = ($('#valQ').value || '').trim();
    list.innerHTML = `<div class="val-empty">${hasQ ? 'No registered product matches your search.' : 'No validation products registered yet.' + (has('validation.upload') ? '<br><br>Press <b>+ Register Product</b> to add the first product.' : '')}</div>`;
  } else {
    list.innerHTML = products.map((p) => `
      <div class="val-item ${p.id === S.validationProductId ? 'on' : ''}" data-pid="${p.id}" title="Show validation files of this product">
        <div class="val-item-name">${esc(p.name)}</div>
        <div class="val-item-meta">
          <span class="pill-tag green">${p.excel_count} Excel</span>
          <span class="pill-tag red">${p.pdf_count} PDF</span>
          <span>${esc(truncate(p.created_by_name || '', 24))}${p.created_at ? ' \u00b7 ' + esc((p.created_at || '').slice(0, 10)) : ''}</span>
        </div>
      </div>`).join('');
  }
  list.scrollTop = listScroll;

  const p = valSelectedProduct();
  if (!p) {
    detail.innerHTML = `<div class="val-empty big">${products.length ? 'Select a product from the list to see its validation files.' : 'Register a product name, then upload its Excel Sheet Validation files (Excel or PDF). You can upload several files for each product.'}</div>`;
    return;
  }
  const canUpload = has('validation.upload');
  const canReplace = has('validation.replace');
  const canDelete = has('validation.delete');
  const canDownload = has('validation.download');
  const prevWrap = $('#valFilesWrap');
  const fileScroll = prevWrap ? prevWrap.scrollTop : 0;

  const rows = (p.files || []).map((f) => `
    <tr>
      <td class="val-fname">${esc(f.original_name)}</td>
      <td>${valKindPill(f.kind)}</td>
      <td style="white-space:nowrap">${fmtBytes(f.size)}</td>
      <td>${esc(f.uploaded_by_name || '')}</td>
      <td style="white-space:nowrap">${esc(f.uploaded_at || '')}</td>
      <td><div class="actions">
        ${canDownload ? `<button class="btn small accent" data-vact="download" data-fid="${f.id}" data-name="${esc(f.original_name)}" title="Download this file">Download</button>` : ''}
        ${canReplace ? `<button class="btn small" data-vact="replace" data-fid="${f.id}" title="Replace this file with a new version">Replace</button>` : ''}
        ${canDelete ? `<button class="btn small danger" data-vact="delete-file" data-fid="${f.id}" data-name="${esc(f.original_name)}" title="Delete this file">Delete</button>` : ''}
      </div></td>
    </tr>`).join('');

  detail.innerHTML = `
    <div class="val-main-head">
      <div class="val-main-title">${esc(p.name)}</div>
      <span class="pill-tag green">${p.excel_count} Excel</span>
      <span class="pill-tag red">${p.pdf_count} PDF</span>
      <span class="spacer"></span>
      ${canUpload ? `<button class="btn primary" data-vact="upload" title="Upload one or more Excel / PDF validation files for this product">&#8682; Upload Files</button>` : ''}
      ${canUpload ? `<button class="btn" data-vact="rename" title="Rename this product">Rename</button>` : ''}
      ${canDelete ? `<button class="btn danger" data-vact="delete-product" title="Delete this product with all of its validation files">Delete Product</button>` : ''}
    </div>
    <div class="val-sub">Registered by ${esc(p.created_by_name || '')}${p.created_at ? ' on ' + esc(p.created_at) : ''}${p.updated_at ? ' \u00b7 last change ' + esc(p.updated_at) : ''}</div>
    <div class="hint-box">Each product has its own set of validation files. Files may be <b>Excel</b> (.xlsx, .xlsm, .xls, .csv) or <b>PDF</b> (.pdf) and there is no limit on the number of files per product.</div>
    <div class="val-files-wrap" id="valFilesWrap">
      <table class="admin-table val-table">
        <thead><tr><th>File Name</th><th>Type</th><th>Size</th><th>Uploaded By</th><th>Uploaded At</th><th>Actions</th></tr></thead>
        <tbody>${rows || `<tr><td colspan="6" class="muted">No files uploaded for this product yet.${canUpload ? ' Press <b>Upload Files</b> to add Excel or PDF files.' : ''}</td></tr>`}</tbody>
      </table>
    </div>`;
  const wrap = $('#valFilesWrap');
  if (wrap) wrap.scrollTop = fileScroll;
}

function openValidationProductModal() {
  const m = openModal({
    title: 'Register Validation Product',
    size: 'sm',
    body: `<div class="field"><label>Product Name</label><input id="valProdName" placeholder="e.g. Paracetamol 500 mg Tablets" maxlength="200" autocomplete="off">
      <span class="hint">Register the product name, then upload its Excel Sheet Validation files (Excel or PDF).</span></div>
      <div class="err-list hidden" id="valProdErr"></div>`,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">Register Product</button>`,
  });
  const inp = m.bodyEl.querySelector('#valProdName');
  const err = m.bodyEl.querySelector('#valProdErr');
  setTimeout(() => inp.focus(), 30);
  const submit = async () => {
    const name = inp.value.trim();
    if (!name) { err.textContent = 'Product name is required'; err.classList.remove('hidden'); inp.focus(); return; }
    const btn = m.footerEl.querySelector('[data-act="ok"]');
    btn.disabled = true;
    try {
      const r = await api('/api/validation/products', { method: 'POST', json: { name } });
      m.close();
      toast(`Product registered: ${r.product.name}`, 'success');
      S.validationProductId = r.product.id;
      await loadValidation();
    } catch (e) {
      err.textContent = errText(e); err.classList.remove('hidden'); btn.disabled = false; inp.focus();
    }
  };
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = submit;
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
}

function openValidationRenameModal() {
  const p = valSelectedProduct();
  if (!p) return;
  const m = openModal({
    title: 'Rename Validation Product',
    size: 'sm',
    body: `<div class="field"><label>Product Name</label><input id="valRename" value="${esc(p.name)}" maxlength="200" autocomplete="off"><span class="hint">Renaming keeps all uploaded files attached to this product.</span></div>
      <div class="err-list hidden" id="valRenameErr"></div>`,
    footer: `<button class="btn" data-act="cancel" type="button">Cancel</button>
             <button class="btn primary" data-act="ok" type="button">Save Name</button>`,
  });
  const inp = m.bodyEl.querySelector('#valRename');
  const err = m.bodyEl.querySelector('#valRenameErr');
  setTimeout(() => { inp.focus(); inp.select(); }, 30);
  const submit = async () => {
    const name = inp.value.trim();
    if (!name) { err.textContent = 'Product name is required'; err.classList.remove('hidden'); return; }
    const btn = m.footerEl.querySelector('[data-act="ok"]');
    btn.disabled = true;
    try {
      await api('/api/validation/products/' + p.id, { method: 'PUT', json: { name } });
      m.close();
      toast('Product renamed', 'success');
      await loadValidation();
    } catch (e) {
      err.textContent = errText(e); err.classList.remove('hidden'); btn.disabled = false;
    }
  };
  m.footerEl.querySelector('[data-act="cancel"]').onclick = () => m.close();
  m.footerEl.querySelector('[data-act="ok"]').onclick = submit;
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
}

async function deleteValidationProduct() {
  const p = valSelectedProduct();
  if (!p) return;
  const ok = await confirmDialog(
    'Delete Validation Product',
    `Delete the product <b>${esc(p.name)}</b> and all of its validation files (${p.file_count} file(s))?<br><br><b style="color:#b91c1c">This cannot be undone.</b>`,
    'Delete Product', true
  );
  if (!ok) return;
  try {
    await api('/api/validation/products/' + p.id, { method: 'DELETE' });
    toast('Product deleted', 'success');
    S.validationProductId = null;
    await loadValidation();
  } catch (e) { toast(errText(e), 'error'); }
}

function openValidationUploadPicker() {
  const p = valSelectedProduct();
  if (!p) return;
  const inp = document.createElement('input');
  inp.type = 'file';
  inp.multiple = true;
  inp.accept = VAL_ACCEPT;
  inp.onchange = async () => {
    if (!inp.files || !inp.files.length) return;
    const files = Array.from(inp.files);
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f, f.name));
    const t = toast(`Uploading ${files.length} file(s) for ${p.name}\u2026`, 'info', '', 12000);
    try {
      const r = await api('/api/validation/products/' + p.id + '/files', { method: 'POST', body: fd });
      if (t) t.remove();
      const saved = r.saved || [];
      const errors = r.errors || [];
      if (saved.length) toast(`${saved.length} file(s) uploaded for ${p.name}`, 'success');
      errors.forEach((er) => toast(`${er.name}: ${er.error}`, 'error', 'File not uploaded', 7000));
      if (!saved.length && !errors.length) toast('No files were uploaded', 'info');
      await loadValidation();
    } catch (e) {
      if (t) t.remove();
      toast(errText(e), 'error', 'Upload failed', 7000);
    }
  };
  inp.click();
}

function openValidationReplacePicker(fid) {
  const inp = document.createElement('input');
  inp.type = 'file';
  inp.accept = VAL_ACCEPT;
  inp.onchange = async () => {
    if (!inp.files || !inp.files.length) return;
    const fd = new FormData();
    fd.append('file', inp.files[0], inp.files[0].name);
    try {
      await api('/api/validation/files/' + fid + '/replace', { method: 'POST', body: fd });
      toast('Validation file replaced', 'success');
      await loadValidation();
    } catch (e) { toast(errText(e), 'error', 'Replace failed', 7000); }
  };
  inp.click();
}

async function deleteValidationFile(fid, name) {
  const ok = await confirmDialog(
    'Delete Validation File',
    `Delete the validation file <b>${esc(name)}</b>?<br><br><b style="color:#b91c1c">This cannot be undone.</b>`,
    'Delete File', true
  );
  if (!ok) return;
  try {
    await api('/api/validation/files/' + fid, { method: 'DELETE' });
    toast('Validation file deleted', 'success');
    await loadValidation();
  } catch (e) { toast(errText(e), 'error'); }
}
