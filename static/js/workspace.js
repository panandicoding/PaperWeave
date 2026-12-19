// The bilingual workspace: paired editors, live sync, polish / check / terms / history panels.
import { openSnapshots } from './snapshots.js';
import { reviewRewrite, editNote } from './review.js';
import { api } from './api.js';
import {
  icon, brandMark, esc, toast, confirmDialog, formatNumber, formatClock, formatDateTime,
  countEnWords, countZhChars, diffHtml, highlightMarkers, setButtonLoading, openModal, closeModal, prettyTitle,
  STATUS_META, FORMAT_META, ACTION_LABEL, readPref, writePref, modalIsOpen,
} from './ui.js';

let W = null;

const TARGET_NAME = { en: '英文', zh: '中文' };
const INTENSITY_NOTE = {
  light: '保留原句结构，精简重复和套话。',
  standard: '调整句式和用词，保留论证顺序与信息。',
  deep: '重组句式和语序，请仔细核对论证与限定条件。',
};
const INTENSITY_LABEL = { light: '轻度', standard: '标准', deep: '深度' };

// ---------------------------------------------------------------------------
// Tiny utilities
// ---------------------------------------------------------------------------

const sleep = (ms) => new Promise((res) => setTimeout(res, ms));
const pad2 = (n) => String(n ?? 0).padStart(2, '0');
const isConfigured = () => !!(W && W.settings && W.settings.configured);

function setSqlTarget(side) { return side === 'zh' ? 'en' : 'zh'; }

// ---------------------------------------------------------------------------
// Rich table blocks (Markdown pipe tables rendered as editable HTML grids)
// ---------------------------------------------------------------------------

function parseMarkdownTable(md) {
  const lines = String(md || '').split(/\r?\n/).map((s) => s.trim()).filter((s) => s && !s.startsWith('```'));
  const rows = [];
  let hasSep = false;
  for (const ln of lines) {
    if (!ln.includes('|')) continue;
    let s = ln;
    if (s.startsWith('|')) s = s.slice(1);
    if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);
    const cells = [];
    let buf = '';
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (ch === '\\' && s[i + 1] === '|') { buf += '|'; i += 1; continue; }
      if (ch === '|') { cells.push(buf.trim()); buf = ''; continue; }
      buf += ch;
    }
    cells.push(buf.trim());
    const isSep = cells.length > 0 && cells.every((c) => /^:?-+:?$/.test(c.replace(/\s+/g, ''))) && cells.some((c) => c);
    if (isSep) { hasSep = true; continue; }
    rows.push(cells);
  }
  if (!rows.length) return null;
  const width = Math.max(...rows.map((r) => r.length));
  return { rows: rows.map((r) => [...r, ...Array(width - r.length).fill('')]), width, hasSep };
}

