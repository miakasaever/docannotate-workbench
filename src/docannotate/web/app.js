(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const state = { samples: [], datasets: [], page: null, saved: null, selected: null, imageUrl: null,
    pending: [], timer: null, busy: false, actionBusy: false, loading: false, composing: false,
    drawing: false, drag: null, dirty: false, bboxFilter: 'pending' };

  function escText(value) { return value == null ? '' : String(value); }
  function selectedRegion() { return state.page?.regions.find((r) => r.id === state.selected) || null; }
  function locked() { return state.busy || state.actionBusy || state.loading || !!state.drag; }
  function syncControls() {
    for (const id of ['prevSample', 'nextSample', 'drawToggle', 'bboxPendingTab', 'bboxReviewedTab',
      'imageFile', 'ocrFile', 'datasetId', 'datasetVersion', 'datasetSplit', 'membershipSha']) {
      $(id).disabled = locked() || (id === 'drawToggle' && !state.page);
    }
    for (const button of document.querySelectorAll('.sample-item,.bbox-review-item')) button.disabled = locked();
    for (const id of ['exportZip', 'exportJson']) $(id).setAttribute('aria-disabled', String(locked() || state.dirty || state.composing));
    updateImportButton();
  }
  function randomId() { return crypto.randomUUID().replaceAll('-', ''); }
  function statusLabel(status) { return status === 'confirmed' ? '已确认' : status === 'ignored' ? '非文字 / 误检' : '待校对'; }
  function setStatus(message, kind = '') {
    const node = $('saveStatus'); node.textContent = message; node.style.color = kind === 'error' ? '#9a5550' : '';
  }
  function apiError(payload, response) {
    return new Error(payload?.error === 'REVISION_CONFLICT'
      ? '页面版本已变化，请保留当前草稿并刷新核对；未覆盖其他保存'
      : (payload?.message || payload?.error || `HTTP ${response.status}`));
  }
  function canonicalJSON(value) {
    if (Array.isArray(value)) return '[' + value.map(canonicalJSON).join(',') + ']';
    if (value !== null && typeof value === 'object')
      return '{' + Object.keys(value).sort().map((key) => JSON.stringify(key) + ':' + canonicalJSON(value[key])).join(',') + '}';
    return JSON.stringify(value);
  }

  async function refreshSamples() {
    const [response, datasetResponse] = await Promise.all([
      fetch('/api/samples', { cache: 'no-store' }), fetch('/api/datasets', { cache: 'no-store' })
    ]);
    if (!response.ok || !datasetResponse.ok) throw new Error('无法读取本地样本或批次进度');
    state.samples = (await response.json()).samples;
    state.datasets = (await datasetResponse.json()).datasets;
    renderDatasetProgress();
    $('sampleCount').textContent = state.samples.length;
    const list = $('sampleList'); list.replaceChildren();
    if (!state.samples.length) {
      const empty = document.createElement('div'); empty.className = 'empty-list'; empty.textContent = '导入图片和 OCRPage 后开始。'; list.append(empty); return;
    }
    for (const sample of state.samples) {
      const button = document.createElement('button'); button.className = `sample-item${sample.sample_id === state.page?.sample_id ? ' selected' : ''}`;
      button.disabled = locked();
      button.type = 'button'; button.addEventListener('click', () => openSample(sample.sample_id));
      const name = document.createElement('span'); name.className = 'sample-name'; name.textContent = sample.source_image_name;
      const meta = document.createElement('span'); meta.className = 'sample-meta';
      const count = document.createElement('span'); count.textContent = `${sample.confirmed_count}/${sample.region_count} 文字 · 框待核 ${sample.bbox_pending_count}`;
      const allAxesComplete = sample.complete && sample.bbox_review_complete;
      const dot = document.createElement('i'); dot.className = `sample-dot${allAxesComplete ? ' complete' : ''}`;
      dot.title = allAxesComplete ? '文字与 bbox 均完成' : '文字或 bbox 仍有待处理项';
      dot.setAttribute('aria-label', dot.title);
      meta.append(count, dot); button.append(name, meta); list.append(button);
    }
  }

  function renderDatasetProgress() {
    $('datasetCount').textContent = state.datasets.length;
    const list = $('datasetList'); list.replaceChildren();
    if (!state.datasets.length) {
      const empty = document.createElement('div'); empty.className = 'empty-list'; empty.textContent = '导入样本后显示批次进度。'; list.append(empty); return;
    }
    for (const dataset of state.datasets) {
      const card = document.createElement('article'); card.className = `dataset-progress-item${dataset.completed ? ' completed' : ''}`;
      const title = document.createElement('strong');
      title.textContent = dataset.dataset_id || '来源未标明';
      const badge = document.createElement('span'); badge.className = 'dataset-completion-badge';
      badge.textContent = dataset.completed ? '当前批次已完成' : '标注进行中';
      const metadata = document.createElement('p'); metadata.className = 'dataset-progress-meta';
      metadata.textContent = `${dataset.dataset_version || '版本未知'} · ${dataset.split || '划分未知'} · ${dataset.sample_count} 页`;
      const text = document.createElement('p'); text.className = 'dataset-axis-progress';
      text.textContent = `文字 ${dataset.text_complete_sample_count}/${dataset.sample_count} 页 · bbox ${dataset.bbox_review_complete_sample_count}/${dataset.sample_count} 页`;
      const scope = document.createElement('p'); scope.className = 'dataset-scope-note';
      scope.textContent = `当前导入样本；来源身份${dataset.identity_complete ? '完整' : '不完整'}`;
      card.append(title, badge, metadata, text, scope); list.append(card);
    }
  }

  async function openSample(sampleId) {
    if (locked()) return;
    state.loading = true; renderEditor(); renderBboxChecklist();
    let nextImageUrl = null;
    try {
      if (state.dirty && !await savePending('切换样本前保存')) return;
      const response = await fetch(`/api/samples/${sampleId}`, { cache: 'no-store' });
      const payload = await response.json();
      if (!response.ok) throw apiError(payload, response);
      const imageResponse = await fetch(payload.image_url, { cache: 'no-store' });
      if (!imageResponse.ok) throw new Error('无法加载当前样本原图');
      nextImageUrl = URL.createObjectURL(await imageResponse.blob());
      const preview = new Image(); preview.src = nextImageUrl;
      await preview.decode();
      if (preview.naturalWidth !== payload.width || preview.naturalHeight !== payload.height)
        throw new Error('原图尺寸与样本坐标不一致');
      // Publish the page and its decoded image together. Slow/failed image
      // requests must never expose new boxes over the preceding sample.
      if (state.imageUrl) URL.revokeObjectURL(state.imageUrl);
      state.page = payload; state.saved = structuredClone(payload); state.selected = payload.regions[0]?.id || null;
      state.bboxFilter = 'pending';
      state.imageUrl = nextImageUrl; nextImageUrl = null;
      $('sourceImage').src = state.imageUrl;
      $('imageDimensions').textContent = `${payload.width} × ${payload.height} px`;
      $('boxes').setAttribute('viewBox', `0 0 ${payload.width} ${payload.height}`);
      $('currentName').textContent = payload.source_image_name;
      $('sourceMeta').textContent = `${payload.ocr_model} · ${payload.ocr_backend} ${payload.ocr_backend_version} · 导入建议，不在此页运行 OCR`;
      state.drawing = false; $('drawToggle').setAttribute('aria-pressed', 'false');
      $('drawToggle').textContent = '＋ 添加文本框'; $('drawHint').hidden = true;
      $('imageSurface').hidden = false; $('canvasEmpty').hidden = true;
      state.dirty = false; state.pending = [];
      renderEditor(); renderBoxes(); updateProgress(); await refreshSamples();
      setStatus(`已加载 · 修订 ${payload.revision}`);
    } catch (error) {
      if (nextImageUrl) URL.revokeObjectURL(nextImageUrl);
      setStatus(`加载失败：${error.message}`, 'error');
    } finally { state.loading = false; renderEditor(); renderBboxChecklist(); }
  }

  function renderBoxes() {
    const svg = $('boxes'); svg.replaceChildren();
    if (!state.page) return;
    for (let i = 0; i < state.page.regions.length; i++) {
      const region = state.page.regions[i];
      const box = state.drag?.id === region.id && state.drag.current ? state.drag.current : region.bbox;
      const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      rect.setAttribute('x', box.x1); rect.setAttribute('y', box.y1);
      rect.setAttribute('width', box.x2 - box.x1); rect.setAttribute('height', box.y2 - box.y1);
      rect.dataset.region = region.id; rect.dataset.index = String(i);
      rect.classList.add('box');
      rect.classList.add(region.bbox_review_status === 'confirmed' ? 'reviewed' : 'pending');
      if (region.id === state.selected) rect.classList.add('selected');
      if (region.status === 'ignored') rect.classList.add('ignored');
      if (region.source_span_id == null) rect.classList.add('manual');
      svg.append(rect);
      if (region.id === state.selected && region.status !== 'ignored') {
        const handle = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
        handle.setAttribute('x', box.x2 - 8); handle.setAttribute('y', box.y2 - 8);
        handle.setAttribute('width', '16'); handle.setAttribute('height', '16'); handle.setAttribute('rx', '3');
        handle.setAttribute('fill', '#9b7110'); handle.setAttribute('stroke', '#fff'); handle.setAttribute('stroke-width', '2');
        handle.setAttribute('vector-effect', 'non-scaling-stroke'); handle.dataset.region = region.id; handle.dataset.resize = 'true';
        svg.append(handle);
      }
    }
  }

  function renderBboxChecklist() {
    const regions = state.page?.regions || [];
    const pending = regions.filter((region) => region.bbox_review_status === 'pending');
    const reviewed = regions.filter((region) => region.bbox_review_status === 'confirmed');
    $('bboxPendingCount').textContent = pending.length;
    $('bboxReviewedCount').textContent = reviewed.length;
    $('bboxReviewSummary').textContent = `待确认 ${pending.length} · 无需再核 ${reviewed.length}`;
    const showPending = state.bboxFilter === 'pending';
    $('bboxPendingTab').classList.toggle('selected', showPending);
    $('bboxReviewedTab').classList.toggle('selected', !showPending);
    $('bboxPendingTab').setAttribute('aria-selected', String(showPending));
    $('bboxReviewedTab').setAttribute('aria-selected', String(!showPending));
    const list = $('bboxReviewList'); list.replaceChildren();
    const visible = showPending ? pending : reviewed;
    if (!visible.length) {
      const empty = document.createElement('p'); empty.className = 'bbox-list-empty';
      empty.textContent = showPending ? '没有待确认的框。' : '还没有已核实的框。';
      list.append(empty); return;
    }
    for (const region of visible) {
      const index = regions.findIndex((item) => item.id === region.id) + 1;
      const row = document.createElement('button'); row.type = 'button';
      row.disabled = locked(); row.dataset.region = region.id;
      row.className = `bbox-review-item${region.id === state.selected ? ' selected' : ''}`;
      row.setAttribute('aria-current', String(region.id === state.selected));
      const top = document.createElement('span'); top.className = 'bbox-review-item-top';
      const title = document.createElement('strong'); title.textContent = `框 ${String(index).padStart(2, '0')}`;
      const badge = document.createElement('span'); badge.className = `bbox-review-badge ${region.bbox_review_status}`;
      badge.textContent = region.bbox_review_status === 'pending' ? '待确认' :
        (region.status === 'ignored' ? '误检已核实' : '无需再核');
      top.append(title, badge);
      const snippet = document.createElement('span'); snippet.className = 'bbox-review-snippet';
      const text = region.human_text != null ? (region.human_text === '' ? '（人工文本为空）' : region.human_text) :
        region.suggestion_text == null ? (region.source_span_id == null ? '人工新增文本框' : 'OCR 未识别到文字') :
        (region.suggestion_text === '' ? '（OCR 建议为空）' : region.suggestion_text);
      snippet.textContent = text.length > 44 ? `${text.slice(0, 44)}…` : text;
      const coords = document.createElement('span'); coords.className = 'bbox-review-coords';
      coords.textContent = `x1 ${region.bbox.x1}, y1 ${region.bbox.y1} · x2 ${region.bbox.x2}, y2 ${region.bbox.y2}`;
      row.append(top, snippet, coords);
      row.addEventListener('click', () => {
        if (locked()) return;
        state.selected = region.id; renderEditor(); renderBoxes(); renderBboxChecklist();
        const box = [...$('boxes').querySelectorAll('[data-region]')].find((item) => item.dataset.region === region.id);
        box?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      });
      list.append(row);
    }
  }

  function renderEditor() {
    syncControls();
    const region = selectedRegion();
    $('noRegion').hidden = !!region; $('regionEditor').hidden = !region;
    if (!region) { $('regionStatus').textContent = '未选择'; $('regionStatus').className = 'status-chip'; return; }
    $('regionStatus').textContent = statusLabel(region.status);
    $('regionStatus').className = `status-chip ${region.status}`;
    $('regionIndex').textContent = `文本区域 ${state.page.regions.findIndex((r) => r.id === region.id) + 1}`;
    $('regionId').textContent = region.source_span_id ? `OCR ID · ${region.source_span_id}` : `人工新增 · ${region.id}`;
    $('suggestionText').textContent = region.suggestion_text == null ? '无 OCR 初始文字（请对照原图填写）' : (region.suggestion_text === '' ? '（OCR 建议为空字符串）' : region.suggestion_text);
    $('confidence').textContent = region.suggestion_confidence == null ? '' : `分数 ${Number(region.suggestion_confidence).toFixed(3)}`;
    const alt = $('alternatives'); alt.replaceChildren();
    if (region.suggestion_text != null && region.status !== 'ignored') {
      const adopt = document.createElement('button'); adopt.className = 'alternative-button'; adopt.type = 'button'; adopt.textContent = '采用 OCR 建议为初稿';
      adopt.disabled = locked();
      adopt.addEventListener('click', () => applySuggestion(region.suggestion_text, 'ocr_suggestion')); alt.append(adopt);
    }
    for (let i = 0; i < region.alternatives.length; i++) {
      const choice = document.createElement('button'); choice.className = 'alternative-button'; choice.type = 'button';
      choice.textContent = `候选 ${i + 2}：${region.alternatives[i]}`;
      choice.disabled = locked() || region.status === 'ignored';
      choice.addEventListener('click', () => applySuggestion(region.alternatives[i], 'ocr_alternative')); alt.append(choice);
    }
    $('suggestionSource').textContent = region.suggestion_score_type ? `分数语义：${region.suggestion_score_type}（未经校准，仅作参考）` : '来源：OCRPage 初始识别结果';
    const humanText = region.human_text == null ? '' : region.human_text;
    if ($('humanText').value !== humanText) $('humanText').value = humanText;
    for (const key of ['x1', 'y1', 'x2', 'y2']) $(key).value = region.bbox[key];
    $('humanText').disabled = region.status === 'ignored' || locked();
    for (const key of ['x1', 'y1', 'x2', 'y2']) $(key).disabled = region.status === 'ignored' || locked();
    $('saveDraft').disabled = region.status === 'ignored' || locked();
    $('confirmText').disabled = region.status === 'ignored' || locked();
    $('ignoreRegion').hidden = region.status === 'ignored'; $('restoreRegion').hidden = region.status !== 'ignored';
    $('ignoreRegion').disabled = locked(); $('restoreRegion').disabled = locked();
    $('bboxReviewStatus').textContent = region.bbox_review_status === 'pending' ? '待确认' :
      (region.status === 'ignored' ? '已核实为误检' : '已确认，无需再核');
    $('bboxReviewStatus').className = `bbox-current-status ${region.bbox_review_status}`;
    $('confirmBbox').hidden = region.bbox_review_status === 'confirmed' || region.status === 'ignored';
    $('confirmBbox').disabled = locked();
    $('confirmText').textContent = region.bbox_review_status === 'pending'
      ? '确认人工文本与此框' : '确认人工文本（此框已核）';
  }

  function updateProgress() {
    renderBboxChecklist();
    if (!state.page) {
      $('progressText').textContent = '—'; $('progressBar').style.width = '0%';
      $('bboxProgressText').textContent = '—'; $('bboxProgressBar').style.width = '0%'; return;
    }
    const complete = state.page.regions.filter((r) => r.status !== 'unreviewed').length;
    const confirmed = state.page.regions.filter((r) => r.status === 'confirmed').length;
    const bboxReviewed = state.page.regions.filter((r) => r.bbox_review_status === 'confirmed').length;
    const bboxPending = state.page.regions.length - bboxReviewed;
    const total = state.page.regions.length;
    $('progressText').textContent = `${confirmed} 条已确认 · ${complete}/${total} 项已处理`;
    $('progressBar').style.width = `${total ? complete / total * 100 : 0}%`;
    $('bboxProgressText').textContent = `已核 ${bboxReviewed}/${total} · 待核 ${bboxPending}`;
    $('bboxProgressBar').style.width = `${total ? bboxReviewed / total * 100 : 100}%`;
    $('exportReadiness').textContent = !total ? '还没有文字框，可在原图上框选第一处。' : complete !== total
      ? `还有 ${total - complete} 个区域文字未确认；${bboxPending} 个 bbox 待核。`
      : (bboxPending === 0
        ? '此页文字与 bbox 均已完成，可作为基准候选。'
        : `文字已处理；仍有 ${bboxPending} 个 bbox 待核，当前批次尚未完成。`);
  }

  function appendPending(action) {
    if (action.kind === 'text_edited') {
      const at = state.pending.findLastIndex((item) => item.kind === 'text_edited' && item.region_id === action.region_id);
      if (at >= 0) { state.pending[at] = action; return; }
    }
    state.pending.push(action);
  }
  function action(kind, regionId) {
    // Match the contract's UTC datetime serialization exactly so a verified
    // readback can compare the entire accepted update without dropping fields.
    const timestamp = new Date().toISOString().replace(/\.(\d{3})Z$/,
      (_, milliseconds) => milliseconds === '000' ? 'Z' : `.${milliseconds}000Z`);
    return { action_id: randomId(), region_id: regionId, kind, before_sha256: null,
      after_sha256: null, at_utc: timestamp };
  }
  function flush(kind, regionId) {
    if (!state.page) return;
    appendPending(action(kind, regionId));
    state.dirty = true; setStatus('有未保存修改'); syncControls(); scheduleSave();
  }

  function scheduleSave() {
    clearTimeout(state.timer);
    if (state.dirty && !state.drag && !state.composing)
      state.timer = setTimeout(() => savePending('自动保存人工草稿'), 700);
  }

  async function savePending(label = '保存标注', transaction = null) {
    clearTimeout(state.timer);
    if (state.busy || state.drag || state.composing) return false;
    if (!state.page || (!state.dirty && !transaction)) return true;
    state.busy = true; renderEditor(); renderBboxChecklist(); setStatus(label + '…');
    const proposed = structuredClone(transaction?.page || state.page);
    proposed.revision = state.saved.revision + 1;
    proposed.actions = [...state.saved.actions, ...(transaction?.actions || state.pending)];
    try {
      let payload, recovered = false;
      try {
        const response = await fetch(`/api/samples/${proposed.sample_id}`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(proposed), cache: 'no-store'
        });
        payload = await response.json();
        if (!response.ok) throw apiError(payload, response);
      } catch (error) {
        // A lost response does not prove the write failed. Read back once and
        // accept only an exact match, including revision and action identities.
        let current = null;
        try {
          const response = await fetch(`/api/samples/${proposed.sample_id}`, { cache: 'no-store' });
          if (response.ok) current = await response.json();
        } catch (_) { /* The original failure remains explicit below. */ }
        if (current === null || canonicalJSON(current) !== canonicalJSON(proposed)) throw error;
        payload = current; recovered = true;
      }
      state.page = payload; state.saved = structuredClone(payload); state.pending = []; state.dirty = false;
      setStatus(`已保存 · 修订 ${payload.revision}${recovered ? '（已回读核实）' : ''}`); renderEditor(); renderBoxes(); updateProgress();
      // A failed queue refresh cannot undo an accepted save or turn it into a
      // failed confirmation. The next refresh can recover that derived view.
      try { await refreshSamples(); }
      catch (error) { setStatus(`已保存 · 修订 ${payload.revision}；进度刷新失败：${error.message}`, 'error'); }
      return true;
    } catch (error) {
      setStatus(`保存失败：${error.message}`, 'error'); return false;
    } finally { state.busy = false; renderEditor(); renderBboxChecklist(); }
  }

  function editText() {
    const region = selectedRegion(); if (locked() || !region || region.status === 'ignored') return;
    const before = region.human_text;
    if (before === $('humanText').value) return;
    region.human_text = $('humanText').value;
    region.text_origin = 'manual';
    if (region.status === 'confirmed') region.status = 'unreviewed';
    // Do not replace or disable the active textarea during Chinese composition.
    $('regionStatus').textContent = statusLabel(region.status);
    $('regionStatus').className = `status-chip ${region.status}`;
    updateProgress();
    if (before !== region.human_text) flush('text_edited', region.id);
  }

  function applySuggestion(text, origin) {
    const region = selectedRegion(); if (locked() || !region || region.status === 'ignored') return;
    region.human_text = text; region.text_origin = origin;
    if (region.status === 'confirmed') region.status = 'unreviewed';
    $('humanText').value = text; renderEditor(); updateProgress();
    flush('suggestion_applied', region.id);
  }

  async function reviewRegion(kind) {
    const selected = selectedRegion();
    if (locked() || state.composing || !selected) return;
    if (kind !== 'restore' && selected.status === 'ignored') return;
    if (kind === 'bbox' && selected.bbox_review_status === 'confirmed') return;
    const sampleId = state.page.sample_id, regionId = selected.id;
    state.actionBusy = true; renderEditor(); renderBboxChecklist();
    try {
      // Commit drafts/geometry as pending before reviewing that exact saved
      // revision. Navigation and all mutations stay locked across both writes.
      if (!await savePending('先保存当前草稿与框位置')) return;
      if (state.page.sample_id !== sampleId) return;
      const proposed = structuredClone(state.page);
      const region = proposed.regions.find((item) => item.id === regionId);
      if (!region) return;
      const actions = [];
      const record = (name) => actions.push(action(name, regionId));
      if (kind === 'text') {
        region.human_text = region.human_text == null ? '' : region.human_text;
        region.text_origin = region.text_origin || 'manual';
        region.status = 'confirmed'; record('confirmed');
      } else if (kind === 'ignore' || kind === 'restore') {
        if (region.human_text !== null) record('text_edited');
        region.human_text = null; region.text_origin = null;
        region.status = kind === 'ignore' ? 'ignored' : 'unreviewed';
        record(kind === 'ignore' ? 'ignored' : 'restored');
      }
      if (kind === 'restore') region.bbox_review_status = 'pending';
      else if (region.bbox_review_status === 'pending') {
        region.bbox_review_status = 'confirmed'; record('bbox_reviewed');
      }
      const labels = { text: '保存人工确认', bbox: '保存文本框核查', ignore: '保存非文字标记', restore: '恢复文本区域' };
      // The confirmation is a proposed transaction, never optimistic UI state.
      // A rejected/network-failed save leaves the draft and review state intact.
      if (await savePending(labels[kind], { page: proposed, actions })) {
        state.bboxFilter = kind === 'restore' ? 'pending' : 'reviewed';
      }
    } finally {
      state.actionBusy = false; renderEditor(); renderBoxes(); updateProgress();
    }
  }
  function confirmText() { return reviewRegion('text'); }
  function confirmBbox() { return reviewRegion('bbox'); }
  function setIgnored(ignored) { return reviewRegion(ignored ? 'ignore' : 'restore'); }

  function svgPoint(event) {
    const svg = $('boxes'); const point = new DOMPoint(event.clientX, event.clientY);
    const transformed = point.matrixTransform(svg.getScreenCTM().inverse());
    return { x: transformed.x, y: transformed.y };
  }
  function clampBox(box) {
    const width = state.page.width, height = state.page.height;
    const x1 = Math.max(0, Math.min(width, box.x1)), y1 = Math.max(0, Math.min(height, box.y1));
    const x2 = Math.max(0, Math.min(width, box.x2)), y2 = Math.max(0, Math.min(height, box.y2));
    return { x1: Math.min(x1, x2), y1: Math.min(y1, y2), x2: Math.max(x1, x2), y2: Math.max(y1, y2) };
  }
  $('boxes').addEventListener('pointerdown', (event) => {
    if (!state.page || locked() || state.composing || event.button !== 0) return;
    const target = event.target; const regionId = target.dataset?.region;
    if (regionId) {
      state.selected = regionId; renderEditor(); renderBoxes(); renderBboxChecklist();
      const region = selectedRegion(); if (!region || region.status === 'ignored') return;
      const p = svgPoint(event); const bbox = structuredClone(region.bbox);
      state.drag = { id: region.id, type: target.dataset.resize ? 'resize' : 'move', start: p, box: bbox };
      clearTimeout(state.timer); renderEditor(); renderBboxChecklist();
      $('boxes').setPointerCapture(event.pointerId); event.preventDefault(); return;
    }
    if (!state.drawing) return;
    const p = svgPoint(event); state.drag = { type: 'draw', start: p, box: { x1: p.x, y1: p.y, x2: p.x, y2: p.y } };
    clearTimeout(state.timer); renderEditor(); renderBboxChecklist();
    $('boxes').setPointerCapture(event.pointerId); event.preventDefault();
  });
  $('boxes').addEventListener('pointermove', (event) => {
    if (!state.drag || !state.page) return;
    const drag = state.drag, p = svgPoint(event); let box;
    if (drag.type === 'draw') box = clampBox({ x1: drag.start.x, y1: drag.start.y, x2: p.x, y2: p.y });
    else if (drag.type === 'resize') box = clampBox({ ...drag.box, x2: p.x, y2: p.y });
    else {
      const dx = p.x - drag.start.x, dy = p.y - drag.start.y, w = drag.box.x2 - drag.box.x1, h = drag.box.y2 - drag.box.y1;
      const x = Math.max(0, Math.min(state.page.width - w, drag.box.x1 + dx));
      const y = Math.max(0, Math.min(state.page.height - h, drag.box.y1 + dy));
      box = { x1: x, y1: y, x2: x + w, y2: y + h };
    }
    drag.current = box; renderBoxes();
    if (drag.type === 'draw') {
      const preview = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      preview.setAttribute('x', box.x1); preview.setAttribute('y', box.y1); preview.setAttribute('width', box.x2 - box.x1); preview.setAttribute('height', box.y2 - box.y1);
      preview.setAttribute('fill', '#617b5230'); preview.setAttribute('stroke', '#617b52'); preview.setAttribute('stroke-dasharray', '5 3'); preview.setAttribute('vector-effect', 'non-scaling-stroke'); $('boxes').append(preview);
    }
  });
  $('boxes').addEventListener('pointerup', async (event) => {
    if (!state.drag) return;
    const drag = state.drag; state.drag = null;
    renderEditor(); renderBboxChecklist(); scheduleSave();
    if (drag.type === 'draw') {
      const box = drag.current;
      if (!box || box.x2 - box.x1 < 3 || box.y2 - box.y1 < 3) { renderBoxes(); return; }
      let index = 1; while (state.page.regions.some((r) => r.id === `manual-${String(index).padStart(4, '0')}`)) index++;
      const id = `manual-${String(index).padStart(4, '0')}`;
      state.page.regions.push({ id, source_span_id: null, source_bbox: null, bbox: box, suggestion_text: null,
        suggestion_confidence: null, suggestion_score_type: null, alternatives: [], human_text: null, text_origin: null,
        status: 'unreviewed', bbox_review_status: 'pending' });
      state.selected = id; state.bboxFilter = 'pending'; renderBoxes(); renderEditor(); updateProgress(); flush('region_added', id); await savePending('保存新增区域'); return;
    }
    const region = state.page.regions.find((r) => r.id === drag.id);
    if (!region) return;
    const box = drag.current;
    if (box && box.x2 > box.x1 && box.y2 > box.y1 &&
        ['x1', 'y1', 'x2', 'y2'].some((key) => Math.abs(box[key] - drag.box[key]) > 0.001)) {
      region.bbox = box;
      region.bbox_review_status = 'pending'; state.bboxFilter = 'pending';
      renderEditor(); updateProgress(); flush('bbox_changed', region.id);
    }
    renderBoxes();
  });
  function cancelDrag() {
    if (!state.drag) return;
    state.drag = null; renderEditor(); renderBoxes(); renderBboxChecklist(); scheduleSave();
  }
  $('boxes').addEventListener('pointercancel', cancelDrag);
  $('boxes').addEventListener('lostpointercapture', cancelDrag);

  for (const key of ['x1', 'y1', 'x2', 'y2']) {
    $(key).addEventListener('change', async () => {
      const region = selectedRegion(); if (!region || locked() || region.status === 'ignored') return;
      const before = structuredClone(region.bbox); const next = { ...before, [key]: Number($(key).value) };
      if ($(key).value.trim() === '' || !Object.values(next).every(Number.isFinite) || next.x1 < 0 || next.y1 < 0 || next.x2 <= next.x1 || next.y2 <= next.y1 || next.x2 > state.page.width || next.y2 > state.page.height) {
        setStatus('坐标无效：需要页内且有正面积的矩形框', 'error'); renderEditor(); return;
      }
      if (before[key] === next[key]) return;
      region.bbox = next; region.bbox_review_status = 'pending'; state.bboxFilter = 'pending';
      renderEditor(); renderBoxes(); updateProgress(); flush('bbox_changed', region.id);
    });
  }

  $('humanText').addEventListener('input', editText);
  $('humanText').addEventListener('compositionstart', () => { state.composing = true; clearTimeout(state.timer); });
  $('humanText').addEventListener('compositionend', () => { state.composing = false; editText(); scheduleSave(); });
  $('saveDraft').addEventListener('click', async () => { if (locked()) return; editText(); await savePending('保存草稿'); });
  $('confirmText').addEventListener('click', confirmText);
  $('confirmBbox').addEventListener('click', confirmBbox);
  $('bboxPendingTab').addEventListener('click', () => { if (locked()) return; state.bboxFilter = 'pending'; renderBboxChecklist(); });
  $('bboxReviewedTab').addEventListener('click', () => { if (locked()) return; state.bboxFilter = 'reviewed'; renderBboxChecklist(); });
  $('ignoreRegion').addEventListener('click', () => setIgnored(true));
  $('restoreRegion').addEventListener('click', () => setIgnored(false));
  $('drawToggle').addEventListener('click', () => {
    if (locked()) return;
    state.drawing = !state.drawing; $('drawToggle').setAttribute('aria-pressed', String(state.drawing));
    $('drawToggle').textContent = state.drawing ? '取消绘制' : '＋ 添加文本框'; $('drawHint').hidden = !state.drawing;
  });
  $('prevSample').addEventListener('click', async () => {
    const at = state.samples.findIndex((s) => s.sample_id === state.page?.sample_id); if (at > 0) await openSample(state.samples[at - 1].sample_id);
  });
  $('nextSample').addEventListener('click', async () => {
    const at = state.samples.findIndex((s) => s.sample_id === state.page?.sample_id); if (at >= 0 && at + 1 < state.samples.length) await openSample(state.samples[at + 1].sample_id);
  });

  function fileBase64(bytes) { let binary = ''; const chunk = 0x8000; for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode(...bytes.subarray(i, i + chunk)); return btoa(binary); }
  function updateImportButton() { $('importButton').disabled = !($('imageFile').files.length && $('ocrFile').files.length) || locked(); }
  $('imageFile').addEventListener('change', updateImportButton); $('ocrFile').addEventListener('change', updateImportButton);
  for (const id of ['exportZip', 'exportJson']) {
    $(id).addEventListener('click', (event) => {
      if (locked() || state.dirty || state.composing) {
        event.preventDefault(); setStatus('请等待当前修改保存成功后再下载，避免导出旧版本。');
      }
    });
  }
  $('importButton').addEventListener('click', async () => {
    const image = $('imageFile').files[0], ocr = $('ocrFile').files[0]; if (locked() || !image || !ocr) return;
    state.loading = true; renderEditor(); renderBboxChecklist(); setStatus('校验并载入来源…');
    let importedId = null;
    try {
      if (state.dirty && !await savePending('导入前保存当前标注')) return;
      const imageBytes = new Uint8Array(await image.arrayBuffer());
      const ocrBytes = new Uint8Array(await ocr.arrayBuffer());
      const ocrText = new TextDecoder('utf-8', { fatal: true }).decode(ocrBytes); JSON.parse(ocrText);
      const response = await fetch('/api/samples/import', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ image_name: image.name, image_base64: fileBase64(imageBytes), ocr_name: ocr.name, ocr_base64: fileBase64(ocrBytes),
          dataset_id: $('datasetId').value === '' ? null : $('datasetId').value,
          dataset_version: $('datasetVersion').value === '' ? null : $('datasetVersion').value,
          split: $('datasetSplit').value,
          membership_sha256: $('membershipSha').value === '' ? null : $('membershipSha').value }) });
      const payload = await response.json(); if (!response.ok) throw apiError(payload, response);
      $('imageFile').value = ''; $('ocrFile').value = ''; await refreshSamples(); importedId = payload.sample_id;
    } catch (error) { setStatus(`导入失败：${error.message}`, 'error'); }
    finally { state.loading = false; renderEditor(); renderBboxChecklist(); }
    if (importedId) await openSample(importedId);
  });

  window.addEventListener('keydown', async (event) => {
    if (event.key === 'Escape' && state.drag) { cancelDrag(); return; }
    if (locked() || state.composing) return;
    if (event.key === 'Escape' && state.drawing) { state.drawing = false; $('drawToggle').setAttribute('aria-pressed', 'false'); $('drawToggle').textContent = '＋ 添加文本框'; $('drawHint').hidden = true; return; }
    if (event.target.matches('textarea,input,button')) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const at = state.page?.regions.findIndex((r) => r.id === state.selected) ?? -1;
      const next = Math.max(0, Math.min((state.page?.regions.length || 1) - 1, at + (event.key === 'ArrowDown' ? 1 : -1)));
      if (state.page?.regions[next]) { state.selected = state.page.regions[next].id; renderEditor(); renderBoxes(); renderBboxChecklist(); event.preventDefault(); }
    }
  });
  window.addEventListener('beforeunload', (event) => { if (state.dirty || state.busy || state.actionBusy) { event.preventDefault(); event.returnValue = ''; } });

  fetch('/api/samples').then((response) => { if (!response.ok) throw new Error(); $('saveStatus').textContent = '本地服务已连接'; return response.json(); })
    .then(async ({ samples }) => { state.samples = samples; await refreshSamples(); if (samples.length) await openSample(samples[0].sample_id); })
    .catch(() => setStatus('无法连接本地服务', 'error'));
})();