function rowsToMarkdownTable(rows) {
  if (!rows || !rows.length) return '';
  const width = Math.max(...rows.map((r) => r.length));
  const clean = rows.map((r) => {
    const full = [...r, ...Array(width - r.length).fill('')];
    return full.map((v) => String(v ?? '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim().replace(/\|/g, '\\|'));
  });
  const out = [
    '| ' + clean[0].join(' | ') + ' |',
    '| ' + Array(width).fill('---').join(' | ') + ' |',
  ];
  for (let i = 1; i < clean.length; i += 1) out.push('| ' + clean[i].join(' | ') + ' |');
  return out.join('\n');
}

function tableSideHtml(md, side) {
  const parsed = parseMarkdownTable(md || '');
  if (!parsed) {
    return `<div class="rich-table-empty">${side === 'zh' ? '等待表格译文，或等待翻译…' : '表格内容为空'}</div>`;
  }
  const { rows, width } = parsed;
  const head = rows[0] || [];
  const body = rows.slice(1);
  const ths = Array.from({ length: width }, (_, j) =>
    `<th contenteditable="true" spellcheck="false" data-table-cell data-side="${side}" data-row="0" data-col="${j}">${esc(head[j] || '')}</th>`).join('');
  const trs = body.map((r, ri) => `<tr>${Array.from({ length: width }, (_, j) =>
    `<td contenteditable="true" spellcheck="false" data-table-cell data-side="${side}" data-row="${ri + 1}" data-col="${j}">${esc(r[j] || '')}</td>`).join('')}</tr>`).join('');
  return `<table class="rich-table" data-side="${side}"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
}

function renderTableSide(row, side, md) {
  const wrap = row && row.querySelector(`.rich-table-wrap[data-table-side="${side}"]`);
  if (!wrap) return;
  wrap.innerHTML = tableSideHtml(md, side);
}

function serializeTableDom(table) {
  const rows = Array.from(table.querySelectorAll('tr')).map((tr) =>
    Array.from(tr.querySelectorAll('th,td')).map((cell) => String(cell.innerText || '').replace(/\u00a0/g, ' ')));
  return rowsToMarkdownTable(rows);
}

function handleTableCellInput(cell) {
  if (!cell || !W) return;
  const row = cell.closest('.seg-row');
  const table = cell.closest('table.rich-table');
  if (!row || !table) return;
  const side = cell.dataset.side === 'zh' ? 'zh' : 'en';
  const raw = row.querySelector(`textarea.seg-input[data-side="${side}"]`);
  if (!raw) return;
  raw.value = serializeTableDom(table);
  handleTextareaInput(raw);
}

function syncTableSide(row, seg, side) {
  if (!row || !seg || seg.kind !== 'table') return;
  const wrap = row.querySelector(`.rich-table-wrap[data-table-side="${side}"]`);
  if (!wrap) return;
  if (wrap.contains(document.activeElement)) return;
  renderTableSide(row, side, seg[side] || '');
}

// ---------------------------------------------------------------------------
// Local edit / save state
// ---------------------------------------------------------------------------

function localOf(segId) {
  if (!W.local.has(segId)) {
    W.local.set(segId, {
      dirty: { en: false, zh: false },
      saving: { en: false, zh: false },
      sent: { en: null, zh: null },
      serverValue: { en: '', zh: '' },
      saveTimer: { en: null, zh: null },
      error: null,
      composing: false,
      rewriting: false,
    });
  }
  return W.local.get(segId);
}

function rowEl(id) { return W.dom.segmentsEl.querySelector(`.seg-row[data-id="${id}"]`); }
function sideInput(id, side) {
  const row = rowEl(id);
  return row ? row.querySelector(`textarea.seg-input[data-side="${side}"]`) : null;
}

function computeLocalStats() {
  const segs = W.segments.filter((s) => s.kind !== 'locked' && !(s.meta || {}).hidden);
  const content = segs.filter((s) => (s.en || '').trim() || (s.zh || '').trim());
  let synced = 0, translating = 0, actionable = 0, errors = 0;
  for (const s of content) {
    const l = localOf(s.id);
    const localPending = l.dirty.en || l.dirty.zh || l.saving.en || l.saving.zh;
    if (s.sync_state === 'error' || l.error) errors += 1;
    if (localPending || ['untranslated', 'zh_to_en', 'en_to_zh', 'error'].includes(s.sync_state)) actionable += 1;
    if (s.sync_state === 'translating') translating += 1;
    if (s.sync_state === 'synced' && !localPending) synced += 1;
  }
  const total = content.length;
  let wordsEn = 0, charsZh = 0;
  for (const s of segs) {
    wordsEn += countEnWords(s.en || '');
    charsZh += countZhChars(s.zh || '');
  }
  return {
    total, synced, pending: Math.max(0, total - synced), actionable, translating: Math.max(translating, 0),
    errors, wordsEn, charsZh,
  };
}

// ---------------------------------------------------------------------------
// Textarea helpers
// ---------------------------------------------------------------------------

function autoGrow(el) {
  if (!el || el.offsetParent === null) return;
  el.style.height = 'auto';
  const cs = getComputedStyle(el);
  const line = parseFloat(cs.lineHeight) || 24;
  const h = Math.max(el.scrollHeight, line);
  el.style.height = `${Math.ceil(h + 2)}px`;
}

function autoGrowAll() {
  if (!W || W.destroyed) return;
  // Batch layout reads so a font or pane change does not reflow once per field.
  const fields = [...W.dom.segmentsEl.querySelectorAll('textarea.seg-input')].filter((el) => el.offsetParent !== null);
  fields.forEach((el) => { el.style.height = 'auto'; });
  const sizes = fields.map((el) => el.scrollHeight + 2);
  fields.forEach((el, i) => { el.style.height = sizes[i] + 'px'; });
}

function placeholderFor(seg, side) {
  const hasEn = !!(seg.en || '').trim();
  const hasZh = !!(seg.zh || '').trim();
  if (seg.kind === 'title') return side === 'en' ? '输入英文标题…' : '输入中文标题，或等待翻译…';
  if (seg.kind === 'heading') return side === 'en' ? '输入英文标题…' : '输入中文标题，或等待翻译…';
  if (seg.kind === 'figure') return side === 'en' ? '在这里输入图注英文…' : '等待图注译文，或直接在这里写下中文…';
  if (side === 'en') {
    if (!hasEn && hasZh) return '等待英文译文，或直接在这里写下英文…';
    return '在这里输入英文段落…';
  }
  if (!hasZh && hasEn) {
    return isConfigured() ? '等待中文译文，或直接在这里写下中文…' : '待翻译 · 配置模型 API 后点击「翻译待同步」';
  }
  return '在这里输入中文段落…';
}

// ---------------------------------------------------------------------------
// Sync status
// ---------------------------------------------------------------------------

function getSyncInfo(seg) {
  const local = localOf(seg.id);
  const prog = W.progress.get(seg.id);
  if (local.rewriting) {
    return { state: 'busy', ico: 'sparkles', spin: true, short: 'AI 正在精修所选一侧…', title: 'AI 正在重写当前所选一侧，请稍候…', target: null };
  }
  if (local.error) {
    return { state: 'error', ico: 'alertCircle', spin: false, short: '保存失败，正在重试…', title: `保存失败：${local.error}（将自动重试）`, target: null };
  }
  const dirtySides = ['zh', 'en'].filter((s) => local.dirty[s] || local.saving[s]);
  if (dirtySides.length) {
    const side = dirtySides[0];
    const target = setSqlTarget(side);
    const auto = isConfigured() && W.settings.auto_sync !== false;
    const short = side === 'zh' ? '中文已修改，等待同步为英文' : '英文已修改，等待同步为中文';
    return {
      state: 'pending', ico: 'pen', spin: false, short,
      title: `正在保存${TARGET_NAME[side]}修改，随后${auto ? '自动' : '等待手动'}同步${TARGET_NAME[target]} · 点击立即同步`,
      target,
    };
  }
  const st = seg.sync_state;
  if (st === 'translating') {
    const t = seg.sync_target || null;
    const chars = prog && (!t || prog.target === t) ? prog.chars : 0;
    const short = `正在生成${TARGET_NAME[t] || ''}译文${chars ? ` · ${chars} 字` : ''}…`;
    return { state: 'translating', ico: 'loader', spin: true, short, title: short, target: t };
  }
  if (st === 'error') {
    return { state: 'error', ico: 'alertCircle', spin: false, short: '同步失败，点击徽标重试', title: `同步失败：${seg.error || '请稍后重试'}（点击重试）`, target: seg.sync_target || null };
  }
  if (st === 'untranslated') {
    return { state: 'pending', ico: 'arrowRight', spin: false, short: '等待翻译为中文', title: '等待翻译为中文 · 点击立即同步', target: 'zh' };
  }
  if (st === 'zh_to_en') {
    return { state: 'pending', ico: 'arrowRight', spin: false, short: '中文已改，等待同步为英文', title: '中文已修改，等待同步为英文 · 点击立即同步', target: 'en' };
  }
  if (st === 'en_to_zh') {
    return { state: 'pending', ico: 'arrowLeft', spin: false, short: '英文已改，等待同步为中文', title: '英文已修改，等待同步为中文 · 点击立即同步', target: 'zh' };
  }
  const empty = !(seg.en || '').trim() && !(seg.zh || '').trim();
  return { state: empty ? 'idle' : 'synced', ico: empty ? 'dot' : 'check', spin: false, short: empty ? '空白段落' : '中英文已同步', title: empty ? '空白段落 · 输入任一侧后自动同步' : '中英文已同步', target: null };
}

// ---------------------------------------------------------------------------
// Rows
// ---------------------------------------------------------------------------

function rowHtml(seg) {
  const id = esc(seg.id);
  const meta = seg.meta || {};
  if (seg.kind === 'locked') {
    const label = meta.label || (meta.env ? `LaTeX 环境 · ${meta.env}` : '锁定内容');
    return `<section class="seg-row kind-locked locked-${esc(meta.locked_type || 'env')} ${W.activeId === seg.id ? 'is-active' : ''}" data-id="${id}" data-seq="${seg.seq}" tabindex="0" aria-label="锁定内容：${esc(label)}">
      <div class="locked-card">
        <div class="locked-head"><span class="locked-tag">${icon('lock', 13)} ${esc(label)}</span><span class="locked-note">原样保留 · 不参与翻译与改写</span></div>
        <pre class="locked-text"></pre>
      </div>
      <div class="seg-extra" hidden></div>
    </section>`;
  }
  if (seg.kind === 'table') {
    const label = meta.label || '表格';
    const group = meta.group_header ? `<div class="rich-table-group">${esc(meta.group_header)}</div>` : '';
    return `<section class="seg-row kind-table ${W.activeId === seg.id ? 'is-active' : ''}" data-id="${id}" data-seq="${seg.seq}">
      <div class="rt-shell">
        <div class="rt-headline">
          <span class="seg-no" aria-hidden="true">表 ${pad2(seg.seq)}</span>
          <span class="rt-badge">表格</span>
          <span class="rt-label">${esc(label)}</span>
          <span class="rt-hint">点击单元格直接编辑，中英文实时同步</span>
          <button type="button" class="sync-badge" data-sync-btn="${id}" aria-label="同步状态"></button>
        </div>
        ${group}
        <div class="rt-pair">
          <div class="rt-pane rt-en">
            <div class="rt-pane-label"><span class="rt-lang-tag">EN</span><span>English 原表</span></div>
            <div class="rich-table-wrap" data-table-side="en"></div>
          </div>
          <div class="rt-pane rt-zh">
            <div class="rt-pane-label"><span class="rt-lang-tag zh">中</span><span>中文译表</span></div>
            <div class="rich-table-wrap" data-table-side="zh"></div>
          </div>
        </div>
        <textarea class="seg-input table-raw" data-side="en" hidden aria-hidden="true" tabindex="-1"></textarea>
        <textarea class="seg-input table-raw" data-side="zh" hidden aria-hidden="true" tabindex="-1"></textarea>
      </div>
      <div class="seg-extra" hidden></div>
    </section>`;
  }
  if (seg.kind === 'figure') {
    const label = meta.label || 'Figure';
    const safePath = String(meta.image || '').split('/').filter(Boolean).map((p) => encodeURIComponent(p)).join('/');
    const src = safePath ? `/api/papers/${encodeURIComponent(W.paperId)}/assets/${safePath}` : '';
    const media = `<div class="fig-media">
        <span class="seg-no fig-no" aria-hidden="true">图 ${pad2(seg.seq)}</span>
        ${src
          ? `<figure class="fig-frame"><img src="${esc(src)}" alt="${esc(label)}" loading="lazy"><figcaption class="fig-badge">${esc(label)}</figcaption></figure>`
          : '<div class="fig-missing">图片资源缺失，请重新导入原稿</div>'}
      </div>`;
    return `<section class="seg-row kind-figure ${W.activeId === seg.id ? 'is-active' : ''}" data-id="${id}" data-seq="${seg.seq}">
      ${media}
      <div class="seg-cell cell-en">
        <span class="seg-no" aria-hidden="true">题注</span>
        <textarea class="seg-input" data-side="en" rows="1" spellcheck="false" autocomplete="off" autocapitalize="off" autocorrect="off" aria-label="第 ${seg.seq} 段图注英文"></textarea>
      </div>
      <div class="seg-rail">
        <button type="button" class="sync-badge" data-sync-btn="${id}" aria-label="同步状态"></button>
        <span class="rail-line" aria-hidden="true"></span>
      </div>
      <div class="seg-cell cell-zh">
        <span class="seg-no zh-no" aria-hidden="true">题注</span>
        <textarea class="seg-input" data-side="zh" rows="1" spellcheck="false" autocomplete="off" autocapitalize="off" autocorrect="off" aria-label="第 ${seg.seq} 段图注中文"></textarea>
      </div>
      <div class="seg-extra" hidden></div>
    </section>`;
  }
  const levelCls = seg.kind === 'heading' ? ` level-${Math.max(1, Math.min(4, seg.level || 1))}` : '';
  const capCls = (seg.kind === 'paragraph' && meta.caption) ? ' is-caption' : '';
  let no = '标题';
  if (seg.kind === 'heading') no = `§ ${pad2(seg.seq)}`;
  else if (seg.kind === 'paragraph') no = meta.caption ? '题注' : `¶ ${pad2(seg.seq)}`;
  return `<section class="seg-row kind-${esc(seg.kind)}${levelCls}${capCls} ${W.activeId === seg.id ? 'is-active' : ''}" data-id="${id}" data-seq="${seg.seq}">
    <div class="seg-cell cell-en">
      <span class="seg-no" aria-hidden="true">${no}</span>
      <textarea class="seg-input" data-side="en" rows="1" spellcheck="false" autocomplete="off" autocapitalize="off" autocorrect="off" aria-label="第 ${seg.seq} 段英文"></textarea>
    </div>
    <div class="seg-rail">
      <button type="button" class="sync-badge" data-sync-btn="${id}" aria-label="同步状态"></button>
      <span class="rail-line" aria-hidden="true"></span>
    </div>
    <div class="seg-cell cell-zh">
      <span class="seg-no zh-no" aria-hidden="true">${no}</span>
      <textarea class="seg-input" data-side="zh" rows="1" spellcheck="false" autocomplete="off" autocapitalize="off" autocorrect="off" aria-label="第 ${seg.seq} 段中文"></textarea>
    </div>
    <div class="seg-extra" hidden></div>
  </section>`;
}

function createRow(seg) {
  const tpl = document.createElement('template');
  tpl.innerHTML = rowHtml(seg).trim();
  const row = tpl.content.firstElementChild;
  if (seg.kind === 'locked') {
    const pre = row.querySelector('.locked-text');
    if (pre) pre.textContent = seg.en || '';
  } else {
    const en = row.querySelector('textarea[data-side="en"]');
    const zh = row.querySelector('textarea[data-side="zh"]');
    if (en) en.value = seg.en || '';
    if (zh) zh.value = seg.zh || '';
    if (seg.kind === 'table') {
      renderTableSide(row, 'en', seg.en || '');
      renderTableSide(row, 'zh', seg.zh || '');
    }
  }
  return row;
}

function appendRow(seg) {
  const row = createRow(seg);
  W.dom.segmentsEl.appendChild(row);
  refreshRow(seg);
  autoGrowAll();
}

function insertRowSorted(seg) {
  const row = createRow(seg);
  const next = W.segments.find((x) => x.id !== seg.id && x.seq > seg.seq);
  const nextRow = next ? rowEl(next.id) : null;
  if (nextRow && nextRow.parentNode === W.dom.segmentsEl) W.dom.segmentsEl.insertBefore(row, nextRow);
  else W.dom.segmentsEl.appendChild(row);
  refreshRow(seg);
  autoGrowAll();
}

function applySeqUpdates(updates, { rerender = true } = {}) {
  if (!W || !Array.isArray(updates) || !updates.length) return false;
  let changed = false;
  for (const u of updates) {
    const seg = W.byId.get(u.id);
    if (seg && Number(seg.seq) !== Number(u.seq)) {
      seg.seq = Number(u.seq);
      changed = true;
    }
  }
  if (!changed) return false;
  W.segments.sort((a, b) => a.seq - b.seq);
  if (rerender) {
    renderRows();
    autoGrowAll();
    refreshOutline();
    refreshTopbar();
    const seg = activeSeg();
    if (seg && W.assistTab === 'polish') {
      const ae = document.activeElement;
      if (!W.dom.assistPane.contains(ae)) renderAssist({ keepScroll: true });
      else updatePolishLive(seg);
    }
    if (W.assistTab === 'check') markAnalysisDirty();
  }
  return true;
}

function renderRows() {
  W.dom.segmentsEl.innerHTML = '';
  const frag = document.createDocumentFragment();
  for (const seg of W.segments) frag.appendChild(createRow(seg));
  W.dom.segmentsEl.appendChild(frag);
  for (const seg of W.segments) refreshRow(seg);
}

function updateRowBadge(seg) {
  const row = rowEl(seg.id);
  if (!row) return;
  if (seg.kind === 'locked') return;
  const btn = row.querySelector('[data-sync-btn]');
  if (!btn) return;
  const info = getSyncInfo(seg);
  btn.className = `sync-badge state-${info.state}`;
  btn.innerHTML = icon(info.ico, 13, info.spin ? 'spin' : '');
  btn.title = info.title;
  btn.setAttribute('aria-label', info.title);
}

function updateRowExtra(seg) {
  const row = rowEl(seg.id);
  if (!row) return;
  const extra = row.querySelector('.seg-extra');
  if (!extra) return;
  const parts = [];
  const note = seg.meta?.review_note;
  if (note) {
    parts.push(`<button class="row-note ${note.resolved ? 'resolved' : ''}" data-edit-note="${seg.id}">
      ${icon(note.resolved ? 'checkCircle' : 'message', 15)}
      <strong>${note.resolved ? '已解决' : '批注'}</strong><span>${esc(note.text)}</span>${icon('edit',14)}</button>`);
  }
  if (seg.warn) {
    parts.push(`<div class="row-notice warn">${icon('alertTriangle', 14)}<span>${esc(seg.warn)}</span></div>`);
  }
  const differs = seg.kind !== 'locked' && (seg.en || '').trim() && (seg.en_source || '').trim() && (seg.en || '').trim() !== (seg.en_source || '').trim();
  if (W.diffOpen && W.activeId === seg.id && differs) {
    parts.push(`<div class="diff-panel">
      <div class="diff-head">
        <span class="diff-title">${icon('quote', 14)} 与导入原稿对比</span>
        <span class="diff-legend"><del>原稿</del><ins>当前稿</ins></span>
        <button type="button" class="diff-close" data-action="toggle-diff" aria-label="收起对比">${icon('x', 14)} 收起</button>
      </div>
      <div class="diff-body">${diffHtml(seg.en_source || '', seg.en || '')}</div>
    </div>`);
  }
  if (parts.length) {
    extra.innerHTML = parts.join('');
    extra.hidden = false;
  } else {
    extra.innerHTML = '';
    extra.hidden = true;
  }
}

function refreshRow(seg) {
  const row = rowEl(seg.id);
  if (!row) return;
  const local = localOf(seg.id);
  row.classList.toggle('is-active', W.activeId === seg.id);
  row.classList.toggle('is-busy', !!local.rewriting);
  row.classList.toggle('is-selected-side', W.activeId === seg.id && W.activeSide && (seg.kind !== 'locked'));
  if (seg.kind !== 'locked') {
    for (const side of ['en', 'zh']) {
      const ta = row.querySelector(`textarea[data-side="${side}"]`);
      if (ta) ta.placeholder = placeholderFor(seg, side);
    }
  }
  updateRowBadge(seg);
  updateRowExtra(seg);
}

function updateActiveRowClasses() {
  W.dom.segmentsEl.querySelectorAll('.seg-row').forEach((row) => {
    row.classList.toggle('is-active', row.dataset.id === W.activeId);
  });
}

// ---------------------------------------------------------------------------
// Server -> client merge
// ---------------------------------------------------------------------------

function applyServerSegment(s, opts = {}) {
  if (!W || W.destroyed) return;
  if (s.paper_id && s.paper_id !== W.paperId) return;
  if ((s.meta || {}).hidden) return;
  const cur = W.byId.get(s.id);
  if (!cur) {
    W.segments.push(s);
    W.segments.sort((a, b) => a.seq - b.seq);
    W.byId.set(s.id, s);
    const local = localOf(s.id);
    local.serverValue.en = s.en || '';
    local.serverValue.zh = s.zh || '';
    insertRowSorted(s);
    if (!opts.bulk) { refreshTopbar(); refreshOutline(); }
    return;
  }
  const local = localOf(s.id);
  if (opts.fromPatch && opts.patchSide) {
    const side = opts.patchSide;
    const el = sideInput(s.id, side);
    if (local.dirty[side] && el && el.value === opts.sentValue) {
      local.dirty[side] = false;
      if (local.saveTimer[side]) { clearTimeout(local.saveTimer[side]); local.saveTimer[side] = null; }
    }
  }
  if (!opts.fromPatch && s.rev < cur.rev) return; // stale event
  // Text fields
  for (const side of ['en', 'zh']) {
    const el = sideInput(s.id, side);
    const domVal = el ? el.value : (cur[side] || '');
    const serverVal = s[side] ?? '';
    let hasPending = local.dirty[side] || (local.saving[side] && local.sent[side] !== null && domVal !== local.sent[side]);
    if (opts.fromPatch && opts.patchSide === side) {
      hasPending = local.dirty[side];
    }
    local.serverValue[side] = serverVal;
    if (!hasPending) {
      cur[side] = serverVal;
      if (el && domVal !== serverVal) {
        el.value = serverVal;
        autoGrow(el);
      }
    } else if (el) {
      cur[side] = domVal;
    }
  }
  // Metadata & sync state accepted only if at least as new
  if (s.rev >= cur.rev) {
    cur.rev = s.rev;
    cur.sync_state = s.sync_state;
    cur.sync_target = s.sync_target;
    cur.error = s.error;
    cur.warn = s.warn;
    cur.updated_at = s.updated_at;
    cur.en_source = s.en_source ?? cur.en_source;
    cur.zh_source = s.zh_source ?? cur.zh_source;
    // Delayed text events must not undo a note update.
    const meta = { ...s.meta };
    if ((cur.meta?.note_version || 0) > (meta.note_version || 0)) {
      meta.note_version = cur.meta.note_version;
      meta.review_note = cur.meta.review_note;
    }
    cur.meta = meta;
    cur.kind = s.kind || cur.kind;
    cur.level = s.level ?? cur.level;
    cur.section = s.section ?? cur.section;
    cur.tex_cmd = s.tex_cmd ?? cur.tex_cmd;
    cur.tex_opt = s.tex_opt ?? cur.tex_opt;
  }
  if (cur.kind === 'title') {
    const t = (cur.en || '').trim() || (cur.zh || '').trim();
    if (t && t !== W.paper.title) {
      W.paper.title = t;
      updatePaperTitleDisplay();
    }
  }
  if (cur.kind === 'table') {
    const trow = rowEl(cur.id);
    syncTableSide(trow, cur, 'en');
    syncTableSide(trow, cur, 'zh');
  }
  if (cur.sync_state !== 'translating') W.progress.delete(cur.id);
  if (!opts.bulk) {
    refreshRow(cur);
    refreshTopbar();
    refreshOutline();
    if (cur.id === W.activeId) onActiveSegmentUpdated(cur);
    scheduleRevisionsRefresh();
    markAnalysisDirty();
  } else {
    refreshRow(cur);
  }
}

// ---------------------------------------------------------------------------
// Saving (debounced local PATCH)
// ---------------------------------------------------------------------------

function scheduleSave(segId, side, delay = 280) {
  const local = localOf(segId);
  if (local.saveTimer[side]) clearTimeout(local.saveTimer[side]);
  local.saveTimer[side] = setTimeout(() => {
    local.saveTimer[side] = null;
    saveSide(segId, side);
  }, delay);
}

async function saveSide(segId, side) {
  if (!W || W.destroyed || W.stale || W.restoring) return false;
  const w = W;
  const seg = w.byId.get(segId);
  const el = sideInput(segId, side);
  const local = localOf(segId);
  if (!seg || !el) return true;
  if (local.saveTimer[side]) { clearTimeout(local.saveTimer[side]); local.saveTimer[side] = null; }
  if (!local.dirty[side]) return true;
  if (local.saving[side]) { scheduleSave(segId, side, 90); return false; }
  const value = el.value;
  if (value === local.serverValue[side]) {
    local.dirty[side] = false;
    updateSaveIndicator(); updateRowBadge(seg); refreshTopbar();
    return true;
  }
  local.saving[side] = true;
  local.sent[side] = value;
  local.error = null;
  updateSaveIndicator(); updateRowBadge(seg);
  try {
    const res = await api(`/segments/${segId}`, { method: 'PATCH', body: { side, value, restore_id: w.restoreId } });
    if (W !== w || w.destroyed) return true; // navigated away; server accepted the save
    local.saving[side] = false;
    local.error = null;
    const currentVal = el.value;
    if (currentVal === value) {
      local.dirty[side] = false;
    } else {
      local.dirty[side] = true;
      scheduleSave(segId, side, 50);
    }
    applyServerSegment(res.segment, { fromPatch: true, patchSide: side, sentValue: value });
    updateSaveIndicator();
    refreshTopbar();
    return true;
  } catch (err) {
    if (W !== w || w.destroyed) return false;
    local.saving[side] = false;
    local.error = err.message || '保存失败';
    updateRowBadge(seg);
    updateSaveIndicator();
    if (W.assistTab === 'polish' && W.activeId === segId) {
      const ae = document.activeElement;
      if (W.dom.assistPane.contains(ae)) updatePolishLive(seg); else renderAssist({ keepScroll: true });
    }
    if (err.status === 409 && err.message.includes('已回滚')) onOtherRestore();
    else scheduleSave(segId, side, 1800);
    return false;
  }
}

async function flushSide(segId, side) {
  const local = localOf(segId);
  const el = sideInput(segId, side);
  if (!el) return true;
  if (local.saveTimer[side]) { clearTimeout(local.saveTimer[side]); local.saveTimer[side] = null; }
  let attempts = 0;
  while (attempts < 6) {
    if (!local.dirty[side] && !local.saving[side]) return true;
    if (local.saving[side]) { await sleep(45); attempts += 1; continue; }
    if (el.value === local.serverValue[side]) {
      local.dirty[side] = false;
      updateRowBadge(W.byId.get(segId)); updateSaveIndicator();
      return true;
    }
    await saveSide(segId, side);
    attempts += 1;
    if (local.dirty[side]) await sleep(120);
  }
  return !local.dirty[side] && !local.saving[side];
}

async function flushSegmentSaves(segId, _timeout = 0) {
  const ok1 = await flushSide(segId, 'en');
  const ok2 = await flushSide(segId, 'zh');
  return ok1 && ok2;
}

async function flushAllSaves() {
  if (!W) return true;
  const jobs = [];
  for (const [segId, local] of W.local.entries()) {
    for (const side of ['en', 'zh']) {
      if (local.dirty[side] || local.saving[side]) jobs.push(flushSide(segId, side));
    }
  }
  if (!jobs.length) return true;
  const results = await Promise.all(jobs);
  return results.every(Boolean);
}

function updateSaveIndicator() {
  const el = W.dom && W.dom.saveIndicator;
  if (!el) return;
  if (W.stale) {
    el.className = 'save-ind error';
    el.textContent = '已回滚，请复制草稿后刷新';
    return;
  }
  let anyDirty = false, anySaving = false, anyError = false;
  for (const l of W.local.values()) {
    if (l.dirty.en || l.dirty.zh) anyDirty = true;
    if (l.saving.en || l.saving.zh) anySaving = true;
    if (l.error) anyError = true;
  }
  if (anyError) {
    el.className = 'save-ind error';
    el.innerHTML = `${icon('alertCircle', 13)} 保存失败，正在重试…`;
  } else if (anyDirty || anySaving) {
    el.className = 'save-ind saving';
    el.innerHTML = `${icon('loader', 13, 'spin')} 正在保存…`;
  } else {
    el.className = 'save-ind saved';
    el.innerHTML = `${icon('checkCircle', 13)} 已自动保存`;
  }
}

function handleTextareaInput(el) {
  if (!el || !W) return;
  const row = el.closest('.seg-row');
  if (!row) return;
  const segId = row.dataset.id;
  const side = el.dataset.side;
  const seg = W.byId.get(segId);
  if (!seg) return;
  const local = localOf(segId);
  const value = el.value;
  if (value === (seg[side] ?? '')) { autoGrow(el); return; } // duplicate event (e.g. post-IME)
  seg[side] = value;
  const isDirty = value !== local.serverValue[side];
  local.dirty[side] = isDirty;
  autoGrow(el);
  if (isDirty) {
    local.error = null;
    if (local.saveTimer[side]) clearTimeout(local.saveTimer[side]);
    local.saveTimer[side] = null;
    scheduleSave(segId, side, 280);
  } else {
    if (local.saveTimer[side]) { clearTimeout(local.saveTimer[side]); local.saveTimer[side] = null; }
    local.error = null;
    if (!local.dirty.en && !local.dirty.zh && !local.saving.en && !local.saving.zh) {
      local.error = null;
    }
  }
  if (seg.kind === 'title') {
    const t = (seg.en || '').trim() || (seg.zh || '').trim();
    if (t) { W.paper.title = t; updatePaperTitleDisplay(); }
  } else if (seg.kind === 'heading') {
    // outline updates after save; no-op
  }
  updateRowBadge(seg);
  updateSaveIndicator();
  updateLiveCounts();
}

function updateLiveCounts() {
  const stats = computeLocalStats();
  const setText = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  setText('of-words', formatNumber(stats.wordsEn));
  setText('of-chars', formatNumber(stats.charsZh));
  setText('ch-words', formatNumber(stats.wordsEn));
  setText('ch-chars', formatNumber(stats.charsZh));
  setText('of-issues', formatNumber(stats.actionable));
}

// ---------------------------------------------------------------------------
// Active segment
// ---------------------------------------------------------------------------

function activeSeg() {
  if (!W || !W.activeId) return null;
  return W.byId.get(W.activeId) || null;
}

function setActive(segId, side = null, { resetTabScroll = true } = {}) {
  const seg = W.byId.get(segId);
  if (!seg) return;
  const prevId = W.activeId;
  const changed = prevId !== segId;
  const prevSide = W.activeSide;
  W.activeId = segId;
  writePref('position-' + W.paperId, segId);
  W.diffOpen = changed ? false : W.diffOpen;
  if (seg.kind === 'locked') {
    W.activeSide = null;
  } else if (side === 'en' || side === 'zh') {
    W.activeSide = side;
    W.rewriteSide = side;
  } else if (W.activeSide !== 'en' && W.activeSide !== 'zh') {
    W.activeSide = 'zh';
    W.rewriteSide = 'zh';
  }
  if (changed) {
    W.dom.segmentsEl.querySelectorAll('.seg-row.is-active').forEach((r) => {
      r.classList.remove('is-active');
      const old = W.byId.get(r.dataset.id);
      if (old) updateRowExtra(old);
    });
    const row = rowEl(segId);
    if (row) row.classList.add('is-active');
    updateRowExtra(seg);
    updateOutlineActive();
    if (W.assistTab === 'polish') {
      if (resetTabScroll) W.tabScroll.polish = 0;
      renderAssist({ scrollTop: 0 });
    } else if (W.assistTab === 'history') {
      if (W.revScope === 'segment' && seg.kind !== 'locked') {
        W.tabScroll.history = 0;
        loadRevisions();
      } else if (W.revScope !== 'segment') {
        // keep the full list; jump will highlight below if needed
      }
    }
  } else if (side && side !== prevSide && seg.kind !== 'locked') {
    W.rewriteSide = side;
    if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
  }
}

function jumpToSegment(segId, { side = null, scroll = true, polish = false } = {}) {
  const seg = W.byId.get(segId);
  if (!seg) return;
  const chosenSide = seg.kind === 'locked' ? null : (side === 'en' || side === 'zh' ? side : (W.rewriteSide || 'zh'));
  setActive(segId, chosenSide);
  if (polish) {
    W.assistTab = 'polish';
    W.tabScroll.polish = 0;
    renderAssist();
    openAssistDrawer();
  }
  if (scroll) {
    requestAnimationFrame(() => {
      const row = rowEl(segId);
      if (row) row.querySelectorAll('textarea').forEach((ta) => autoGrow(ta));
    });
    scrollRowIntoView(segId);
  }
}

function scrollRowIntoView(segId) {
  const row = rowEl(segId);
  if (!row) return;
  const scroller = W.dom.editorScroll;
  const headers = W.dom.colHeaders;
  const rowTop = row.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  const offset = (headers ? headers.offsetHeight : 48) + 18;
  const target = Math.max(0, rowTop - offset);
  scroller.scrollTo({ top: target, behavior: 'smooth' });
  row.classList.remove('flash');
  void row.offsetWidth;
  row.classList.add('flash');
  setTimeout(() => row.classList.remove('flash'), 1400);
}

function onActiveSegmentUpdated(seg) {
  if (W.assistTab !== 'polish') return;
  const ae = document.activeElement;
  if (W.dom.assistPane.contains(ae)) updatePolishLive(seg);
  else renderAssist({ keepScroll: true });
}

// ---------------------------------------------------------------------------
// Outline & sidebar
// ---------------------------------------------------------------------------

function computeOutline() {
  const headings = W.segments.filter((s) => s.kind === 'heading');
  const content = W.segments.filter((s) => s.kind !== 'locked' && !(s.meta || {}).hidden);
  const actionable = (s) => {
    const l = localOf(s.id);
    return l.dirty.en || l.dirty.zh || l.saving.en || l.saving.zh || l.error || ['untranslated', 'zh_to_en', 'en_to_zh', 'error'].includes(s.sync_state);
  };
  const err = (s) => s.sync_state === 'error' || localOf(s.id).error;
  return headings.map((h, idx) => {
    const lv = Math.max(1, Math.min(4, h.level || 1));
    let endSeq = Infinity;
    for (let j = idx + 1; j < headings.length; j++) {
      if (Math.max(1, Math.min(4, headings[j].level || 1)) <= lv) { endSeq = headings[j].seq; break; }
    }
    let pending = 0, errors = 0;
    for (const s of content) {
      if (s.seq >= h.seq && s.seq < endSeq) {
        if (err(s)) errors += 1;
        else if (actionable(s)) pending += 1;
      }
    }
    return { heading: h, level: lv, pending, errors };
  });
}

function updateOutlineKicker(label, hint) {
  const l = document.getElementById('outline-kicker-label');
  if (l) l.textContent = label;
  const h = document.getElementById('outline-kicker-hint');
  if (h) h.textContent = hint;
}

function searchSnippet(text, q, lang) {
  const raw = String(text || '').replace(/\s+/g, ' ').trim();
  const ql = q.toLowerCase();
  const idx = raw.toLowerCase().indexOf(ql);
  if (idx < 0) return esc(raw.slice(0, 72));
  const start = Math.max(0, idx - 22);
  const end = Math.min(raw.length, idx + q.length + 46);
  return (start > 0 ? '…' : '')
    + esc(raw.slice(start, idx))
    + `<mark>${esc(raw.slice(idx, idx + q.length))}</mark>`
    + esc(raw.slice(idx + q.length, end))
    + (end < raw.length ? '…' : '');
}

function plainSearchText(seg, value) {
  const text = String(value || '');
  if (seg && seg.kind === 'table') {
    return text.split(/\r?\n/).filter((ln) => !/^\s*\|\s*:?-+/.test(ln)).map((ln) => ln.replace(/\|/g, ' ')).join(' ');
  }
  return text;
}

function renderSearchResults() {
  const list = W.dom.outlineList;
  if (!list) return;
  const q = W.searchQuery.trim();
  const ql = q.toLowerCase();
  const matches = [];
  let total = 0;
  for (const seg of W.segments) {
    if (!seg || seg.kind === 'locked') continue;
    const en = plainSearchText(seg, seg.en || '');
    const zh = plainSearchText(seg, seg.zh || '');
    const enHit = en.toLowerCase().includes(ql);
    const zhHit = zh.toLowerCase().includes(ql);
    if (!enHit && !zhHit) continue;
    total += 1;
    if (matches.length < 60) matches.push({ seg, enHit, zhHit, en, zh });
  }
  updateOutlineKicker('搜索结果', total ? `${total} 处 · Enter 跳转` : '0 处匹配');
  if (!total) {
    list.innerHTML = `<div class="outline-empty"><strong>没有找到“${esc(q)}”</strong>试试更短的关键词，或检查是否有拼写差异。<br><button type="button" data-search-clear-inline>清除搜索</button></div>`;
    return;
  }
  list.innerHTML = matches.map(({ seg, enHit, zhHit, en, zh }) => {
    const locPrefix = seg.kind === 'table' ? '表' : (seg.kind === 'figure' ? '图' : '¶');
    const loc = seg.kind === 'title' ? '论文标题' : `${locPrefix} ${pad2(seg.seq)} · ${seg.section || (seg.kind === 'heading' ? '标题' : '正文')}`;
    const primaryLang = zhHit ? 'zh' : 'en';
    const primary = searchSnippet(primaryLang === 'zh' ? zh : en, q, primaryLang);
    const secondary = zhHit && enHit ? `<div class="sr-snippet secondary lang-en">${searchSnippet(en, q, 'en')}</div>` : '';
    const isHead = seg.kind === 'heading';
    return `<button type="button" class="outline-result ${W.activeId === seg.id ? 'active' : ''}" data-search-id="${esc(seg.id)}" title="定位到此段落">
      <div class="sr-top"><span class="sr-loc">${esc(loc)}</span>${isHead ? '<span class="sr-kind">标题</span>' : ''}</div>
      <div class="sr-snippet lang-${primaryLang}">${primary}</div>
      ${secondary}
    </button>`;
  }).join('') + (total > matches.length ? `<div class="outline-more">还有 ${total - matches.length} 处匹配，输入更长的关键词可缩小范围。</div>` : '');
}

function refreshOutline() {
  if (!W || W.destroyed) return;
  const stats = computeLocalStats();
  const setText = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  setText('op-fraction', stats.total ? `${stats.synced} / ${stats.total} 段` : '尚无内容');
  const fill = document.getElementById('op-fill');
  if (fill) fill.style.width = `${stats.total ? Math.round(stats.synced / stats.total * 100) : 0}%`;
  setText('op-pending', stats.total === 0 ? '输入任一语言开始创作' : (stats.pending ? `${stats.pending} 段待同步${stats.errors ? ` · ${stats.errors} 段失败` : ''}` : '中英文已完全同步'));
  setText('op-percent', stats.total ? `${Math.round(stats.synced / stats.total * 100)}%` : '');
  updateLiveCounts();

  const list = W.dom.outlineList;
  if (!list) return;
  const notes = W.segments.filter((s) => s.meta?.review_note);
  const outstanding = notes.filter((s) => !s.meta.review_note.resolved);
  document.getElementById('note-count').textContent = outstanding.length;
  if ((W.searchQuery || '').trim()) {
    renderSearchResults();
    return;
  }
  if (W.noteList) {
    updateOutlineKicker('段落批注', `${outstanding.length} 条待处理`);
    const resolved = notes.filter((s) => s.meta.review_note.resolved);
    list.innerHTML = `<button class="btn btn-outline btn-sm full" data-edit-note="active">${icon('message',14)} 批注当前段落</button>` +
      [...outstanding, ...resolved].map((seg) => {
        const note = seg.meta.review_note;
        return `<div class="note-item ${note.resolved ? 'resolved' : ''}">
          <button data-note-jump="${seg.id}" title="定位到段落">
            <b>${note.resolved ? '已解决 · ' : ''}${esc(locLabel(seg))}</b>
            <span>${esc(note.text)}</span>
          </button>
          <button class="icon-btn tiny" data-edit-note="${seg.id}" title="编辑或解决批注" aria-label="编辑或解决批注">${icon('edit',14)}</button>
        </div>`;
      }).join('') + (!notes.length ? '<p class="outline-empty">选中段落后，在这里记录需要核对的问题。</p>' : '');
    return;
  }
  updateOutlineKicker('章节大纲', '');
  const outline = computeOutline();
  if (!outline.length) {
    list.innerHTML = `<button type="button" class="outline-item active" data-outline-id="__none__" data-outline-seq="-1" style="--lvl:0">
      <span class="oi-dot ok"></span><span class="oi-text">正文</span></button>`;
    return;
  }
  list.innerHTML = outline.map((o) => {
    const h = o.heading;
    const text = (h.zh || '').trim() || (h.en || '').trim() || '未命名标题';
    const cls = o.errors ? 'err' : (o.pending ? 'pend' : 'ok');
    const count = o.errors + o.pending;
    const tip = o.errors ? `${o.errors} 段失败，${o.pending} 段待同步` : (o.pending ? `${o.pending} 段待同步` : '已同步');
    return `<button type="button" class="outline-item lv-${o.level}" data-outline-id="${esc(h.id)}" data-outline-seq="${h.seq}" style="--lvl:${Math.min(o.level - 1, 3)}" title="${esc(tip)}">
      <span class="oi-dot ${cls}"></span><span class="oi-text">${esc(text)}</span>${count ? `<span class="oi-count ${cls}">${count}</span>` : ''}
    </button>`;
  }).join('');
  updateOutlineActive(false);
}

function updateOutlineActive(autoScroll = true) {
  if (!W || !W.dom.outlineList) return;
  const list = W.dom.outlineList;
  const items = [...list.querySelectorAll('.outline-item')];
  if (!items.length) return;
  const seg = activeSeg();
  const activeSeq = seg ? seg.seq : -1;
  let best = null;
  let bestSeq = -Infinity;
  for (const item of items) {
    const seq = Number(item.dataset.outlineSeq);
    if (seq === -1) { if (!best) best = item; continue; }
    if (seq <= activeSeq && seq > bestSeq) { bestSeq = seq; best = item; }
  }
  if (!best) best = items.find((it) => Number(it.dataset.outlineSeq) !== -1) || items[0];
  items.forEach((it) => {
    const on = it === best;
    it.classList.toggle('active', on);
    if (on) it.setAttribute('aria-current', 'true'); else it.removeAttribute('aria-current');
  });
  if (autoScroll && best) {
    const top = best.offsetTop;
    const bottom = top + best.offsetHeight;
    if (top < list.scrollTop + 4) list.scrollTop = Math.max(0, top - 10);
    else if (bottom > list.scrollTop + list.clientHeight - 4) list.scrollTop = bottom - list.clientHeight + 10;
  }
}

function updatePaperTitleDisplay() {
  if (!W || !W.paper) return;
  const rawTitle = W.paper.title || '未命名论文';
  const title = prettyTitle(rawTitle) || '未命名论文';
  const el = document.getElementById('ws-title');
  if (el) { el.textContent = title; el.title = title; }
  const ot = document.getElementById('outline-title');
  if (ot) ot.textContent = title;
  document.title = `${title} · 精修工作台 · 纸间 PaperWeave`;
}

function updatePaperMetaUI() {
  if (!W) return;
  const p = W.paper;
  updatePaperTitleDisplay();
  const meta = document.getElementById('outline-meta');
  if (meta) {
    const parts = [];
    if ((p.authors || '').trim()) parts.push(p.authors.trim());
    if ((p.venue || '').trim()) parts.push(p.venue.trim());
    meta.textContent = parts.length ? parts.join(' · ') : '未填写作者与期刊';
  }
  const pill = document.getElementById('ws-status-pill');
  if (pill) {
    const sm = STATUS_META[p.status] || STATUS_META.draft;
    pill.className = `status-pill st-${sm.cls}`;
    pill.innerHTML = `<span class="sp-dot"></span>${esc(sm.label)}`;
  }
  const src = document.getElementById('oh-source');
  if (src) src.textContent = p.source_filename || '';
  const fmtEl = document.getElementById('oh-format');
  if (fmtEl) {
    const fm = p.is_demo ? { label: '示例论文', cls: 'blank' } : FORMAT_META[p.source_format] || FORMAT_META.blank;
    fmtEl.className = `fmt-badge fmt-${fm.cls}`;
    fmtEl.innerHTML = `${icon('fileText', 13)} ${esc(fm.label)}`;
  }
}

// ---------------------------------------------------------------------------
// Top bar / banners / view controls
// ---------------------------------------------------------------------------

function updateSyncHint() {
  const el = document.getElementById('sync-hint');
  if (!el) return;
  const s = W.settings || {};
  if (!s.configured) {
    el.innerHTML = `<button type="button" class="inline-link" data-banner-action="settings">配置模型以开启双向同步</button>`;
  } else if (s.auto_sync === false) {
    el.textContent = '自动同步已暂停';
  } else {
    const sec = ((Number(s.sync_delay_ms) || 600) / 1000).toFixed(1);
    el.textContent = `双向同步 · ${sec} 秒`;
  }
}

function renderBanners() {
  const box = W.dom.banners;
  if (!box) return;
  const parts = [];
  if (W.stale) parts.push(`<div class="ws-banner warn">${icon('alertTriangle', 15)}<span class="wb-text">其他窗口已回滚全文，请先复制未保存的草稿。</span><button class="link-btn" data-refresh-paper>刷新稿件</button></div>`);
  const warnings = (W.paper && W.paper.warnings) || [];
  warnings.forEach((w, i) => {
    const key = 'warn-' + i;
    if (W.dismissed.has(key)) return;
    parts.push(`<div class="ws-banner warn">${icon('alertTriangle', 15)}<span class="wb-text">${esc(w)}</span><button type="button" class="wb-close" data-dismiss-banner="${key}" aria-label="关闭提示">${icon('x', 14)}</button></div>`);
  });
  box.innerHTML = parts.join('');
  box.hidden = parts.length === 0;
  requestAnimationFrame(() => autoGrowAll());
}

function renderBatchUI() {
  if (!W || !W.dom.translateBtn) return;
  const stats = computeLocalStats();
  const job = W.job && W.job.status === 'running' ? W.job : null;
  const pill = W.dom.batchPill;
  if (pill) {
    if (job) {
      const cancel = !!job.cancelRequestedLocal;
      pill.innerHTML = `<div class="job-pill" role="status">
        <span class="jp-ico">${icon('loader', 14, 'spin')}</span>
        <span class="jp-text">${cancel ? '正在取消…' : `正在翻译 <b>${job.done}/${job.total}</b>`}</span>
        <span class="jp-track"><span style="width:${Math.max(0, Math.min(100, job.percent || 0))}%"></span></span>
        <button type="button" class="jp-cancel" data-job-cancel title="取消全文翻译" aria-label="取消全文翻译" ${cancel ? 'disabled' : ''}>${icon('x', 13)}</button>
      </div>`;
    } else {
      pill.innerHTML = '';
    }
  }
  const btn = W.dom.translateBtn;
  btn.classList.remove('btn-primary', 'btn-outline', 'btn-soft');
  if (job) {
    btn.disabled = true;
    btn.className = 'btn btn-soft btn-sm';
    btn.innerHTML = `${icon('loader', 15, 'spin')} 翻译进行中`;
    btn.title = `正在翻译 ${job.done}/${job.total} 段`;
  } else if (stats.actionable > 0) {
    btn.disabled = false;
    btn.className = 'btn btn-primary btn-sm';
    btn.innerHTML = `${icon('sparkles', 15)} 翻译待同步 <span class="btn-count">${stats.actionable}</span>`;
    btn.title = `翻译全部待同步段落（${stats.actionable} 段）`;
  } else if (stats.translating > 0) {
    btn.disabled = true;
    btn.className = 'btn btn-soft btn-sm';
    btn.innerHTML = `${icon('loader', 15, 'spin')} 正在同步 ${stats.translating} 段`;
    btn.title = '段落正在同步';
  } else {
    btn.disabled = true;
    btn.className = 'btn btn-soft btn-sm';
    btn.innerHTML = `${icon('check', 15)} 全部已同步`;
    btn.title = '所有非空段落均已同步';
  }
}

function refreshTopbar() {
  renderBatchUI();
  updateSaveIndicator();
}

function updateViewControls() {
  const scroll = W.dom.editorScroll;
  if (scroll) scroll.dataset.view = W.view;
  document.querySelectorAll('#view-toggle button').forEach((b) => {
    const on = b.dataset.view === W.view;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  requestAnimationFrame(() => autoGrowAll());
}

function setView(view) {
  if (!['both', 'zh', 'en'].includes(view)) return;
  W.view = view;
  if (view !== 'both') {
    W.activeSide = view;
    W.rewriteSide = view;
    if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
  }
  try { localStorage.setItem('pw_view', view); } catch { /* noop */ }
  updateViewControls();
  updateTopMenuState();
}

function openAssistDrawer() {
  if (!W) return;
  if (W.dom.root.classList.contains('is-focused')) toggleFocus();
  W.dom.root.classList.remove('outline-open');
  W.dom.root.classList.add('assist-open');
}
function closeAssistDrawer() {
  if (!W) return;
  W.dom.root.classList.remove('assist-open');
}

// ---------------------------------------------------------------------------
// Assistant panel: shared shell
// ---------------------------------------------------------------------------

function polishHtml() {
  const seg = activeSeg();
  return `${activeCardHtml(seg)}${rewriteCardHtml(seg)}${quickCardHtml(seg)}
    ${isConfigured() ? '' : `<button class="assist-tip model-link" data-banner-action="settings">${icon('settings',16)} 配置模型后即可翻译和润色 ${icon('chevronRight',14)}</button>`}`;
}

function activeCardHtml(seg) {
  if (!seg) {
    return `<div class="assist-card active-card" id="polish-active-card">
      <div class="assist-kicker"><span>当前段落</span></div>
      <div class="active-empty">${icon('target', 22)}<p>点击编辑区任意段落，或从左侧大纲和体检列表定位。</p></div>
    </div>`;
  }
  if (seg.kind === 'locked') {
    const meta = seg.meta || {};
    return `<div class="assist-card active-card locked-active" id="polish-active-card">
      <div class="assist-kicker"><span>当前段落</span><span class="ak-loc">${esc(locLabel(seg))}</span></div>
      <button class="link-btn" data-edit-note="active">${icon('message',14)} 批注</button>
      <div class="active-empty">${icon('lock', 22)}<p><strong>${esc(meta.label || '锁定内容')}</strong><br>公式、图表、表格与参考文献会被原样保留，不参与翻译与改写；导出 LaTeX 时会完整回写。</p></div>
    </div>`;
  }
  const info = getSyncInfo(seg);
  const side = W.rewriteSide === 'en' ? 'en' : 'zh';
  const val = (seg[side] || '').trim();
  const differs = (seg.en || '').trim() && (seg.en_source || '').trim() && (seg.en || '').trim() !== (seg.en_source || '').trim();
  return `<div class="assist-card active-card" id="polish-active-card">
    <div class="assist-kicker"><span>当前段落</span><span class="ak-loc">${esc(locLabel(seg))}</span></div>
    <div class="active-top">
      <span class="active-kind">${esc(kindLabel(seg))} · ${TARGET_NAME[side]}</span>
      <span class="active-state state-${info.state}" id="polish-live-state">${icon(info.ico, 13, info.spin ? 'spin' : '')} ${esc(info.short)}</span>
    </div>
    <div class="active-preview side-${side} ${val ? '' : 'empty'}" id="polish-live-preview">${val ? esc(val) : `所选${TARGET_NAME[side]}一侧还没有内容`}</div>
    <div class="active-actions">
      ${differs ? `<button type="button" class="diff-toggle" data-action="toggle-diff">${icon('quote', 14)} ${W.diffOpen ? '收起原稿对比' : '原稿对比'}</button>` : `<span class="active-no-diff">${icon('checkCircle', 13)} 英文未改动</span>`}
      <span class="active-link-group">
        <button type="button" class="link-btn compact" data-action="focus-row" title="滚动定位到当前段落">${icon('target', 13)} 定位</button>
        <button type="button" class="link-btn compact" data-action="insert-after" title="在当前段落之后插入一个空白段落">${icon('plus', 13)} 插段</button>
        <button type="button" class="link-btn compact" data-edit-note="active" title="为当前段落添加批注">${icon('message', 13)} 批注</button>
      </span>
    </div>
    ${seg.warn ? `<div class="active-warn">${icon('alertTriangle', 14)}<span>${esc(seg.warn)}</span></div>` : ''}
  </div>`;
}

function canRewrite(seg, side) {
  if (!seg || ['locked', 'table'].includes(seg.kind) || W.rewriteBusy) return false;
  return !!(seg[side] || '').trim();
}

function rewriteCardHtml(seg) {
  const side = W.rewriteSide === 'en' ? 'en' : 'zh';
  const can = canRewrite(seg, side);
  const disabled = can ? '' : 'disabled';
  const busy = W.rewriteBusy;
  const btnLabel = '预览改写建议';
  const busySide = W.rewriteSideBusy || side;
  return `<div class="assist-card rewrite-card">
    <div class="ac-title"><h3>${icon('sparkles', 17)} 自然化改写</h3></div>
    <div class="segmented full side-toggle" id="rewrite-side-toggle" role="group" aria-label="重写作用对象">
      <button type="button" data-rewrite-side="zh" class="${side === 'zh' ? 'active' : ''}" ${busy ? 'disabled' : ''}>${icon('pen', 13)} 中文</button>
      <button type="button" data-rewrite-side="en" class="${side === 'en' ? 'active' : ''}" ${busy ? 'disabled' : ''}>English</button>
    </div>
    <div class="ac-label">改写强度 <span class="ac-hint" title="轻度保留原句结构；标准重组模板句式；深度可大幅改写句式与句序，但必须保留全部信息与限定。">?</span></div>
    <div class="segmented full intensity-toggle" role="group" aria-label="改写强度">
      ${['light', 'standard', 'deep'].map((k) => `<button type="button" data-intensity="${k}" class="${W.intensity === k ? 'active' : ''}" ${busy ? 'disabled' : ''}>${k === 'light' ? '轻度' : k === 'standard' ? '标准' : '深度'}</button>`).join('')}
    </div>
    <div class="intensity-note" id="intensity-note">${esc(INTENSITY_NOTE[W.intensity] || INTENSITY_NOTE.standard)}</div>
    <button type="button" class="btn btn-accent btn-lg full" id="btn-humanize" ${disabled}>
      ${busy ? `${icon('loader', 17, 'spin')} 正在精修${TARGET_NAME[busySide]}稿…` : `${icon('sparkles', 17)} ${btnLabel}`}
    </button>
    <div class="ac-foot-note">${icon('shield', 13)} 接受后才写入正文，可在「修订」中恢复。</div>
  </div>`;
}

function quickCardHtml(seg) {
  const side = W.rewriteSide === 'en' ? 'en' : 'zh';
  const disabled = canRewrite(seg, side) ? '' : 'disabled';
  const busy = W.rewriteBusy;
  const acts = [
    ['academic', '更学术', 'bookOpen', '提升用词准确性、搭配与学术语域'],
    ['concise', '更简洁', 'minus', '删去冗余与空洞修饰，保留全部信息'],
    ['fluent', '更流畅', 'wind', '调整语序、指代与衔接，读起来更自然'],
    ['logic', '逻辑更紧', 'target', '显化因果、对比与让步，收紧论证链条'],
  ];
  return `<div class="assist-card quick-card">
    <div class="ac-title"><h3>快速润色</h3><span class="ac-sub">${TARGET_NAME[side]}</span></div>
    <div class="quick-grid">
      ${acts.map(([k, label, ico, tip]) => `<button type="button" class="quick-btn" data-polish="${k}" title="${esc(tip)}" ${busy || disabled ? 'disabled' : ''}>${icon(ico, 15)} ${label}</button>`).join('')}
    </div>
    <div class="custom-rewrite">
      <input type="text" id="custom-instruction" maxlength="300" placeholder="输入自定义润色要求…" value="${esc(W.customDraft || '')}" ${busy || disabled ? 'disabled' : ''}>
      <button type="button" class="btn btn-outline btn-sm" id="btn-custom-rewrite" ${busy || disabled ? 'disabled' : ''}>预览</button>
    </div>

  </div>`;
}

function locLabel(seg) {
  if (seg.kind === 'title') return '论文标题';
  const sec = (seg.section || '').trim() || (seg.kind === 'heading' ? '标题' : '正文');
  return `¶ ${pad2(seg.seq)} · ${sec}`;
}

function kindLabel(seg) {
  if (seg.kind === 'title') return '标题';
  if (seg.kind === 'heading') return `标题 L${seg.level || 1}`;
  if (seg.kind === 'locked') return '锁定内容';
  if (seg.kind === 'table') return '表格';
  if (seg.kind === 'figure') return '插图题注';
  if ((seg.meta || {}).caption) return '题注';
  return '正文';
}

function updatePolishLive(seg) {
  if (!W || !seg || W.assistTab !== 'polish') return;
  const card = document.getElementById('polish-active-card');
  if (card && W.activeId === seg.id) {
    const tmp = document.createElement('div');
    tmp.innerHTML = activeCardHtml(seg);
    const fresh = tmp.firstElementChild;
    if (fresh) card.replaceWith(fresh);
  }
  const side = W.rewriteSide === 'en' ? 'en' : 'zh';
  const can = canRewrite(seg, side);
  const btn = document.getElementById('btn-humanize');
  if (btn) btn.disabled = !can;
  document.querySelectorAll('.quick-card [data-polish]').forEach((b) => { b.disabled = !can; });
  const customBtn = document.getElementById('btn-custom-rewrite');
  if (customBtn) customBtn.disabled = !can;
  const input = document.getElementById('custom-instruction');
  if (input) input.disabled = !can;
}

// ---------------------------------------------------------------------------
// Rewrite (humanize / polish / custom)
// ---------------------------------------------------------------------------

function settingsCallback() {
  return (newSettings) => {
    if (!W) return;
    W.settings = newSettings;
    updateSyncHint();
    renderBatchUI();
    renderBanners();
    if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
    if (W.assistTab === 'terms') renderAssist({ keepScroll: true });
    // Refresh placeholders that mention configuration.
    for (const seg of W.segments) {
      if (seg.kind === 'locked') continue;
      const row = rowEl(seg.id);
      if (!row) continue;
      row.querySelectorAll('textarea.seg-input').forEach((ta) => { ta.placeholder = placeholderFor(seg, ta.dataset.side); });
    }
  };
}

async function runRewrite(action, { side, intensity, instruction } = {}) {
  if (!W || W.rewriteBusy || modalIsOpen()) return;
  const w = W;
  const seg = activeSeg();
  if (!seg) { toast('请先点击选择一个段落', 'info'); return; }
  if (seg.kind === 'locked') { toast('锁定内容不参与改写', 'info'); return; }
  if (seg.kind === 'table') { toast('表格请在单元格中直接编辑，译文会自动同步，不支持整段改写', 'info'); return; }
  if (!isConfigured()) {
    toast('请先配置模型 API，再进行段落改写', 'warn');
    w.actions.openSettings(settingsCallback());
    return;
  }
  const useSide = side === 'en' ? 'en' : 'zh';
  if (!(seg[useSide] || '').trim()) { toast(`所选${TARGET_NAME[useSide]}一侧没有内容，请切换作用对象`, 'warn'); return; }
  if (action === 'custom' && !(instruction || '').trim()) { toast('请填写自定义改写要求', 'warn'); return; }
  // Make sure local edits are on the server before rewriting.
  const saved = await flushSegmentSaves(seg.id);
  if (W !== w || w.destroyed) return;
  if (!saved) { toast('修改尚未保存成功，请稍后重试', 'error'); return; }
  const freshSeg = w.byId.get(seg.id);
  if (!freshSeg || W.rewriteBusy || modalIsOpen()) return;
  const local = localOf(seg.id);
  const baseRev = freshSeg.rev;
  local.rewriting = true;
  W.rewriteBusy = true;
  W.rewriteSegId = seg.id;
  W.rewriteSideBusy = useSide;
  W.rewriteSide = useSide;
  refreshRow(freshSeg);
  if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
  try {
    const body = { side: useSide, action, base_rev: baseRev };
    if (action === 'humanize') body.intensity = intensity || W.intensity || 'standard';
    if (action === 'custom') body.instruction = (instruction || '').trim();
    const isCurrent = () => W === w && !w.destroyed && !w.stale && w.byId.get(seg.id)?.rev === baseRev &&
      !local.composing && !local.dirty.en && !local.dirty.zh && !local.saving.en && !local.saving.zh;
    const res = await reviewRewrite(freshSeg, body, locLabel(freshSeg), isCurrent);
    if (W !== w || w.destroyed || !res) return;
    applyServerSegment(res.segment);
    const other = TARGET_NAME[setSqlTarget(useSide)];
    toast(res.scheduled ? `已接受改写，正在同步${other}…` : `已接受改写，${other}待同步`, 'success');
    if (action === 'custom') w.customDraft = '';
  } catch (err) {
    if (W === w && !w.destroyed) toast(err.message || '改写失败，请重试', 'error');
  } finally {
    local.rewriting = false;
    w.rewriteBusy = false;
    w.rewriteSegId = null;
    w.rewriteSideBusy = null;
    if (W === w && !w.destroyed) {
      refreshRow(freshSeg);
      if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
    }
  }
}

// ---------------------------------------------------------------------------
// Check tab (heuristic AI-trace report)
// ---------------------------------------------------------------------------

function checkCategoryBar(c, maxW) {
  const pct = maxW > 0 ? Math.round((c.weight / maxW) * 100) : 0;
  return `<div class="cat-row">
    <div class="cat-head"><span>${esc(c.label)}</span><span class="cat-num">${c.weight ? `${c.weight} 点` : '—'}${c.key === 'rhythm' ? '' : ` · ${c.count} 处`}</span></div>
    <div class="cat-track"><span class="cat-fill cat-${c.key}" style="width:${pct}%"></span></div>
  </div>`;
}

function flagSnippet(f) {
  const useEn = (f.en_score || 0) >= (f.zh_score || 0) && f.snippet_en;
  const snippet = useEn ? f.snippet_en : (f.snippet_zh || f.snippet_en || '');
  const lang = useEn ? 'en' : 'zh';
  const terms = (f.markers || []).filter((m) => m.lang === lang).map((m) => m.term.split(' / ')[0]);
  return highlightMarkers(snippet, terms);
}

function styleCheckHtml() {
  const a = W.analysis;
  const loading = W.analysisLoading;
  const header = `<div class="assist-kicker"><span>全文 AI 痕迹体检</span><button type="button" class="icon-btn tiny" id="btn-refresh-analysis" title="重新体检" aria-label="重新体检" ${loading ? 'disabled' : ''}>${icon('refresh', 14, loading ? 'spin' : '')}</button></div>`;
  if (!a && loading) {
    return `${header}<div class="check-loading"><div class="ring-skeleton"></div><div class="sk-line w60"></div><div class="sk-line w90"></div><div class="sk-line w75"></div></div>`;
  }
  if (!a) {
    return `${header}<div class="assist-error">${icon('alertTriangle', 18)}<p>${esc(W.analysisError || '尚未生成体检结果')}</p><button type="button" class="btn btn-outline btn-sm" data-action="retry-analysis">${icon('refresh', 14)} 重新体检</button></div>`;
  }
  const o = a.overall || {};
  const score = Number(o.score || 0);
  const r = 46;
  const circ = 2 * Math.PI * r;
  const offset = circ * (1 - Math.max(0, Math.min(100, score)) / 100);
  const cats = a.categories || [];
  const maxW = Math.max(1, ...cats.map((c) => c.weight || 0));
  const topMarkers = a.top_markers || [];
  const flags = a.flagged_segments || [];
  const enScore = o.en_score ?? 0;
  const zhScore = o.zh_score;
  return `${header}
    <div class="assist-card check-score-card">
      <div class="score-ring-wrap">
        <svg class="score-ring lvl-${o.level || 'natural'}" viewBox="0 0 120 120" width="128" height="128" aria-hidden="true">
          <circle class="ring-bg" cx="60" cy="60" r="${r}" fill="none" stroke-width="8"/>
          <circle class="ring-val" cx="60" cy="60" r="${r}" fill="none" stroke-width="8" stroke-linecap="round"
            stroke-dasharray="${circ.toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}" transform="rotate(-90 60 60)"/>
        </svg>
        <div class="score-center"><strong>${score}</strong><span>/ 100</span></div>
      </div>
      <div class="score-meta">
        <span class="score-level lvl-${o.level || 'natural'}">${esc(o.label || '')}</span>
        <div class="score-langs"><span>英文 <b>${enScore}</b></span><span>中文 <b>${zhScore == null ? '—' : zhScore}</b></span></div>
        <div class="score-stats">检测 ${o.segments_screened || 0} 段 · 标记 ${o.markers_count || 0} 处${loading ? ` · <span class="refreshing">${icon('loader', 11, 'spin')} 刷新中</span>` : ''}</div>
      </div>
    </div>
    ${W.analysisError ? `<div class="inline-error">${icon('alertCircle', 14)} ${esc(W.analysisError)}</div>` : ''}
    <div class="assist-card check-cats">
      <div class="ac-title"><h3>痕迹构成</h3><span class="ac-sub">启发式权重</span></div>
      ${cats.map((c) => checkCategoryBar(c, maxW)).join('')}
    </div>
    ${topMarkers.length ? `<div class="assist-card check-markers">
      <div class="ac-title"><h3>高频标记</h3><span class="ac-sub">按权重排序</span></div>
      <div class="marker-cloud">${topMarkers.map((m) => `<span class="marker-chip lang-${m.lang}"><em>${m.lang === 'en' ? 'EN' : '中'}</em>${esc(m.term)}${m.count > 1 ? `<b>×${m.count}</b>` : ''}</span>`).join('')}</div>
    </div>` : ''}
    <div class="assist-card check-flags">
      <div class="ac-title"><h3>优先复核段落</h3><span class="ac-sub">${flags.length} 段</span></div>
      ${flags.length ? flags.map((f) => `
        <div class="flag-item" role="button" tabindex="0" data-flag-id="${esc(f.segment_id)}" data-flag-side="${(f.en_score || 0) >= (f.zh_score || 0) ? 'en' : 'zh'}">
          <div class="flag-top">
            <span class="flag-loc">¶ ${pad2(f.seq)} · ${esc((f.section || (f.kind === 'title' ? '标题' : '正文'))).slice(0, 22)}</span>
            <span class="flag-score lvl-${f.level || 'natural'}">${f.score}</span>
          </div>
          <div class="flag-snippet">${flagSnippet(f)}</div>
          <div class="flag-foot">
            <div class="flag-tags">${(f.markers || []).slice(0, 3).map((m) => `<span>${esc(m.term.split(' / ')[0])}${m.count > 1 ? `×${m.count}` : ''}</span>`).join('')}${(f.markers || []).length > 3 ? `<span>+${f.markers.length - 3}</span>` : ''}</div>
            <button type="button" class="flag-go" data-flag-polish="${esc(f.segment_id)}" data-flag-side="${(f.en_score || 0) >= (f.zh_score || 0) ? 'en' : 'zh'}">去精修 ${icon('arrowRight', 12)}</button>
          </div>
        </div>`).join('') : `<div class="check-clean">${icon('checkCircle', 20)}<p>没有发现明显的套话、模板句式或过度整齐的节奏。</p></div>`}
    </div>
    <div class="assist-tip subtle">${icon('info', 14)}<span>${esc(a.note || '')}</span></div>`;
}

// ---------------------------------------------------------------------------
// Check tab: pre-submission QA (deterministic) + AI-trace screening
// ---------------------------------------------------------------------------

const QA_FILTERS = [
  { key: 'all', label: '全部' },
  { key: 'error', label: '错误' },
  { key: 'warn', label: '提醒' },
];

function qaFilteredIssues() {
  const q = W && W.qa;
  if (!q) return [];
  const issues = q.issues || [];
  if (W.qaFilter === 'error') return issues.filter((i) => i.severity === 'error');
  if (W.qaFilter === 'warn') return issues.filter((i) => i.severity === 'warn');
  return issues;
}

function qaIssueLoc(it) {
  if (it.kind === 'title') return '标题';
  const sec = (it.section || '').trim() || (it.kind === 'heading' ? '标题' : '正文');
  return `¶ ${pad2(it.seq)} · ${sec}`;
}

function qaDetailHtml(it) {
  const d = it.detail || {};
  const parts = [];
  if (it.category === 'number') {
    (d.missing || []).slice(0, 8).forEach((n) => parts.push(`<span class="qa-num miss">缺 ${esc(n)}</span>`));
    (d.extra || []).forEach((n) => { if (parts.length < 14) parts.push(`<span class="qa-num extra">多 ${esc(n)}</span>`); });
  } else if (it.category === 'term' && d.en) {
    parts.push(`<span class="qa-chip">${esc(d.en)} → ${esc(d.zh)}</span>`);
    if (d.missing_side === 'zh') parts.push(`<span class="qa-chip sub">中文未用固定译法</span>`);
    else if (d.missing_side === 'en') parts.push(`<span class="qa-chip sub">中文已用该术语，英文缺少</span>`);
  } else if (it.category === 'xref' && d.type) {
    const lbl = d.type === 'duplicate_label' ? `重复 \\label{${d.label}}` : (d.type === 'undefined_ref' ? `未定义 \\ref{${d.label}}` : `未定义 \\cite{${d.key}}`);
    parts.push(`<span class="qa-chip">${esc(lbl)}</span>`);
  }
  return parts.length ? `<div class="qa-details">${parts.join('')}</div>` : '';
}

function qaIssueHtml(it, idx) {
  const ico = it.severity === 'error' ? 'alertCircle' : 'alertTriangle';
  return `<div class="qa-item sev-${it.severity}" role="button" tabindex="0" data-qa-index="${idx}">
    <div class="qa-top">
      <span class="qa-loc">${esc(qaIssueLoc(it))}</span>
      <span class="qa-tag sev-${it.severity}">${icon(ico, 11)} ${esc(it.category_label || it.category)} · ${esc(it.severity_label || '')}</span>
    </div>
    <div class="qa-msg">${esc(it.message)}</div>
    ${qaDetailHtml(it)}
    <div class="qa-item-foot"><span>点击定位段落</span>${icon('arrowRight', 12)}</div>
  </div>`;
}

function qaHtml() {
  const loading = W.qaLoading;
  const q = W.qa;
  const nextDisabled = !q || qaFilteredIssues().length === 0;
  const kicker = `<div class="assist-kicker"><span>提交前质检</span><span class="ak-right"><button type="button" class="text-btn qa-next-top" id="btn-qa-next" title="定位下一处问题" ${nextDisabled ? 'disabled' : ''}>下一处 ${icon('arrowRight', 12)}</button><button type="button" class="icon-btn tiny" id="btn-refresh-qa" title="重新质检" aria-label="重新质检" ${loading ? 'disabled' : ''}>${icon('refresh', 14, loading ? 'spin' : '')}</button></span></div>`;
  if (!q && loading) {
    return `${kicker}<div class="qa-skeleton"><div class="qa-sk-hero"></div><div class="sk-line w90"></div><div class="qa-sk-card"></div><div class="qa-sk-card short"></div></div>`;
  }
  if (!q) {
    return `${kicker}<div class="assist-error">${icon('alertTriangle', 18)}<p>${esc(W.qaError || '尚未生成质检结果')}</p><button type="button" class="btn btn-outline btn-sm" data-action="retry-qa">${icon('refresh', 14)} 重新质检</button></div>`;
  }
  const sum = q.summary || {};
  const st = q.status || { key: 'pass', label: '质检通过', sub: '' };
  const issues = q.issues || [];
  const showIssues = W.qaFilter === 'error' ? issues.filter((i) => i.severity === 'error')
    : (W.qaFilter === 'warn' ? issues.filter((i) => i.severity === 'warn') : issues);
  const heroIco = st.key === 'pass' ? 'checkCircle' : (st.key === 'attention' ? 'alertTriangle' : 'alertCircle');
  const cats = q.categories || [];
  const catTags = cats.map((c) => `<span class="qa-cat-tag sev-${c.severity}">${esc(c.label)} ${c.count}</span>`).join('');
  const filters = issues.length ? `<div class="qa-filters" role="group" aria-label="按严重程度筛选">${QA_FILTERS.map((f) => {
    const n = f.key === 'all' ? issues.length : issues.filter((i) => i.severity === f.key).length;
    return `<button type="button" class="qa-filter ${W.qaFilter === f.key ? 'active' : ''}" data-qa-filter="${f.key}">${f.label}<span>${n}</span></button>`;
  }).join('')}</div>` : '';
  let list;
  if (!issues.length) {
    list = `<div class="qa-empty">${icon('checkCircle', 26)}<strong>没有发现需要处理的问题</strong><p>同步状态、数字、术语与受保护片段均通过检查。</p></div>`;
  } else if (!showIssues.length) {
    list = `<div class="qa-empty subtle"><strong>这一筛选下没有问题</strong><p>切换到「全部」查看其他提醒。</p></div>`;
  } else {
    const current = W.qaCursor;
    list = showIssues.map((it, idx) => qaIssueHtml(it, idx).replace('class="qa-item ', idx === current ? 'class="qa-item is-current ' : 'class="qa-item ')).join('');
  }
  return `${kicker}
    <div class="qa-hero qa-${st.key}" role="status">
      <span class="qa-hero-ico">${icon(heroIco, 22)}</span>
      <div class="qa-hero-text"><strong>${esc(st.label)}</strong><span>${esc(st.sub || '')}</span></div>
    </div>
    <div class="qa-stats">
      <div class="qa-stat"><span>已检查</span><strong>${sum.segments_total ?? 0}<small> 段</small></strong></div>
      <div class="qa-stat"><span>文本对照</span><strong>${sum.pairs_checked ?? 0}<small> 对</small></strong></div>
      <div class="qa-stat"><span>阻断项</span><strong class="${sum.errors ? 'bad' : ''}">${sum.errors ?? 0}</strong></div>
      <div class="qa-stat"><span>提醒项</span><strong class="${sum.warnings ? 'warn' : ''}">${sum.warnings ?? 0}</strong></div>
    </div>
    ${loading ? `<div class="qa-refreshing">${icon('loader', 12, 'spin')} 正在刷新质检结果…</div>` : ''}
    ${W.qaError ? `<div class="inline-error">${icon('alertCircle', 14)} ${esc(W.qaError)}</div>` : ''}
    ${catTags ? `<div class="qa-cats">${catTags}</div>` : ''}
    ${filters}
    <div class="qa-list">${list}</div>
    <div class="assist-tip subtle">${icon('info', 14)}<span>${esc(q.note || '')}</span></div>`;
}

function checkHtml() {
  const sub = W.checkSubtab === 'style' ? 'style' : 'qa';
  const qn = W.qa ? (W.qa.summary?.issues || 0) : 0;
  const qaBadge = qn ? `<span class="cs-badge ${(W.qa.summary?.errors || 0) > 0 ? 'err' : 'warn'}">${qn}</span>` : '';
  return `<div class="check-subtabs" role="tablist" aria-label="检查类型">
      <button type="button" role="tab" data-check-sub="qa" class="${sub === 'qa' ? 'active' : ''}" aria-selected="${sub === 'qa'}">${icon('shield', 13)} 提交质检${qaBadge}</button>
      <button type="button" role="tab" data-check-sub="style" class="${sub === 'style' ? 'active' : ''}" aria-selected="${sub === 'style'}">${icon('target', 13)} AI 痕迹</button>
    </div>` + (sub === 'qa' ? qaHtml() : styleCheckHtml());
}

function updateQaTabBadge() {
  const el = document.getElementById('tab-badge-check');
  if (!el) return;
  const q = W && W.qa;
  const n = q ? (q.summary?.issues || 0) : 0;
  if (!n) {
    el.hidden = true;
    el.textContent = '';
    el.className = 'tab-badge';
    return;
  }
  el.hidden = false;
  el.textContent = n > 99 ? '99+' : String(n);
  el.className = 'tab-badge ' + ((q.summary?.errors || 0) > 0 ? 'err' : 'warn');
}

function qaJumpToIdx(idx) {
  if (!W) return;
  const list = qaFilteredIssues();
  if (!list.length) { toast('当前没有可定位的质检问题', 'info'); return; }
  const i = ((idx % list.length) + list.length) % list.length;
  W.qaCursor = i;
  const it = list[i];
  const side = it.category === 'term' && it.detail && (it.detail.missing_side === 'zh' || it.detail.missing_side === 'en') ? it.detail.missing_side : null;
  jumpToSegment(it.segment_id, { side, scroll: true });
  if (W.assistTab === 'check' && W.checkSubtab === 'qa') {
    W.dom.assistContent.querySelectorAll('.qa-item').forEach((el) => el.classList.toggle('is-current', Number(el.dataset.qaIndex) === i));
  }
}

function qaNextIssue() {
  if (!W || !W.qa) return;
  const list = qaFilteredIssues();
  if (!list.length) { toast('当前没有需要定位的质检问题', 'info'); return; }
  qaJumpToIdx(W.qaCursor < 0 ? 0 : W.qaCursor + 1);
}

async function loadQa({ silent = false, flush = true } = {}) {
  if (!W) return;
  const w = W;
  if (W.qaLoading) { W.qaQueued = true; return; }
  W.qaLoading = true;
  W.qaError = null;
  const active = W.assistTab === 'check' && W.checkSubtab === 'qa';
  if (active && !silent) renderAssist({ keepScroll: true });
  try {
    if (flush) {
      try { await flushAllSaves(); } catch { /* noop */ }
      if (W !== w || w.destroyed) return;
    }
    w.qaDirty = false;
    const data = await api(`/papers/${W.paperId}/qa`);
    if (W !== w || w.destroyed) return;
    w.qa = data;
  } catch (err) {
    if (W !== w || w.destroyed) return;
    w.qaDirty = true;
    w.qaError = err.message || '质检失败';
  } finally {
    if (W === w && !w.destroyed) {
      w.qaLoading = false;
      updateQaTabBadge();
      if (w.assistTab === 'check' && w.checkSubtab === 'qa') renderAssist({ keepScroll: true });
      if (w.qaQueued) {
        w.qaQueued = false;
        clearTimeout(w.qaBadgeTimer);
        w.qaBadgeTimer = setTimeout(() => { if (W && !W.destroyed) loadQa({ silent: true, flush: false }); }, 100);
      }
    }
  }
}

async function loadAnalysis({ silent = false } = {}) {
  if (!W) return;
  const w = W;
  const styleActive = () => W.assistTab === 'check' && W.checkSubtab === 'style';
  if (W.analysisLoading) { W.analysisQueued = true; return; }
  if (!W.analysisDirty && W.analysis) {
    if (styleActive() && !silent) renderAssist({ keepScroll: true });
    return;
  }
  W.analysisLoading = true;
  W.analysisError = null;
  W.analysisDirty = false;
  if (styleActive() && !silent) renderAssist({ keepScroll: true });
  else if (styleActive() && W.analysis) renderAssist({ keepScroll: true });
  try {
    const data = await api(`/papers/${W.paperId}/analysis`);
    if (W !== w || w.destroyed) return;
    w.analysis = data;
  } catch (err) {
    if (W !== w || w.destroyed) return;
    w.analysisDirty = true;
    w.analysisError = err.message || '体检失败';
  } finally {
    if (W === w && !w.destroyed) {
      w.analysisLoading = false;
      if (styleActive()) renderAssist({ keepScroll: true });
      if (w.analysisQueued) {
        w.analysisQueued = false;
        w.analysisDirty = true;
        clearTimeout(w.analysisTimer);
        w.analysisTimer = setTimeout(() => { if (W && W.assistTab === 'check' && W.checkSubtab === 'style' && !W.destroyed) loadAnalysis({ silent: true }); }, 100);
      }
    }
  }
}

function markAnalysisDirty() {
  if (!W) return;
  W.analysisDirty = true;
  W.qaDirty = true;
  clearTimeout(W.analysisTimer);
  clearTimeout(W.qaBadgeTimer);
  if (W.assistTab === 'check') {
    W.analysisTimer = setTimeout(() => {
      if (!W || W.destroyed || W.assistTab !== 'check') return;
      if (W.checkSubtab === 'qa') loadQa({ silent: true, flush: false });
      else loadAnalysis({ silent: true });
    }, 650);
  }
  // Keep the "检查" tab badge (and cached QA) reasonably fresh even while the
  // user is working in the editor or another panel. No UI re-render here.
  W.qaBadgeTimer = setTimeout(() => {
    if (!W || W.destroyed) return;
    if (W.assistTab === 'check' && W.checkSubtab === 'qa') return;
    loadQa({ silent: true, flush: false });
  }, 950);
}

// ---------------------------------------------------------------------------
// Terms tab
// ---------------------------------------------------------------------------

async function exportGlossaryCsv() {
  if (!W) return;
  const w = W;
  try {
    const res = await fetch(`/api/papers/${w.paperId}/glossary/export`);
    if (!res.ok) {
      let msg = `导出失败（HTTP ${res.status}）`;
      try { const d = await res.json(); if (d && d.error) msg = d.error; } catch { /* noop */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    if (W !== w || w.destroyed) return;
    const cd = res.headers.get('Content-Disposition') || '';
    let filename = '';
    const m = cd.match(/filename\*=UTF-8''([^;]+)/i);
    if (m) { try { filename = decodeURIComponent(m[1].replace(/^"|"$/g, '')); } catch { filename = ''; } }
    if (!filename) {
      const safe = (w.paper.title || 'paper').replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 60) || 'paper';
      filename = `${safe}_glossary.csv`;
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
    toast(`已导出 ${w.glossary.length} 条术语 · ${filename}`, 'success', { duration: 3600 });
  } catch (err) {
    if (W === w) toast(err.message || '导出术语失败', 'error');
  }
}

async function importGlossaryCsv(file) {
  if (!W || !file) return;
  const w = W;
  if (file.size > 1024 * 1024) { toast('术语文件超过 1 MB 限制，请拆分后再导入', 'warn'); return; }
  const fd = new FormData();
  fd.append('file', file);
  try {
    const res = await api(`/papers/${w.paperId}/glossary/import`, { method: 'POST', body: fd });
    if (W !== w || w.destroyed) return;
    w.glossary = res.glossary || w.glossary;
    w.termFormOpen = false;
    markAnalysisDirty();
    const bits = [];
    if (res.added) bits.push(`新增 ${res.added} 条`);
    if (res.updated) bits.push(`更新 ${res.updated} 条`);
    if (res.skipped) bits.push(`跳过 ${res.skipped} 行`);
    toast(bits.length ? `术语导入完成：${bits.join('，')}` : '术语导入完成，没有新增或变更', bits.length ? 'success' : 'info', { duration: 4600 });
    renderAssist({ keepScroll: true });
  } catch (err) {
    if (W === w) toast(err.message || '导入术语失败', 'error');
  }
}

function termsHtml() {
  const terms = W.glossary || [];
  const list = terms.length ? terms.map((t) => `
    <div class="term-item" data-term-id="${t.id}">
      <div class="term-main">
        <div class="term-en">${esc(t.en)}</div>
        <div class="term-zh"><span class="term-arrow">→</span>${esc(t.zh)}</div>
        ${t.note ? `<div class="term-note">${esc(t.note)}</div>` : ''}
      </div>
      <button type="button" class="icon-btn term-del" data-term-del="${t.id}" title="删除术语" aria-label="删除术语 ${esc(t.en)}">${icon('trash', 14)}</button>
    </div>`).join('') : `<div class="terms-empty">${icon('bookOpen', 22)}<p>还没有术语。添加关键术语后，翻译与改写会强制使用这里的固定译法。</p></div>`;
  return `<div class="assist-kicker"><span>本文术语表</span><span class="ak-loc">${terms.length} 条</span></div>
    <p class="pane-desc">翻译与改写会把这些英文—中文对应作为固定译法，帮助全文术语一致。修改同一英文条目会更新已有译名。</p>
    <div class="term-actions">
      <button type="button" class="btn btn-primary btn-sm" id="btn-term-toggle">${icon('plus', 15)} ${W.termFormOpen ? '收起表单' : '添加术语'}</button>
      <button type="button" class="btn btn-outline btn-sm" id="btn-extract-terms" ${W.extractBusy ? 'disabled' : ''}>${W.extractBusy ? `${icon('loader', 15, 'spin')} 扫描全文中…` : `${icon('sparkles', 15)} 从全文自动提取`}</button>
    </div>
    <div class="term-actions secondary">
      <button type="button" class="btn btn-ghost btn-sm" id="btn-term-import" title="从 CSV / TSV 导入（至少两列：英文、中文，可选备注；支持 UTF-8 / GB18030）">${icon('upload', 14)} 导入 CSV</button>
      <button type="button" class="btn btn-ghost btn-sm" id="btn-term-export" title="将当前术语表导出为 CSV（en, zh, note）" ${terms.length ? '' : 'disabled'}>${icon('download', 14)} 导出 CSV</button>
      <input type="file" id="term-import-file" accept=".csv,.tsv,.txt" hidden>
    </div>
    ${W.termFormOpen ? `<form class="term-form" id="term-form" autocomplete="off">
      <div class="form-grid two tight">
        <label class="field compact"><span>英文术语</span><input type="text" id="term-en" maxlength="100" placeholder="例如：evidence span" required></label>
        <label class="field compact"><span>中文译名</span><input type="text" id="term-zh" maxlength="100" placeholder="例如：证据片段" required></label>
      </div>
      <label class="field compact"><span>备注（可选）</span><input type="text" id="term-note" maxlength="200" placeholder="例如：保持单数；缩写 RAG 首次出现时注明"></label>
      <div class="form-error" id="term-error" hidden></div>
      <div class="term-form-foot"><button type="button" class="btn btn-ghost btn-sm" id="btn-term-cancel">取消</button><button type="submit" class="btn btn-primary btn-sm" id="btn-term-save">${icon('save', 14)} 保存术语</button></div>
    </form>` : ''}
    ${W.extractError ? `<div class="inline-error">${icon('alertCircle', 14)} ${esc(W.extractError)}</div>` : ''}
    <div class="term-list">${list}</div>
    <div class="assist-tip subtle">${icon('info', 14)}<span>新术语只影响之后的同步与改写，不会自动重写已有译文。提取操作会调用一次模型。</span></div>`;
}

async function addTerm(en, zh, note, btn) {
  if (W.termBusy) return;
  const w = W;
  W.termBusy = true;
  setButtonLoading(btn, true, '保存中…');
  try {
    const res = await api(`/papers/${W.paperId}/glossary`, { method: 'POST', body: { en, zh, note } });
    if (W !== w || w.destroyed) return;
    w.glossary = res.glossary || w.glossary;
    w.termFormOpen = false;
    markAnalysisDirty();
    toast('术语已保存，之后的翻译与改写会遵循', 'success');
    renderAssist({ keepScroll: true });
  } catch (err) {
    if (W !== w || w.destroyed) return;
    const box = document.getElementById('term-error');
    if (box) { box.hidden = false; box.innerHTML = `${icon('alertCircle', 14)} <span>${esc(err.message || '保存失败')}</span>`; }
    if (btn.isConnected) setButtonLoading(btn, false);
  } finally {
    if (W === w) w.termBusy = false;
  }
}

async function deleteTerm(id) {
  const w = W;
  try {
    const res = await api(`/glossary/${id}`, { method: 'DELETE' });
    if (W !== w || w.destroyed) return;
    w.glossary = res.glossary || [];
    markAnalysisDirty();
    toast('术语已删除', 'success');
    renderAssist({ keepScroll: true });
  } catch (err) {
    toast(err.message || '删除失败', 'error');
  }
}

async function extractTerms() {
  if (!W || W.extractBusy) return;
  const w = W;
  if (!isConfigured()) {
    toast('请先配置模型 API，再自动提取术语', 'warn');
    w.actions.openSettings(settingsCallback());
    return;
  }
  W.extractBusy = true;
  W.extractError = null;
  renderAssist({ keepScroll: true });
  try {
    const res = await api(`/papers/${W.paperId}/glossary/extract`, { method: 'POST' });
    if (W !== w || w.destroyed) return;
    w.extractBusy = false;
    w.glossary = res.glossary || w.glossary;
    markAnalysisDirty();
    const n = (res.added || []).length;
    toast(n ? `已从全文补充 ${n} 个术语` : '没有发现新的术语', n ? 'success' : 'info');
    renderAssist({ keepScroll: true });
  } catch (err) {
    if (W !== w || w.destroyed) return;
    w.extractBusy = false;
    w.extractError = err.message || '提取失败';
    toast(w.extractError, 'error');
    renderAssist({ keepScroll: true });
  }
}

// ---------------------------------------------------------------------------
// History tab
// ---------------------------------------------------------------------------

function effectiveRevScope() {
  const seg = activeSeg();
  if (W.revScope === 'segment' && seg && seg.kind !== 'locked') return 'segment';
  return 'all';
}

function intensityLabel(key) {
  return INTENSITY_LABEL[key] || '';
}

function revItemHtml(r, showLoc) {
  let actionLabel = ACTION_LABEL[r.action] || r.action;
  if (r.action === 'polish') actionLabel = r.meta?.label || '润色';
  const intens = r.action === 'humanize' && r.meta?.intensity ? ` · ${intensityLabel(r.meta.intensity)}` : '';
  let body;
  if (!r.prev && r.next) {
    const count = r.side === 'zh' ? `${countZhChars(r.next)} 字` : `${countEnWords(r.next)} 词`;
    body = `<div class="rev-summary generated">${icon('sparkles', 13)} 生成初版${r.side === 'zh' ? '中文译文' : '英文稿'} · ${count}</div>`;
  } else if (r.prev && !r.next) {
    body = `<div class="rev-summary cleared">${icon('minus', 13)} 清空${r.side === 'zh' ? '中文' : '英文'}内容</div>`;
  } else {
    const prev = r.prev || '', next = r.next || '';
    const lang = r.side === 'zh' ? 'zh' : 'en';
    const maxLen = Math.max(prev.length, next.length, 1);
    const minLen = Math.min(prev.length, next.length);
    const large = (prev.length + next.length > 170) || (minLen / maxLen < 0.78);
    if (large) {
      body = `<div class="rev-pair">
        <div class="rev-side prev lang-${lang}"><span class="rp-label">改前</span><div class="rp-text">${esc(prev)}</div></div>
        <div class="rev-side next lang-${lang}"><span class="rp-label">改后</span><div class="rp-text">${esc(next)}</div></div>
      </div>`;
    } else {
      body = `<div class="rev-diff lang-${lang}">${diffHtml(prev, next)}</div>`;
    }
  }
  const model = r.meta?.model && r.meta.model !== 'demo' ? r.meta.model : '';
  const metaBits = [model, intens ? `强度${intens.replace(' · ', '')}` : ''].filter(Boolean).map(esc).join(' · ');
  return `<article class="rev-item" data-rev-id="${r.id}">
    <div class="rev-top">
      <div class="rev-tags"><span class="tag-side side-${r.side}">${r.side === 'zh' ? '中文' : 'English'}</span><span class="tag-action act-${r.action}">${esc(actionLabel)}${esc(intens)}</span></div>
      <span class="rev-time" title="${esc(formatDateTime(r.created_at))}">${formatClock(r.created_at)}</span>
    </div>
    ${showLoc ? `<button type="button" class="rev-loc" data-rev-jump="${esc(r.segment_id)}" title="定位到该段落">¶ ${pad2(r.segment_seq)} · ${esc((r.segment_section || (r.segment_kind === 'title' ? '标题' : '正文')).slice(0, 22))} ${icon('chevronRight', 12)}</button>` : ''}
    ${body}
    <div class="rev-foot">
      <span class="rev-meta">${metaBits}</span>
      <button type="button" class="text-btn rev-restore" data-rev-restore="${r.id}" title="恢复该侧到这次修改前的内容">${icon('history', 13)} 恢复改前版本</button>
    </div>
  </article>`;
}

function historyHtml() {
  const scope = effectiveRevScope();
  const seg = activeSeg();
  const segDisabled = !seg || seg.kind === 'locked';
  let listHtml;
  if (W.revLoading && !W.revLoaded) {
    listHtml = `<div class="rev-loading"><div class="sk-line w80"></div><div class="sk-line w55"></div><div class="sk-line w90"></div><div class="sk-line w70"></div></div>`;
  } else if (W.revError && !W.revisions.length) {
    listHtml = `<div class="assist-error">${icon('alertTriangle', 18)}<p>${esc(W.revError)}</p><button type="button" class="btn btn-outline btn-sm" data-action="refresh-revs">${icon('refresh', 14)} 重试</button></div>`;
  } else if (!W.revisions.length) {
    listHtml = `<div class="rev-empty">${icon('history', 24)}<p>${scope === 'segment' ? '当前段落还没有修订记录。' : '还没有修订记录。'}<br>手动编辑、自动同步与已接受的改写都会留下可恢复的版本。</p></div>`;
  } else {
    listHtml = W.revisions.map((r) => revItemHtml(r, scope === 'all')).join('');
  }
  return `<div class="assist-kicker"><span>修订记录</span><span class="ak-loc">${W.revisions.length} 条${W.revLoading ? ` · <span class="refreshing">${icon('loader', 11, 'spin')} 刷新中</span>` : ''}</span></div>
    <button type="button" class="snapshot-entry" data-open-snapshots>
      ${icon('history', 18)} <span><b>整篇快照</b><small>对比改动、按段恢复或回滚全文</small></span>${icon('chevronRight',16)}
    </button>
    <div class="rev-toolbar">
      <div class="segmented small" id="rev-scope" role="group" aria-label="修订范围">
        <button type="button" data-rev-scope="segment" class="${scope === 'segment' ? 'active' : ''}" ${segDisabled ? 'disabled title="请选择一个可编辑段落"' : ''}>当前段落</button>
        <button type="button" data-rev-scope="all" class="${scope === 'all' ? 'active' : ''}">全文</button>
      </div>
      <button type="button" class="icon-btn" id="btn-refresh-revs" title="刷新修订记录" aria-label="刷新修订记录" ${W.revLoading ? 'disabled' : ''}>${icon('refresh', 15, W.revLoading ? 'spin' : '')}</button>
    </div>
    <p class="pane-desc">每次手动编辑、自动同步与已接受的改写都会留下版本。恢复会把该侧还原为改动前内容，并自动同步另一侧。</p>
    ${W.revError ? `<div class="inline-error">${icon('alertCircle', 14)} ${esc(W.revError)}</div>` : ''}
    <div class="rev-list">${listHtml}</div>`;
}

async function loadRevisions({ silent = false } = {}) {
  if (!W) return;
  const w = W;
  const seq = ++W.revRequestSeq;
  const scope = effectiveRevScope();
  const seg = activeSeg();
  W.revLoading = true;
  W.revError = null;
  if (W.assistTab === 'history' && !silent) renderAssist({ keepScroll: true });
  try {
    const qs = new URLSearchParams({ limit: '40' });
    if (scope === 'segment' && seg) qs.set('segment_id', seg.id);
    const res = await api(`/papers/${W.paperId}/revisions?${qs.toString()}`);
    if (W !== w || w.destroyed || seq !== w.revRequestSeq) return;
    w.revisions = res.revisions || [];
    w.revLoaded = true;
    w.revLoading = false;
    w.revError = null;
  } catch (err) {
    if (W !== w || w.destroyed || seq !== w.revRequestSeq) return;
    w.revLoading = false;
    w.revError = err.message || '加载修订记录失败';
  }
  if (W === w && w.assistTab === 'history') renderAssist({ keepScroll: true });
}

function scheduleRevisionsRefresh() {
  if (!W || W.assistTab !== 'history') return;
  clearTimeout(W.revTimer);
  W.revTimer = setTimeout(() => {
    if (W && W.assistTab === 'history' && !W.destroyed) loadRevisions({ silent: true });
  }, 320);
}

async function restoreRevision(revId, btn) {
  if (!W) return;
  const w = W;
  const rev = W.revisions.find((r) => r.id === revId);
  if (!rev) return;
  const sideLabel = rev.side === 'zh' ? '中文' : '英文';
  const ok = await confirmDialog({
    title: '恢复这个历史版本？',
    message: `将把该段落的${sideLabel}内容恢复到这次修改之前，并自动同步另一侧${rev.prev ? '' : '（原版本为空，仅清空该侧，不会删除另一侧）'}。当前内容会作为一条新的修订记录保留，可再次恢复。`,
    confirmText: '恢复此版本',
  });
  if (!ok || W !== w || w.destroyed) return;
  const saved = await flushSegmentSaves(rev.segment_id);
  if (W !== w || w.destroyed) return;
  if (!saved) { toast('修改尚未保存成功，请稍后重试', 'error'); return; }
  setButtonLoading(btn, true, '恢复中…');
  try {
    const res = await api(`/revisions/${rev.id}/restore`, { method: 'POST' });
    if (W !== w || w.destroyed) return;
    const local = localOf(rev.segment_id);
    local.error = null;
    applyServerSegment(res.segment);
    toast(`已恢复${sideLabel}的历史版本${res.scheduled ? '，正在同步另一侧…' : ''}`, 'success');
    markAnalysisDirty();
    await loadRevisions({ silent: true });
    if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
  } catch (err) {
    if (W === w) toast(err.message || '恢复失败', 'error');
    if (btn.isConnected) setButtonLoading(btn, false);
  }
}

// ---------------------------------------------------------------------------
// Rendering the assistant panel
// ---------------------------------------------------------------------------

function renderAssist({ keepScroll = false, scrollTop = null } = {}) {
  if (!W || !W.dom.assistContent) return;
  const pane = W.dom.assistPane;
  const scroller = W.dom.assistScroll;
  const tab = W.assistTab;
  if (keepScroll) W.tabScroll[tab] = scroller.scrollTop;
  pane.querySelectorAll('.assist-tab').forEach((b) => {
    const on = b.dataset.tab === tab;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  let html = '';
  if (tab === 'polish') html = polishHtml();
  else if (tab === 'check') html = checkHtml();
  else if (tab === 'terms') html = termsHtml();
  else html = historyHtml();
  W.dom.assistContent.innerHTML = html;
  const y = scrollTop != null ? scrollTop : (W.tabScroll[tab] || 0);
  requestAnimationFrame(() => { scroller.scrollTop = y; });
}

function switchAssistTab(tab) {
  if (!W || !['polish', 'check', 'terms', 'history'].includes(tab)) return;
  if (W.assistTab === tab) { closeAssistDrawerIfDesktop(); return; }
  W.assistTab = tab;
  W.tabScroll[tab] = 0;
  if (tab === 'polish') renderAssist();
  else if (tab === 'check') {
    renderAssist();
    if (W.checkSubtab === 'qa') {
      if (!W.qa || W.qaDirty) loadQa({ silent: !!W.qa, flush: true });
    } else if (!W.analysis || W.analysisDirty) {
      loadAnalysis({ silent: !!W.analysis });
    }
  }
  else if (tab === 'terms') renderAssist();
  else if (tab === 'history') { renderAssist(); loadRevisions(); }
}

function closeAssistDrawerIfDesktop() { /* no-op for desktop */ }

// ---------------------------------------------------------------------------
// Explicit sync / batch jobs
// ---------------------------------------------------------------------------

async function handleSyncClick(segId) {
  if (!W) return;
  const w = W;
  const seg = W.byId.get(segId);
  if (!seg || seg.kind === 'locked') return;
  const local = localOf(segId);
  const info = getSyncInfo(seg);
  if (info.state === 'busy') return;
  if (!isConfigured()) {
    toast('请先配置模型 API，才能同步译文', 'warn');
    w.actions.openSettings(settingsCallback());
    return;
  }
  const saved = await flushSegmentSaves(segId);
  if (W !== w || w.destroyed) return;
  if (!saved) { toast('修改尚未保存成功，请稍后重试', 'error'); return; }
  const fresh = w.byId.get(segId);
  if (!fresh) return;
  if (fresh.sync_state === 'synced') {
    toast('这一段落已经同步', 'info');
    return;
  }
  try {
    await api(`/segments/${segId}/sync`, { method: 'POST', body: {} });
  } catch (err) {
    if (W !== w || w.destroyed) return;
    toast(err.message || '无法开始同步', 'error');
    if (err.code === 'not_configured') w.actions.openSettings(settingsCallback());
  }
}

async function startBatchTranslation() {
  if (!W) return;
  const w = W;
  if (W.job && W.job.status === 'running') return;
  if (!isConfigured()) {
    toast('请先配置模型 API，再翻译全文', 'warn');
    w.actions.openSettings(settingsCallback());
    return;
  }
  const saved = await flushAllSaves();
  if (W !== w || w.destroyed) return;
  if (!saved) { toast('仍有修改未保存成功，请检查网络后重试', 'error'); return; }
  try {
    const res = await api(`/papers/${W.paperId}/translate`, { method: 'POST', body: {} });
    if (W !== w || w.destroyed) return;
    if (res.job) {
      w.job = res.job;
      renderBatchUI();
    } else {
      toast(res.message || '全部段落已同步，无需翻译', 'info');
      renderBatchUI();
    }
  } catch (err) {
    if (W !== w || w.destroyed) return;
    if (err.code === 'not_configured') {
      toast(err.message || '请先配置模型 API', 'warn');
      w.actions.openSettings(settingsCallback());
    } else toast(err.message || '无法开始全文翻译', 'error');
  }
}

async function cancelJob() {
  if (!W || !W.job || W.job.status !== 'running') return;
  const w = W;
  const jobId = W.job.id;
  W.job = { ...W.job, cancelRequestedLocal: true };
  renderBatchUI();
  try {
    const res = await api(`/jobs/${jobId}/cancel`, { method: 'POST' });
    if (W !== w || w.destroyed) return;
    if (W.job && W.job.id === jobId && W.job.status === 'running' && res.job) {
      W.job = { ...W.job, ...res.job, cancelRequestedLocal: true };
      renderBatchUI();
    }
  } catch (err) {
    if (W === w) toast(err.message || '取消任务失败', 'error');
  }
}

function handleJobEvent(job) {
  if (!W || !job) return;
  const prev = W.job && W.job.id === job.id ? W.job : null;
  if (job.status === 'running') {
    W.job = { ...job, cancelRequestedLocal: !!(prev && prev.cancelRequestedLocal) };
    renderBatchUI();
  } else {
    const flag = prev ? !!prev.cancelRequestedLocal : false;
    W.job = { ...job, cancelRequestedLocal: flag };
    renderBatchUI();
    finalizeJob(job);
  }
}

async function finalizeJob(job) {
  if (!W || W.endedJobs.has(job.id)) return;
  W.endedJobs.add(job.id);
  const w = W;
  await sleep(140);
  if (W !== w || w.destroyed) return;
  await reconcile();
  if (W !== w || w.destroyed) return;
  const stats = computeLocalStats();
  if (job.status === 'cancelled') {
    toast('已取消全文翻译；未完成的段落保留为待同步', 'info');
  } else {
    const failed = job.failed || 0;
    const leftover = stats.actionable;
    if (failed === 0 && leftover === 0) toast(`全文翻译完成：${job.total} 段已全部同步`, 'success');
    else toast(`全文翻译结束：${job.total - failed}/${job.total} 段完成${failed ? `，${failed} 段失败` : ''}${leftover ? `，${leftover} 段仍待处理` : ''}`, 'warn', { duration: 5600 });
  }
  if (W.job && W.job.id === job.id) {
    clearTimeout(W.jobClearTimer);
    W.jobClearTimer = setTimeout(() => {
      if (W && W.job && W.job.id === job.id) { W.job = null; renderBatchUI(); }
    }, 500);
  }
}

// ---------------------------------------------------------------------------
// SSE & reconciliation
// ---------------------------------------------------------------------------

function onOtherRestore() {
  if (!W || W.destroyed || W.restoring || W.stale) return;
  W.stale = true;
  const editing = [...W.local.values()].some(l =>
    l.dirty.en || l.dirty.zh || l.saving.en || l.saving.zh || l.composing);
  if (!editing && !modalIsOpen() && !W.termFormOpen && !W.customDraft) {
    window.location.reload();
    return;
  }
  document.querySelectorAll('.ws-shell textarea, .modal textarea, .modal input[type=text]').forEach(el => { el.readOnly = true; });
  document.querySelectorAll('.modal button:not([data-close])').forEach(el => { el.disabled = true; });
  W.dom.root.querySelectorAll('[contenteditable=true]').forEach(el => { el.contentEditable = 'false'; });
  W.dom.root.querySelectorAll('button').forEach(el => { el.disabled = true; });
  updateSaveIndicator();
  renderBanners();
  toast('其他窗口已回滚全文。此页已暂停保存，请复制未保存的内容后刷新。', 'warn', { duration: 30000 });
}

function handleIncomingEvent(ev) {
  if (!W || W.destroyed || W.stale || !ev) return;
  if (ev.type === 'paper_restored') {
    if (ev.restore_id !== W.restoreId) onOtherRestore();
    return;
  }
  if (ev.type === 'note') {
    const seg = W.byId.get(ev.segment_id);
    if (!seg || (seg.meta?.note_version || 0) >= ev.version) return;
    seg.meta = { ...seg.meta, review_note: ev.note, note_version: ev.version };
    updateRowExtra(seg);
    refreshOutline();
  } else if (ev.type === 'segment' && ev.segment) {
    applyServerSegment(ev.segment);
  } else if (ev.type === 'seq_shift' && Array.isArray(ev.updates)) {
    applySeqUpdates(ev.updates, { rerender: true });
  } else if (ev.type === 'segment_progress') {
    W.progress.set(ev.id, { target: ev.target, chars: ev.chars });
    const seg = W.byId.get(ev.id);
    if (seg && seg.sync_state === 'translating') {
      updateRowBadge(seg);
      if (W.activeId === ev.id && W.assistTab === 'polish') updatePolishLive(seg);
    }
  } else if (ev.type === 'job' && ev.job) {
    handleJobEvent(ev.job);
  }
}

function connectSSE() {
  if (!W || W.destroyed) return;
  try {
    const es = new EventSource(`/api/papers/${W.paperId}/events`);
    W.sse = es;
    es.onopen = () => {
      if (W && W.sseHadError) {
        W.sseHadError = false;
        reconcile();
      }
    };
    es.onerror = () => { if (W) W.sseHadError = true; };
    es.onmessage = (e) => {
      try {
        const ev = JSON.parse(e.data);
        handleIncomingEvent(ev);
      } catch (err) { console.error('[PaperWeave SSE]', err); }
    };
  } catch (err) {
    W.sseHadError = true;
  }
}

async function reconcile() {
  if (!W) return;
  const w = W;
  try {
    const res = await api(`/papers/${W.paperId}`);
    if (W !== w || w.destroyed) return;
    if (w.stale || w.restoring) return;
    if ((res.paper.restore_id || '') !== w.restoreId) { onOtherRestore(); return; }
    w.paper = { ...w.paper, ...res.paper };
    for (const s of res.segments || []) applyServerSegment(s, { bulk: true });
    if (Array.isArray(res.glossary)) {
      const changed = JSON.stringify(w.glossary) !== JSON.stringify(res.glossary);
      w.glossary = res.glossary;
      if (changed && w.assistTab === 'terms') renderAssist({ keepScroll: true });
    }
    if (res.job) {
      if (!w.job || w.job.id !== res.job.id) w.job = res.job;
    } else if (w.job && w.job.status === 'running') {
      w.job = null;
    }
    updatePaperMetaUI();
    updateSyncHint();
    refreshTopbar();
    refreshOutline();
    renderBanners();
    const seg = activeSeg();
    if (seg && W.assistTab === 'polish') {
      const ae = document.activeElement;
      if (!W.dom.assistPane.contains(ae)) renderAssist({ keepScroll: true });
      else updatePolishLive(seg);
    }
    markAnalysisDirty();
    if (W.assistTab === 'history') scheduleRevisionsRefresh();
  } catch (err) { /* transient; SSE reconnect or next action will retry */ }
}

// ---------------------------------------------------------------------------
// Adding a paragraph
// ---------------------------------------------------------------------------

async function addParagraph(afterSeq = null) {
  if (!W) return;
  const w = W;
  const insertAfter = Number.isInteger(afterSeq) ? afterSeq : null;
  try {
    const body = insertAfter == null ? {} : { after_seq: insertAfter };
    const res = await api(`/papers/${w.paperId}/segments`, { method: 'POST', body });
    if (W !== w || w.destroyed) return;
    if (Array.isArray(res.seq_updates) && res.seq_updates.length) {
      applySeqUpdates(res.seq_updates, { rerender: true });
    }
    applyServerSegment(res.segment);
    const seg = w.byId.get(res.segment.id);
    if (seg) {
      jumpToSegment(seg.id, { side: 'zh', scroll: true });
      const ta = sideInput(seg.id, 'zh');
      if (ta) setTimeout(() => ta.focus({ preventScroll: true }), 260);
    }
    toast(insertAfter == null ? '已添加空白段落，可直接在任一侧输入' : '已在此段后插入空白段落，可直接在任一侧输入', 'success', { duration: 2600 });
  } catch (err) {
    if (W === w) toast(err.message || '添加段落失败', 'error');
  }
}

function addParagraphAfterActive() {
  if (!W) return;
  const seg = activeSeg();
  if (!seg) { toast('请先选择要插入位置的段落', 'info'); return; }
  if (seg.kind === 'locked') { toast('锁定内容后不能插入段落，请选择正文或标题段落后重试', 'info'); return; }
  addParagraph(Number(seg.seq));
}

// ---------------------------------------------------------------------------
// Shortcuts modal
// ---------------------------------------------------------------------------

function showShortcuts() {
  const html = `<div class="modal-head">
      <div><div class="eyebrow eyebrow-teal">CHEAT SHEET</div><h2>快捷键与使用提示</h2><p>所有修改都会自动保存；同步状态显示在每个段落中央的圆形徽标上。</p></div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x', 20)}</button>
    </div>
    <div class="modal-body shortcuts-body">
      <div class="shortcut-row"><span>切换专注模式</span><kbd>F8</kbd><em>收起两侧面板，按 Esc 恢复</em></div>
      <div class="shortcut-row"><span>搜索双语全文</span><kbd>Ctrl / ⌘</kbd> + <kbd>K</kbd></div>
      <div class="shortcut-row"><span>立即同步当前段落</span><kbd>Ctrl</kbd><span class="kbd-plus">/</span><kbd>⌘</kbd><span class="kbd-plus">+</span><kbd>Enter</kbd><em>在任一编辑框内按下，跳过防抖等待</em></div>
      <div class="shortcut-row"><span>立即保存到本地</span><kbd>Ctrl</kbd><span class="kbd-plus">/</span><kbd>⌘</kbd><span class="kbd-plus">+</span><kbd>S</kbd><em>平时无需手动保存</em></div>
      <div class="shortcut-row"><span>关闭弹窗 / 收起菜单</span><kbd>Esc</kbd></div>
      <div class="shortcut-row"><span>审阅段落改写</span><span class="shortcut-text">在「精修」中选择语言和强度，预览差异后决定是否接受</span></div>
      <div class="shortcut-row"><span>定位论文问题</span><span class="shortcut-text">左侧结构大纲按章节跳转；「体检」页列出优先复核段落；「修订」页可恢复任意历史版本</span></div>
      <div class="shortcut-row"><span>直接改英文</span><span class="shortcut-text">点击左侧英文编辑框直接修改；停止输入后中文会自动重译，方向自动翻转</span></div>
      <div class="shortcut-note">${icon('shield', 15)} 提示：切换系统输入法时，中文输入法组合输入期间不会触发保存或翻译，选词结束后才开始计时。</div>
    </div>
    <div class="modal-foot"><button class="btn btn-primary" data-close>知道了</button></div>`;
  openModal(html, { className: 'shortcuts-modal' });
}

// ---------------------------------------------------------------------------
// Shell HTML
// ---------------------------------------------------------------------------

function outlineHeadHtml() {
  const p = W.paper;
  const fm = p.is_demo ? { label: '示例论文', cls: 'blank' } : FORMAT_META[p.source_format] || FORMAT_META.blank;
  const metaParts = [];
  if ((p.authors || '').trim()) metaParts.push(p.authors.trim());
  if ((p.venue || '').trim()) metaParts.push(p.venue.trim());
  return `<div class="oh-top">
      <span class="fmt-badge fmt-${fm.cls}" id="oh-format">${icon('fileText', 13)} ${esc(fm.label)}</span>

      <span class="oh-source" id="oh-source" title="${esc(p.source_filename || '')}">${esc(p.source_filename || '')}</span>
    </div>
    <h1 class="outline-title" id="outline-title">${esc(prettyTitle(p.title) || '未命名论文')}</h1>
    <div class="outline-meta" id="outline-meta">${metaParts.length ? esc(metaParts.join(' · ')) : '未填写作者与期刊'}</div>`;
}

function shellHtml() {
  const view = W.view || 'both';
  const sm = STATUS_META[W.paper.status] || STATUS_META.draft;
  return `<div class="ws-shell" data-view="${view}">
    <header class="ws-topbar">
      <div class="ws-top-left">
        <button type="button" class="icon-btn ws-back" id="btn-back" title="返回论文库" aria-label="返回论文库">${icon('arrowLeft', 19)}</button>
        <span class="ws-brand-mini" aria-hidden="true">${brandMark(30)}</span>
        <span class="ws-divider"></span>
        <button class="icon-btn" id="btn-outline" title="显示大纲和批注" aria-label="显示大纲和批注">${icon('outline',18)}</button>
        <div class="ws-title-wrap">
          <div class="ws-title-row">
            <span class="ws-title" id="ws-title">${esc(prettyTitle(W.paper.title) || '未命名论文')}</span>
            <span class="status-pill st-${sm.cls}" id="ws-status-pill"><span class="sp-dot"></span>${esc(sm.label)}</span>
          </div>
          <div class="ws-sub">
            <span class="save-ind saved" id="save-indicator"></span>
            <span class="sub-sep">·</span>
            <span class="sync-hint" id="sync-hint"></span>
          </div>
        </div>
      </div>
      <div class="ws-top-center">
        <div class="segmented view-toggle" id="view-toggle" role="group" aria-label="编辑视图">
          <button type="button" data-view="both" class="${view === 'both' ? 'active' : ''}" title="双语对照">${icon('panel', 14)} 双语对照</button>
          <button type="button" data-view="zh" class="${view === 'zh' ? 'active' : ''}" title="仅看中文稿">中文</button>
          <button type="button" data-view="en" class="${view === 'en' ? 'active' : ''}" title="仅看英文稿">English</button>
        </div>
      </div>
      <div class="ws-top-right">
        <div id="batch-pill" class="batch-pill"></div>
        <button type="button" class="btn btn-primary btn-sm" id="btn-translate"></button>
        <button class="icon-btn" id="btn-focus" title="专注模式 (F8)" aria-label="专注模式" aria-pressed="false">${icon('expand',18)}</button>
        <button type="button" class="btn btn-primary btn-sm" id="btn-export">${icon('download', 15)} 导出</button>
        <button type="button" class="icon-btn" id="btn-settings" title="模型与同步设置" aria-label="模型与同步设置">${icon('settings', 18)}</button>
        <button type="button" class="icon-btn" id="btn-more" title="更多" aria-label="更多" aria-haspopup="menu">${icon('more', 18)}</button>
        <div class="top-menu" id="top-menu" role="menu" hidden>
          <div class="top-menu-label">编辑视图</div>
          <div class="top-menu-view" role="group" aria-label="编辑视图">
            <button type="button" data-top-action="view-both" title="双语对照">${icon('panel', 13)} 双语</button>
            <button type="button" data-top-action="view-zh" title="仅看中文稿">中文</button>
            <button type="button" data-top-action="view-en" title="仅看英文稿">English</button>
          </div>
          <div class="menu-sep"></div>
          <div class="font-tools"><span>正文字号</span>
            <button data-size="-1" aria-label="缩小正文">A−</button>
            <button data-size="0" title="恢复默认字号" id="text-scale">100%</button>
            <button data-size="1" aria-label="放大正文">A+</button>
          </div><div class="menu-sep"></div>
          <button type="button" data-top-action="note" role="menuitem">${icon('message',15)} 批注当前段落</button>
          <button type="button" data-top-action="info"  role="menuitem">${icon('edit', 15)} 论文信息与写作偏好</button>
          <button type="button" data-top-action="add" role="menuitem">${icon('plus', 15)} 在文末添加段落</button>
          <button type="button" data-top-action="snapshots" role="menuitem">${icon('history', 15)} 整篇快照</button>
          <button type="button" data-top-action="export" role="menuitem">${icon('download', 15)} 导出论文</button>
          <button class="mobile-settings" type="button" data-top-action="settings" role="menuitem">${icon('settings', 15)} 模型与同步设置</button>
          <button type="button" data-top-action="shortcuts"  role="menuitem">${icon('help', 15)} 快捷键与使用提示</button>
          <div class="menu-sep"></div>
          <button type="button" data-top-action="delete" role="menuitem" class="danger">${icon('trash', 15)} 删除这篇论文</button>
        </div>
      </div>
    </header>
    <div id="ws-banners" class="ws-banners" hidden></div>
    <div class="ws-body">
      <aside class="outline-pane" id="outline-pane">
        <div class="outline-head" id="outline-head">${outlineHeadHtml()}</div>
        <div class="outline-progress">
          <div class="op-row"><span>双语同步</span><strong id="op-fraction">0 / 0 段</strong></div>
          <div class="op-bar"><span id="op-fill" style="width:0%"></span></div>
          <div class="op-sub"><span id="op-pending"></span><span id="op-percent"></span></div>
        </div>
        <div class="outline-search">
          <span class="os-ico" aria-hidden="true">${icon('search', 14)}</span>
          <input type="text" id="doc-search-input" placeholder="搜索中英文全文" autocomplete="off" spellcheck="false" aria-label="搜索全文" maxlength="120">
          <button type="button" class="os-clear" id="doc-search-clear" title="清除搜索" aria-label="清除搜索" hidden>${icon('x', 12)}</button>
        </div>
        <div class="outline-switch" role="group" aria-label="段落导航">
          <button data-outline-tab="outline" aria-pressed="true">${icon('list',15)} 大纲</button>
          <button data-outline-tab="notes" aria-pressed="false">${icon('message',15)} 批注 <span id="note-count">0</span></button>
        </div>
        <div class="outline-kicker"><span id="outline-kicker-label">结构大纲</span><span class="ok-hint" id="outline-kicker-hint">点击定位</span></div>
        <nav class="outline-list" id="outline-list" aria-label="论文结构大纲"></nav>
        <div class="outline-foot">
          <div class="of-counts"><span><b id="of-words">0</b> 英文词</span><span><b id="of-chars">0</b> 中文字</span><span><b id="of-issues">0</b> 待处理</span></div>
          <button type="button" class="outline-info-btn" id="btn-paper-info">${icon('edit', 14)} 论文信息与写作偏好</button>
        </div>
      </aside>
      <div class="outline-backdrop"></div>
      <main class="editor-pane">
        <div class="editor-scroll" id="editor-scroll" data-view="${view}">
          <div class="col-headers" id="col-headers">
            <div class="col-headers-grid">
              <div class="col-head col-head-en">
                <div class="ch-main"><span class="ch-lang">EN</span><span class="ch-title">英文稿</span></div>
                <span class="ch-meta"><b id="ch-words">0</b> words</span>
              </div>
              <div class="col-head-rail">${icon('swap',17)}</div>
              <div class="col-head col-head-zh">
                <div class="ch-main"><span class="ch-lang zh">中</span><span class="ch-title">中文稿</span></div>
                <span class="ch-meta"><b id="ch-chars">0</b> 字</span>
              </div>
            </div>
          </div>
          <div class="segments-sheet"><div class="segments" id="segments"></div></div>
          <div class="editor-tail">
            <button type="button" class="add-seg-btn" id="btn-add-seg">${icon('plus', 15)} 在文末追加段落</button>
            <span class="tail-note">新段落会追加到全文末尾；输入任一侧后另一侧自动同步</span>
          </div>
        </div>
        <button type="button" class="assist-fab" id="btn-open-assist" title="打开精修面板" aria-label="打开精修面板">${icon('sparkles', 16)} 精修</button>
      </main>
      <aside class="assist-pane" id="assist-pane" aria-label="精修面板">
        <div class="assist-head">
          <div class="assist-tabs" role="tablist">
            <button type="button" class="assist-tab active" data-tab="polish" role="tab">${icon('sparkles', 14)} 精修</button>
            <button type="button" class="assist-tab" data-tab="check" role="tab">${icon('target', 14)} 检查<span class="tab-badge" id="tab-badge-check" hidden></span></button>
            <button type="button" class="assist-tab" data-tab="terms" role="tab">${icon('bookOpen', 14)} 术语</button>
            <button type="button" class="assist-tab" data-tab="history" role="tab">${icon('history', 14)} 修订</button>
          </div>
          <button type="button" class="icon-btn assist-close-btn" id="btn-close-assist" title="收起面板" aria-label="收起面板">${icon('x', 18)}</button>
        </div>
        <div class="assist-scroll" id="assist-scroll"><div id="assist-content"></div></div>
      </aside>
      <div class="assist-backdrop" id="assist-backdrop"></div>
    </div>
  </div>`;
}

// ---------------------------------------------------------------------------
// Event binding
// ---------------------------------------------------------------------------

function updateTopMenuState() {
  if (!W) return;
  const menu = W.dom && W.dom.topMenu;
  if (!menu) return;
  menu.querySelectorAll('[data-top-action^="view-"]').forEach((b) => {
    const on = b.dataset.topAction === 'view-' + W.view;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

async function openSnapshotFlow() {
  const w = W;
  if (!w || w.stale || w.restoring) return;
  if (!await flushAllSaves()) {
    toast('还有内容尚未保存，请保存后再打开快照。', 'warn');
    return;
  }
  if (W === w && !w.destroyed) openSnapshots(w);
}

async function openExportFlow() {
  closeTopMenu();
  if (!W) return;
  const w = W;
  if (!await flushAllSaves()) {
    toast('仍有修改没有保存，请确认本地服务可用后再导出', 'error');
    return;
  }
  if (W !== w || w.destroyed) return;
  let qaSnapshot = w.qa;
  try {
    // Refresh QA right before export so the reminder in the export dialog is current.
    qaSnapshot = await api(`/papers/${w.paperId}/qa`);
    if (W !== w || w.destroyed) return;
    w.qa = qaSnapshot;
    w.qaDirty = false;
    updateQaTabBadge();
    if (w.assistTab === 'check' && w.checkSubtab === 'qa') renderAssist({ keepScroll: true });
  } catch { /* export is still allowed if QA cannot be computed */ }
  if (W !== w || w.destroyed) return;
  if (modalIsOpen()) return;
  w.actions.openExport(w.paper, w.segments, qaSnapshot, (panel) => {
    if (W !== w || w.destroyed) return;
    if (panel === 'notes') {
      if (w.dom.root.classList.contains('is-focused')) toggleFocus();
      closeAssistDrawer();
      w.dom.root.querySelector('[data-outline-tab="notes"]').click();
      if (window.innerWidth <= 900) w.dom.root.classList.add('outline-open');
      return;
    }
    W.assistTab = 'check';
    W.checkSubtab = 'qa';
    W.tabScroll.check = 0;
    W.qaCursor = -1;
    if (qaSnapshot) { W.qa = qaSnapshot; W.qaDirty = false; updateQaTabBadge(); }
    renderAssist();
    openAssistDrawer();
  });
}

// Anchor the visible passage when reflowing the entire document.
function reflow(change) {
  const scroller = W.dom.editorScroll;
  const at = scroller.getBoundingClientRect().top + W.dom.colHeaders.offsetHeight + 22;
  const anchor = [...W.dom.segmentsEl.children].find((el) => el.getBoundingClientRect().bottom > at);
  const top = anchor?.getBoundingClientRect().top;
  change();
  autoGrowAll();
  if (anchor) scroller.scrollTop += anchor.getBoundingClientRect().top - top;
}

function toggleFocus() {
  const { root } = W.dom;
  root.classList.remove('outline-open', 'assist-open');
  reflow(() => {
    const on = root.classList.toggle('is-focused');
    const btn = root.querySelector('#btn-focus');
    btn.setAttribute('aria-pressed', on);
    btn.title = on ? '退出专注模式 (Esc)' : '专注模式 (F8)';
    btn.innerHTML = icon(on ? 'shrink' : 'expand', 18);
  });
}

function changeTextSize(scale) {
  W.scale = Math.max(80, Math.min(140, scale));
  W.dom.root.style.setProperty('--text-scale', W.scale / 100);
  document.getElementById('text-scale').textContent = W.scale + '%';
  W.dom.root.querySelector('[data-size="-1"]').disabled = W.scale <= 80;
  W.dom.root.querySelector('[data-size="1"]').disabled = W.scale >= 140;
}

function openNote(id) {
  const w = W;
  const seg = id === 'active' ? activeSeg() : w.byId.get(id);
  if (!seg) { toast('请先选中段落', 'info'); return; }
  editNote(seg, locLabel(seg), (ev) => {
    if (W === w && !w.destroyed) handleIncomingEvent(ev);
  });
}

function bindEvents() {
  const d = W.dom;
  const root = d.root;
  const $ = (sel) => root.querySelector(sel);

  const closeOutline = () => root.classList.remove('outline-open');
  const showOutline = () => {
    if (root.classList.contains('is-focused')) toggleFocus();
    closeAssistDrawer();
    if (window.innerWidth <= 900) root.classList.add('outline-open');
  };
  $('#btn-focus').addEventListener('click', toggleFocus);
  $('#btn-outline').addEventListener('click', () => {
    if (root.classList.contains('outline-open')) closeOutline(); else showOutline();
  });
  $('.outline-backdrop').addEventListener('click', closeOutline);
  d.outlineList.addEventListener('click', (e) => {
    if (e.target.closest('.outline-result, .outline-item, [data-note-jump]')) closeOutline();
  });
  root.addEventListener('click', (e) => {
    const tab = e.target.closest('[data-outline-tab]');
    if (tab) {
      W.noteList = tab.dataset.outlineTab === 'notes';
      searchInput.value = W.searchQuery = '';
      searchClear.hidden = true;
      root.querySelectorAll('[data-outline-tab]').forEach((b) => b.setAttribute('aria-pressed', b === tab));
      refreshOutline();
    }
    const edit = e.target.closest('[data-edit-note]');
    if (edit) openNote(edit.dataset.editNote);
    const jump = e.target.closest('[data-note-jump]');
    if (jump) jumpToSegment(jump.dataset.noteJump);
    const size = e.target.closest('[data-size]');
    if (size) {
      const delta = Number(size.dataset.size) * 10;
      reflow(() => changeTextSize(delta ? W.scale + delta : 100));
      writePref('text-scale', W.scale);
    }
  });
  W.shortcuts = (e) => {
    if (e.isComposing || modalIsOpen() || e.defaultPrevented) return;
    if (e.key === 'F8') { e.preventDefault(); toggleFocus(); }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      showOutline();
      searchInput.focus();
      searchInput.select();
    }
    if (e.key === 'Escape') {
      if (!d.topMenu.hidden) closeTopMenu();
      else if (root.classList.contains('is-focused')) toggleFocus();
      else { closeAssistDrawer(); closeOutline(); }
    }
  };
  window.addEventListener('keydown', W.shortcuts);

  // --- top bar ---
  $('#btn-back').addEventListener('click', async () => {
    if (!await flushAllSaves()) {
      toast('仍有修改没有保存，请确认本地服务可用后再返回', 'error');
      return;
    }
    W.actions.backToLibrary();
  });
  d.root.querySelector('#view-toggle').addEventListener('click', (e) => {
    const b = e.target.closest('[data-view]');
    if (b) setView(b.dataset.view);
  });
  d.translateBtn.addEventListener('click', startBatchTranslation);
  $('#btn-export').addEventListener('click', () => { openExportFlow(); });
  $('#btn-settings').addEventListener('click', () => { closeTopMenu(); openWorkspaceSettings(); });
  $('#btn-more').addEventListener('click', (e) => {
    e.stopPropagation();
    const menu = $('#top-menu');
    menu.hidden = !menu.hidden;
    if (!menu.hidden) updateTopMenuState();
  });
  $('#top-menu').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-top-action]');
    if (!b) return;
    const action = b.dataset.topAction;
    closeTopMenu();
    if (action === 'view-both') setView('both');
    else if (action === 'view-zh') setView('zh');
    else if (action === 'view-en') setView('en');
    else if (action === 'export') openExportFlow();
    else if (action === 'snapshots') openSnapshotFlow();
    else if (action === 'info') openPaperInfo();
    else if (action === 'note') openNote('active');
    else if (action === 'add') addParagraph(null);
    else if (action === 'settings') openWorkspaceSettings();
    else if (action === 'shortcuts') showShortcuts();
    else if (action === 'delete') {
      const ok = await W.actions.deletePaper(W.paper, () => { W.actions.navigate('#/library'); });
      if (!ok) { /* stay */ }
    }
  });
  // banners (delegated)
  d.banners.addEventListener('click', (e) => {
    if (e.target.closest('[data-refresh-paper]')) { window.location.reload(); return; }
    const close = e.target.closest('[data-dismiss-banner]');
    if (close) { W.dismissed.add(close.dataset.dismissBanner); renderBanners(); return; }
    const act = e.target.closest('[data-banner-action]');
    if (act) openWorkspaceSettings();
  });
  // batch pill cancel + sync hint settings link (delegated at root)
  root.addEventListener('click', (e) => {
    if (e.target.closest('[data-job-cancel]')) { e.preventDefault(); cancelJob(); }
    else if (e.target.closest('[data-banner-action="settings"]') && !e.target.closest('#ws-banners')) {
      openWorkspaceSettings();
    }
  });
  // close top menu on outside click
  d.root.addEventListener('click', (e) => {
    if (!e.target.closest('#top-menu') && !e.target.closest('#btn-more')) closeTopMenu();
  });

  // --- outline ---
  $('#btn-paper-info').addEventListener('click', openPaperInfo);
  const searchInput = $('#doc-search-input');
  const searchClear = $('#doc-search-clear');
  const applySearch = () => {
    if (!W) return;
    W.searchQuery = searchInput.value || '';
    searchClear.hidden = !W.searchQuery;
    clearTimeout(W.searchTimer);
    W.searchTimer = setTimeout(() => { if (W && !W.destroyed) refreshOutline(); }, 150);
  };
  searchInput.addEventListener('input', (e) => { if (e.isComposing) return; applySearch(); });
  searchInput.addEventListener('compositionend', applySearch);
  searchInput.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (!searchInput.value) closeOutline();
      searchInput.value = '';
      applySearch();
      searchInput.blur();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const first = d.outlineList.querySelector('.outline-result');
      if (first) first.click();
    }
  });
  searchClear.addEventListener('click', () => {
    searchInput.value = '';
    W.searchQuery = '';
    searchClear.hidden = true;
    clearTimeout(W.searchTimer);
    refreshOutline();
    searchInput.focus();
  });
  d.outlineList.addEventListener('click', (e) => {
    if (e.target.closest('[data-search-clear-inline]')) {
      const si = $('#doc-search-input');
      if (si) { si.value = ''; W.searchQuery = ''; const cb = $('#doc-search-clear'); if (cb) cb.hidden = true; refreshOutline(); si.focus(); }
      return;
    }
    const res = e.target.closest('.outline-result');
    if (res) {
      const sid = res.dataset.searchId;
      jumpToSegment(sid, { side: null, scroll: true });
      d.outlineList.querySelectorAll('.outline-result').forEach((el) => el.classList.toggle('active', el === res));
      return;
    }
    const item = e.target.closest('.outline-item');
    if (!item) return;
    const id = item.dataset.outlineId;
    if (id === '__none__') {
      d.editorScroll.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }
    const seg = W.byId.get(id);
    if (!seg) return;
    setActive(id);
    scrollRowIntoView(id);
  });

  // --- editor: textarea & row events (delegated) ---
  d.segmentsEl.addEventListener('focusin', (e) => {
    const cell = e.target.closest('[data-table-cell]');
    if (cell) {
      const row = cell.closest('.seg-row');
      if (row) setActive(row.dataset.id, cell.dataset.side, { resetTabScroll: false });
      return;
    }
    const ta = e.target.closest('textarea.seg-input');
    if (!ta) return;
    const row = ta.closest('.seg-row');
    if (row) setActive(row.dataset.id, ta.dataset.side, { resetTabScroll: false });
  });
  d.segmentsEl.addEventListener('click', (e) => {
    if (e.target.closest('[data-edit-note]')) return;
    if (e.target.closest('[data-sync-btn]')) {
      e.preventDefault(); e.stopPropagation();
      const btn = e.target.closest('[data-sync-btn]');
      setActive(btn.dataset.syncBtn, null);
      handleSyncClick(btn.dataset.syncBtn);
      return;
    }
    if (e.target.closest('[data-action="toggle-diff"]')) {
      e.preventDefault();
      W.diffOpen = !W.diffOpen;
      const seg = activeSeg();
      if (seg) updateRowExtra(seg);
      if (W.assistTab === 'polish') renderAssist({ keepScroll: true });
      return;
    }
    const row = e.target.closest('.seg-row');
    if (!row) return;
    const seg = W.byId.get(row.dataset.id);
    if (!seg) return;
    if (seg.kind === 'locked') setActive(seg.id, null);
    else if (!e.target.closest('textarea, [data-table-cell]') && (W.activeId !== seg.id)) setActive(seg.id, null);
  });
  d.segmentsEl.addEventListener('keydown', (e) => {
    const cell = e.target.closest && e.target.closest('[data-table-cell]');
    if (cell) {
      const row = cell.closest('.seg-row');
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && row) {
        e.preventDefault();
        immediateSyncFromEditor(row.dataset.id, cell.dataset.side === 'zh' ? 'zh' : 'en');
        return;
      }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        const table = cell.closest('table.rich-table');
        const cells = table ? Array.from(table.querySelectorAll('[data-table-cell]')) : [];
        const idx = cells.indexOf(cell);
        if (idx >= 0 && idx + 1 < cells.length) cells[idx + 1].focus();
        else cell.blur();
        return;
      }
      if (e.key === 'Escape') { cell.blur(); return; }
      return;
    }
    const row = e.target.closest && e.target.closest('.seg-row.kind-locked');
    if (row && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault(); setActive(row.dataset.id, null);
    }
  });
  d.segmentsEl.addEventListener('compositionstart', (e) => {
    const cell = e.target.closest('[data-table-cell]');
    if (cell) {
      const row = cell.closest('.seg-row');
      if (row) localOf(row.dataset.id).composing = true;
      return;
    }
    const ta = e.target.closest('textarea.seg-input');
    if (!ta) return;
    const row = ta.closest('.seg-row');
    if (row) localOf(row.dataset.id).composing = true;
  });
  d.segmentsEl.addEventListener('compositionend', (e) => {
    const cell = e.target.closest('[data-table-cell]');
    if (cell) {
      const row = cell.closest('.seg-row');
      if (row) localOf(row.dataset.id).composing = false;
      handleTableCellInput(cell);
      return;
    }
    const ta = e.target.closest('textarea.seg-input');
    if (!ta) return;
    const row = ta.closest('.seg-row');
    if (row) localOf(row.dataset.id).composing = false;
    handleTextareaInput(ta);
  });
  d.segmentsEl.addEventListener('input', (e) => {
    const cell = e.target.closest('[data-table-cell]');
    if (cell) {
      const row = cell.closest('.seg-row');
      if (!row) return;
      const local = localOf(row.dataset.id);
      if (local.composing || e.isComposing) return;
      handleTableCellInput(cell);
      return;
    }
    const ta = e.target.closest('textarea.seg-input');
    if (!ta) return;
    const row = ta.closest('.seg-row');
    if (!row) return;
    const local = localOf(row.dataset.id);
    if (local.composing || e.isComposing) { autoGrow(ta); return; }
    handleTextareaInput(ta);
  });
  d.segmentsEl.addEventListener('paste', (e) => {
    const cell = e.target.closest && e.target.closest('[data-table-cell]');
    if (!cell) return;
    e.preventDefault();
    const text = ((e.clipboardData || window.clipboardData).getData('text/plain') || '').replace(/\s+/g, ' ').trim();
    if (!text) return;
    let inserted = false;
    try { inserted = document.execCommand('insertText', false, text); } catch { inserted = false; }
    if (!inserted) {
      cell.textContent = (cell.textContent || '') + text;
      handleTableCellInput(cell);
    }
  });
  // Ctrl/Cmd+Enter: immediate sync; Ctrl/Cmd+S: flush save
  root.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      const ta = e.target.closest && e.target.closest('textarea.seg-input, #custom-instruction');
      if (ta) {
        e.preventDefault();
        if (ta.id === 'custom-instruction') {
          triggerCustomRewrite(e);
        } else {
          const row = ta.closest('.seg-row');
          if (row) immediateSyncFromEditor(row.dataset.id, ta.dataset.side);
        }
      }
    } else if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S')) {
      e.preventDefault();
      flushAllSaves().then((ok) => {
        if (!W || W.destroyed) return;
        updateSaveIndicator();
        toast(ok ? '已保存到本地' : '仍有修改没有保存', ok ? 'success' : 'error');
      });
    }
  });
  // custom instruction input
  d.assistContent.addEventListener('input', (e) => {
    if (e.target && e.target.id === 'custom-instruction') W.customDraft = e.target.value;
  });
  d.assistContent.addEventListener('keydown', (e) => {
    if (e.target && e.target.id === 'custom-instruction' && e.key === 'Enter' && !e.isComposing) {
      e.stopPropagation();
      e.preventDefault();
      triggerCustomRewrite(e);
    }
  });

  $('#btn-add-seg').addEventListener('click', () => addParagraph(null));

  // --- assist tabs & scroll ---
  d.assistPane.addEventListener('click', (e) => {
    const tabBtn = e.target.closest('.assist-tab');
    if (tabBtn) { switchAssistTab(tabBtn.dataset.tab); return; }
  });
  d.assistScroll.addEventListener('scroll', () => {
    if (W && W.assistTab) W.tabScroll[W.assistTab] = d.assistScroll.scrollTop;
  });
  $('#btn-open-assist').addEventListener('click', openAssistDrawer);
  $('#btn-close-assist').addEventListener('click', closeAssistDrawer);
  $('#assist-backdrop').addEventListener('click', closeAssistDrawer);

  // --- assist content delegated clicks ---
  d.assistContent.addEventListener('click', async (e) => {
    const t = e.target;
    if (t.closest('.assist-tab')) return;
    const rewriteSideBtn = t.closest('[data-rewrite-side]');
    if (rewriteSideBtn) {
      if (W.rewriteBusy) return;
      W.rewriteSide = rewriteSideBtn.dataset.rewriteSide === 'en' ? 'en' : 'zh';
      W.activeSide = W.rewriteSide;
      renderAssist({ keepScroll: true });
      return;
    }
    const intensityBtn = t.closest('[data-intensity]');
    if (intensityBtn) {
      if (W.rewriteBusy) return;
      W.intensity = intensityBtn.dataset.intensity;
      renderAssist({ keepScroll: true });
      return;
    }
    if (t.closest('#btn-humanize')) { runRewrite('humanize', { side: W.rewriteSide, intensity: W.intensity }); return; }
    const quick = t.closest('[data-polish]');
    if (quick) { runRewrite(quick.dataset.polish, { side: W.rewriteSide }); return; }
    if (t.closest('#btn-custom-rewrite')) { triggerCustomRewrite(e); return; }
    if (t.closest('[data-action="toggle-diff"]')) {
      W.diffOpen = !W.diffOpen;
      const seg = activeSeg(); if (seg) updateRowExtra(seg);
      renderAssist({ keepScroll: true });
      return;
    }
    if (t.closest('[data-action="focus-row"]')) {
      if (W.activeId) scrollRowIntoView(W.activeId);
      return;
    }
    if (t.closest('[data-action="insert-after"]')) {
      addParagraphAfterActive();
      return;
    }
    // Check tab: sub-navigation
    const checkSubBtn = t.closest('[data-check-sub]');
    if (checkSubBtn) {
      const sub = checkSubBtn.dataset.checkSub === 'style' ? 'style' : 'qa';
      if (W.checkSubtab !== sub) {
        W.checkSubtab = sub;
        W.tabScroll.check = 0;
        W.qaCursor = -1;
        W.qaFilter = 'all';
        renderAssist({ scrollTop: 0 });
        if (sub === 'style') {
          if (!W.analysis || W.analysisDirty) loadAnalysis({ silent: !!W.analysis });
        } else if (!W.qa || W.qaDirty) {
          loadQa({ silent: !!W.qa, flush: true });
        }
      }
      return;
    }
    // QA subtab controls
    if (t.closest('#btn-refresh-qa') || t.closest('[data-action="retry-qa"]')) {
      W.qaDirty = true;
      loadQa({ silent: false, flush: true });
      return;
    }
    const qaFilterBtn = t.closest('[data-qa-filter]');
    if (qaFilterBtn) {
      W.qaFilter = qaFilterBtn.dataset.qaFilter || 'all';
      W.qaCursor = -1;
      renderAssist({ keepScroll: true });
      return;
    }
    if (t.closest('#btn-qa-next')) { qaNextIssue(); return; }
    const qaItem = t.closest('.qa-item');
    if (qaItem) { qaJumpToIdx(Number(qaItem.dataset.qaIndex)); return; }
    // AI-trace (style) controls
    if (t.closest('#btn-refresh-analysis') || t.closest('[data-action="retry-analysis"]')) {
      W.analysisDirty = true; loadAnalysis({ silent: false }); return;
    }
    const goBtn = t.closest('[data-flag-polish]');
    if (goBtn) {
      e.stopPropagation();
      jumpToSegment(goBtn.dataset.flagPolish, { side: goBtn.dataset.flagSide, scroll: true, polish: true });
      return;
    }
    const flag = t.closest('.flag-item');
    if (flag) {
      jumpToSegment(flag.dataset.flagId, { side: flag.dataset.flagSide, scroll: true, polish: false });
      return;
    }
    // Terms tab
    if (t.closest('#btn-term-toggle')) {
      W.termFormOpen = !W.termFormOpen;
      renderAssist({ keepScroll: true });
      if (W.termFormOpen) setTimeout(() => { const el = document.getElementById('term-en'); if (el) el.focus(); }, 40);
      return;
    }
    if (t.closest('#btn-term-cancel')) { W.termFormOpen = false; renderAssist({ keepScroll: true }); return; }
    if (t.closest('#btn-extract-terms')) { extractTerms(); return; }
    if (t.closest('#btn-term-import')) {
      const fi = document.getElementById('term-import-file');
      if (fi) fi.click();
      return;
    }
    if (t.closest('#btn-term-export')) { exportGlossaryCsv(); return; }
    const del = t.closest('[data-term-del]');
    if (del) { deleteTerm(Number(del.dataset.termDel)); return; }
    // History tab
    if (t.closest('[data-open-snapshots]')) { openSnapshotFlow(); return; }
    const scopeBtn = t.closest('[data-rev-scope]');
    if (scopeBtn) {
      if (scopeBtn.disabled) return;
      W.revScope = scopeBtn.dataset.revScope;
      W.tabScroll.history = 0;
      renderAssist(); loadRevisions(); return;
    }
    if (t.closest('#btn-refresh-revs') || t.closest('[data-action="refresh-revs"]')) { loadRevisions(); return; }
    const jumpRev = t.closest('[data-rev-jump]');
    if (jumpRev) {
      jumpToSegment(jumpRev.dataset.revJump, { scroll: true });
      return;
    }
    const restore = t.closest('[data-rev-restore]');
    if (restore) { restoreRevision(Number(restore.dataset.revRestore), restore); return; }
  });

  d.assistContent.addEventListener('change', (e) => {
    if (e.target && e.target.id === 'term-import-file') {
      const f = e.target.files && e.target.files[0];
      if (f) importGlossaryCsv(f);
      e.target.value = '';
    }
  });

  d.assistContent.addEventListener('submit', (e) => {
    if (e.target && e.target.id === 'term-form') {
      e.preventDefault();
      const en = (document.getElementById('term-en')?.value || '').trim();
      const zh = (document.getElementById('term-zh')?.value || '').trim();
      const note = (document.getElementById('term-note')?.value || '').trim();
      const err = document.getElementById('term-error');
      if (!en || !zh) {
        if (err) { err.hidden = false; err.innerHTML = `${icon('alertCircle', 14)} <span>请同时填写英文术语与中文译名。</span>`; }
        return;
      }
      addTerm(en, zh, note, document.getElementById('btn-term-save'));
    }
  });
  d.assistContent.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList) {
      if (e.target.classList.contains('flag-item')) {
        e.preventDefault();
        jumpToSegment(e.target.dataset.flagId, { side: e.target.dataset.flagSide, scroll: true });
      } else if (e.target.classList.contains('qa-item')) {
        e.preventDefault();
        qaJumpToIdx(Number(e.target.dataset.qaIndex));
      }
    }
  });

  // --- resize ---
  W.resizeHandler = () => {
    clearTimeout(W.resizeTimer);
    if (window.innerWidth > 900) closeOutline();
    if (window.innerWidth > 1200) closeAssistDrawer();
    W.resizeTimer = setTimeout(() => { if (W && !W.destroyed) autoGrowAll(); }, 140);
  };
  window.addEventListener('resize', W.resizeHandler);

  // --- beforeunload ---
  W.beforeUnloadHandler = (e) => {
    if (!W) return;
    let dirty = false;
    for (const l of W.local.values()) if (l.dirty.en || l.dirty.zh || l.saving.en || l.saving.zh) { dirty = true; break; }
    if (dirty) { e.preventDefault(); e.returnValue = ''; return ''; }
  };
  window.addEventListener('beforeunload', W.beforeUnloadHandler);
}

let topMenuEl = null;
function closeTopMenu() {
  const menu = W && W.dom && W.dom.topMenu;
  if (menu) menu.hidden = true;
}

async function immediateSyncFromEditor(segId, side) {
  if (!W) return;
  const w = W;
  // Flush this side first, then ask the server to translate right away.
  const saved = await flushSide(segId, side) && await flushSide(segId, side === 'en' ? 'zh' : 'en');
  if (W !== w || w.destroyed) return;
  if (!saved) { toast('修改尚未保存成功，请稍后重试', 'error'); return; }
  if (!isConfigured()) {
    toast('请先配置模型 API，才能同步译文', 'warn');
    w.actions.openSettings(settingsCallback());
    return;
  }
  const seg = w.byId.get(segId);
  if (!seg) return;
  if (seg.sync_state === 'synced') { toast('这一段落已经同步', 'info'); return; }
  try {
    await api(`/segments/${segId}/sync`, { method: 'POST', body: {} });
  } catch (err) {
    if (W === w) toast(err.message || '无法开始同步', 'error');
  }
}

function triggerCustomRewrite() {
  if (!W || W.rewriteBusy) return;
  const input = document.getElementById('custom-instruction');
  const text = (input ? input.value : W.customDraft || '').trim();
  if (!text) { toast('请填写自定义改写要求', 'warn'); return; }
  W.customDraft = text;
  runRewrite('custom', { side: W.rewriteSide, instruction: text });
}

function openWorkspaceSettings() {
  if (!W) return;
  closeTopMenu();
  W.actions.openSettings(settingsCallback());
}

function openPaperInfo() {
  if (!W) return;
  closeTopMenu();
  W.actions.openPaperModal(W.paper, async (res, wasEdit) => {
    if (!W || W.destroyed || !res || !res.paper) return;
    W.paper = { ...W.paper, ...res.paper };
    updatePaperMetaUI();
    updateSyncHint();
    if (res.title_segment) {
      applyServerSegment(res.title_segment);
    }
    if (W.assistTab === 'polish' && (!W.activeId || W.activeId === (res.title_segment && res.title_segment.id))) {
      renderAssist({ keepScroll: true });
    }
  }, { create: false });
}

function renderAll() {
  updatePaperMetaUI();
  updateSyncHint();
  renderBanners();
  renderRows();
  refreshOutline();
  refreshTopbar();
  updateViewControls();
  renderAssist();
}

// ---------------------------------------------------------------------------
// Mount
// ---------------------------------------------------------------------------

export async function mountWorkspace(container, paperId, { actions, getSettings }) {
  container.innerHTML = `<div class="ws-loading-screen">
    <div class="ws-loading-card"><span class="ws-loading-mark">${brandMark(44)}</span><div class="wl-title">正在展开稿纸…</div><div class="wl-sub">读取双语段落、术语表与同步状态</div></div>
  </div>`;
  let data;
  try {
    data = await api(`/papers/${paperId}`);
  } catch (err) {
    container.innerHTML = `<div class="fatal-screen"><div class="fatal-card">
      <span class="fatal-ico">${icon('fileText', 28)}</span>
      <h2>${err.status === 404 ? '这篇论文不存在或已被删除' : '无法打开论文'}</h2>
      <p>${esc(err.message || '请稍后重试。')}</p>
      <button type="button" class="btn btn-primary" id="ws-load-back">${icon('arrowLeft', 16)} 返回论文库</button>
    </div></div>`;
    const b = container.querySelector('#ws-load-back');
    if (b) b.addEventListener('click', () => actions.navigate('#/library'));
    return { paperId, destroy() {}, async beforeLeave() {}, onSettingsUpdated() {} };
  }

  let savedView = 'both';
  try { savedView = localStorage.getItem('pw_view') || 'both'; } catch { /* noop */ }
  if (!['both', 'zh', 'en'].includes(savedView)) savedView = 'both';

  const segments = (data.segments || []).slice().sort((a, b) => a.seq - b.seq);
  W = {
    session: Symbol('workspace'),
    paperId,
    paper: data.paper,
    restoreId: data.paper.restore_id || '', stale: false, restoring: false,
    actions,
    getSettings,
    segments,
    byId: new Map(segments.map((s) => [s.id, s])),
    glossary: data.glossary || [],
    job: data.job || null,
    settings: getSettings() || {},
    view: savedView,
    activeId: null, activeSide: 'zh', rewriteSide: 'zh',
    intensity: 'standard',
    assistTab: 'polish', tabScroll: { polish: 0, check: 0, terms: 0, history: 0 },
    noteList: false, local: new Map(), progress: new Map(), customDraft: '', searchQuery: '', searchTimer: null,
    checkSubtab: 'qa', qa: null, qaDirty: true, qaLoading: false, qaError: null, qaQueued: false, qaBadgeTimer: null, qaFilter: 'all', qaCursor: -1,
    analysis: null, analysisDirty: true, analysisLoading: false, analysisError: null, analysisQueued: false, analysisTimer: null,
    revisions: [], revLoading: false, revLoaded: false, revError: null, revScope: 'segment', revRequestSeq: 0, revTimer: null,
    rewriteBusy: false, rewriteSegId: null, rewriteSideBusy: null,
    termFormOpen: false, termBusy: false, extractBusy: false, extractError: null,
    diffOpen: false, dismissed: new Set(),
    jobClearTimer: null, endedJobs: new Set(),
    sse: null, sseHadError: false, destroyed: false,
    resizeHandler: null, resizeTimer: null, beforeUnloadHandler: null,
    dom: {},
  };

  for (const s of segments) {
    const local = localOf(s.id);
    local.serverValue.en = s.en || '';
    local.serverValue.zh = s.zh || '';
  }
  // Initial active segment: first non-empty paragraph, else first paragraph, else first editable block.
  const position = W.byId.get(readPref('position-' + paperId));
  const initial = position || segments.find((s) => s.kind === 'paragraph' && ((s.en || '').trim() || (s.zh || '').trim()))
    || segments.find((s) => s.kind === 'paragraph')
    || segments.find((s) => s.kind !== 'locked');
  if (initial) {
    W.activeId = initial.id;
    W.activeSide = W.rewriteSide = savedView === 'both' ? (initial.zh || !initial.en ? 'zh' : 'en') : savedView;
  }

  container.innerHTML = shellHtml();
  const root = container.querySelector('.ws-shell');
  W.dom = {
    root,
    editorScroll: root.querySelector('#editor-scroll'),
    colHeaders: root.querySelector('#col-headers'),
    segmentsEl: root.querySelector('#segments'),
    outlineList: root.querySelector('#outline-list'),
    assistPane: root.querySelector('#assist-pane'),
    assistScroll: root.querySelector('#assist-scroll'),
    assistContent: root.querySelector('#assist-content'),
    banners: root.querySelector('#ws-banners'),
    batchPill: root.querySelector('#batch-pill'),
    translateBtn: root.querySelector('#btn-translate'),
    saveIndicator: root.querySelector('#save-indicator'),
    topMenu: root.querySelector('#top-menu'),
  };
  topMenuEl = W.dom.topMenu;
  try {
    if (sessionStorage.getItem('pw-restored-parts') === paperId) {
      sessionStorage.removeItem('pw-restored-parts');
      toast('已恢复所选段落，操作前的整篇快照已保存。', 'success', { duration: 6000 });
    } else if (sessionStorage.getItem('pw-restored') === paperId) {
      sessionStorage.removeItem('pw-restored');
      toast('整篇已回滚，可在快照中恢复回滚前的稿件。', 'success', { duration: 6000 });
    }
  } catch { /* optional */ }

  changeTextSize(Number(readPref('text-scale')) || 100);
  bindEvents();
  renderAll();
  requestAnimationFrame(() => {
    if (!W || W.destroyed) return;
    autoGrowAll();
    if (position) {
      const row = rowEl(position.id);
      const box = W.dom.editorScroll;
      if (row) box.scrollTop += row.getBoundingClientRect().top - box.getBoundingClientRect().top - W.dom.colHeaders.offsetHeight - 16;
    }
    updateOutlineActive(true);
  });
  connectSSE();
  // Background prefetch so the "检查" tab badge is populated without opening the panel.
  setTimeout(() => { if (W && !W.destroyed) loadQa({ silent: true, flush: false }); }, 600);

  return {
    paperId,
    async beforeLeave() {
      if (!W) return;
      try { await Promise.race([flushAllSaves(), sleep(1400)]); } catch { /* noop */ }
    },
    onSettingsUpdated(newSettings) {
      if (!W) return;
      W.settings = newSettings;
      updateSyncHint();
      renderBatchUI();
      renderBanners();
      if (W.assistTab === 'polish' || W.assistTab === 'terms') renderAssist({ keepScroll: true });
      for (const seg of W.segments) {
        if (seg.kind === 'locked') continue;
        const row = rowEl(seg.id);
        if (!row) continue;
        row.querySelectorAll('textarea.seg-input').forEach((ta) => { ta.placeholder = placeholderFor(seg, ta.dataset.side); });
      }
    },
    destroy() {
      if (!W) return;
      W.destroyed = true;
      window.removeEventListener('keydown', W.shortcuts);
      try { if (W.sse) W.sse.close(); } catch { /* noop */ }
      try { if (W.resizeHandler) window.removeEventListener('resize', W.resizeHandler); } catch { /* noop */ }
      try { if (W.beforeUnloadHandler) window.removeEventListener('beforeunload', W.beforeUnloadHandler); } catch { /* noop */ }
      try { clearTimeout(W.resizeTimer); clearTimeout(W.analysisTimer); clearTimeout(W.qaBadgeTimer); clearTimeout(W.revTimer); clearTimeout(W.jobClearTimer); clearTimeout(W.searchTimer); } catch { /* noop */ }
      for (const l of W.local.values()) {
        for (const s of ['en', 'zh']) { if (l.saveTimer[s]) clearTimeout(l.saveTimer[s]); }
      }
      // Keep W object alive for any in-flight fetches to detect W !== w; mark destroyed.
    },
  };
}
