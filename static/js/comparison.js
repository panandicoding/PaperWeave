// The server matches stable block IDs. The client never sends replacement text.
import { api } from './api.js';
import { diffHtml, esc, icon, openModal, toast, STATUS_META, formatDateTime } from './ui.js';

const categories = { all: '全部', text: '正文', numbers: '数字变化', note: '批注', term: '术语', info: '论文信息' };
const actions = { added: '新增', removed: '移除', edited: '修改' };
const labels = { zh: '中文', en: 'English', note: '批注' };
const hasNumbers = row => row.fields.some(f => f.numbers);
const location = row => row.seq == null ? row.label :
  (row.label === '标题' ? '论文标题' : '¶ ' + String(row.seq).padStart(2,'0') + ' · ' + (row.section || row.label));

function report(rows, before, after) {
  // Never include notes, metadata, preferences or glossary in a shared text report.
  const lines = ['纸间 PaperWeave  ·  正文修改清单', before + ' → ' + after, '共 ' + rows.length + ' 段'];
  for (const row of rows) {
    lines.push('', location(row) + '  ·  ' + actions[row.action] + (hasNumbers(row) ? '  ·  数字变化' : ''));
    for (const f of row.fields) {
      lines.push(labels[f.key], '原文  ' + (f.before || '（空）'), '对照  ' + (f.after || '（空）'));
    }
  }
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/plain;charset=utf-8' }));
  link.download = 'PaperWeave-正文修改清单.txt';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

function fieldHtml(field, pair, row) {
  const value = t => field.key === 'status' ? STATUS_META[t]?.label || t : t;
  const a = value(field.before), b = value(field.after);
  const label = row.category === 'term' ? (field.key === 'zh' ? '译法' : '备注') : labels[field.key];
  return `<div class="cmp-field" lang="${field.key === 'en' ? 'en' : 'zh'}">
    ${label ? `<small>${label}</small>` : ''}
    ${pair ? `<div class="cmp-pair"><div><strong>基准</strong>${esc(a || '（空）')}</div>
      <div><strong>对照</strong>${esc(b || '（空）')}</div></div>` : `<div>${diffHtml(a,b)}</div>`}
  </div>`;
}

export function openComparison(workspace, items, baseline, back) {
  const url = '/papers/' + workspace.paperId + '/snapshots/';
  const options = items.map(i => `<option value="${esc(i.id)}">${esc(i.name)} · ${formatDateTime(i.created_at)}</option>`).join('');
  const modal = openModal(`
    <div class="modal-head">
      <div><button class="link-btn" data-return>${icon('arrowLeft',14)} 整篇快照</button>
        <h2>版本对比</h2></div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x',19)}</button>
    </div>
    <div class="cmp-controls">
      <div class="cmp-versions">
        <label><span>基准</span><select id="cmp-from">${options}</select></label>${icon('arrowRight',17)}
        <label><span>对照</span><select id="cmp-to"><option value="">当前稿</option>${options}</select></label>
        <button class="icon-btn" data-reload aria-label="刷新对比" title="刷新对比">${icon('refresh',16)}</button>
      </div>
      <div class="cmp-toolbar">
        <div class="cmp-tabs" role="group" aria-label="筛选改动"></div>
        <div class="segmented" role="group" aria-label="显示方式">
          <button data-view="diff" class="active" aria-pressed="true">标记差异</button>
          <button data-view="pair" aria-pressed="false">并排对照</button>
        </div>
      </div>
    </div>
    <div class="modal-body" tabindex="0">
      <div class="cmp-summary" aria-live="polite"></div>
      <div class="cmp-list"></div>
      <button class="link-btn" data-next hidden>加载更多</button>
    </div>
    <div class="form-error" role="alert" hidden></div>
    <div class="modal-foot">
      <button class="btn btn-outline" id="cmp-download" disabled>${icon('download',15)} 导出正文清单</button>
      <span class="cmp-help"></span>
      <button class="btn btn-primary" id="cmp-restore" disabled>恢复所选</button>
      <button class="btn btn-ghost" data-cancel-restore hidden>取消</button>
      <button class="btn btn-primary" data-do-restore hidden>确认恢复</button>
    </div>`, { className: 'comparison-modal', onClose: () => request?.abort() });
  const $ = sel => modal.querySelector(sel);
  const from = $('#cmp-from'), to = $('#cmp-to'), apply = $('#cmp-restore'), download = $('#cmp-download');
  const list = $('.cmp-list'), error = $('.form-error'), help = $('.cmp-help');
  const selected = new Set();
  const pageSize = 20;
  let changes = [], shown = [], limit = pageSize, filter = 'all', pair = false, request, fingerprint;
  let confirming = false, busy = false;
  from.value = baseline;

  function controls() {
    apply.hidden = confirming || !!to.value;
    download.hidden = confirming;
    apply.disabled = !selected.size || !fingerprint || workspace.stale;
    apply.textContent = selected.size ? `恢复所选 ${selected.size} 段` : '恢复所选';
    download.disabled = !shown.some(r => r.category === 'text' && r.fields.length);
    $('[data-do-restore]').hidden = $('[data-cancel-restore]').hidden = !confirming;
    help.textContent = confirming ? `将恢复 ${selected.size} 段的中英文，保留现有批注与术语。操作前自动保存整篇快照。` :
      to.value ? '历史版本对比为只读。选择「当前稿」可按段恢复。' :
      selected.size ? '恢复至基准版本，不触发自动翻译。' : '可勾选修改过的段落，恢复两侧正文。';
    $('.modal-body').inert = $('.cmp-controls').inert = confirming;
    if (confirming) $('[data-cancel-restore]').focus();
  }

  function matches(row, key) {
    return key === 'all' || key === row.category || (key === 'numbers' && hasNumbers(row));
  }

  function render() {
    shown = changes.filter(r => matches(r, filter));
    $('.cmp-tabs').innerHTML = Object.entries(categories).map(([key, label]) => {
      const count = changes.filter(r => matches(r, key)).length;
      return `<button data-filter="${key}" aria-pressed="${filter === key}" ${count || key === 'all' ? '' : 'disabled'}>${label} <b>${count}</b></button>`;
    }).join('');
    $('.cmp-summary').innerHTML = shown.length ? `<span>共 ${shown.length} 项改动</span>${pair ? '' :
      '<span class="cmp-key"><del>删除</del><ins>新增</ins></span>'}` : '';
    list.innerHTML = shown.slice(0,limit).map(r => {
      const pick = r.selectable && !to.value;
      const kind = r.category === 'text' ? actions[r.action] : categories[r.category];
      return `<article class="cmp-item" data-action="${r.action || r.category}">
        <div class="cmp-title">
          <b>${kind}</b><strong>${esc(location(r))}</strong>
          ${hasNumbers(r) ? `<em>${icon('alertTriangle',13)} 数字变化</em>` : ''}
          ${pick ? `<label><input type="checkbox" value="${esc(r.id)}" ${selected.has(r.id) ? 'checked' : ''}>选择</label>` : ''}
        </div>
        ${r.fields.map(f => fieldHtml(f, pair, r)).join('') || '<div class="cmp-field">空段落</div>'}
      </article>`;
    }).join('') || `<div class="snapshot-empty">${icon('check',22)}<b>两个版本的内容一致</b>正文、批注、术语和论文信息都没有变化。</div>`;
    $('[data-next]').hidden = shown.length <= limit;
    controls();
  }

  async function load() {
    request?.abort();
    const current = request = new AbortController();
    fingerprint = null;
    changes = shown = [];
    filter = 'all';
    selected.clear();
    limit = pageSize;
    error.hidden = true;
    for (const option of to.options) option.disabled = option.value === from.value;
    if (from.value === to.value) to.value = '';
    $('.cmp-tabs').innerHTML = list.innerHTML = '';
    $('.cmp-summary').textContent = '正在比对…';
    $('.modal-body').scrollTop = 0;
    $('[data-next]').hidden = true;
    controls();
    try {
      const data = await api(url + from.value + '/compare' + (to.value ? '?against=' + to.value : ''), {signal: current.signal});
      if (current !== request || current.signal.aborted) return;
      changes = data.changes;
      fingerprint = data.fingerprint;
      render();
    } catch (err) {
      if (current.signal.aborted) return;
      $('.cmp-summary').textContent = '';
      error.textContent = err.message;
      error.hidden = false;
    }
  }

  modal.addEventListener('change', e => {
    if (busy || confirming) return;
    if (e.target === from || e.target === to) return load();
    if (e.target.type === 'checkbox') {
      if (e.target.checked) selected.add(e.target.value);
      else selected.delete(e.target.value);
      controls();
    }
  });
  modal.addEventListener('click', async e => {
    const btn = e.target.closest('button');
    if (!btn || busy || workspace.destroyed) return;
    const { filter: key, view } = btn.dataset;
    if (btn.hasAttribute('data-return')) { request?.abort(); back(); }
    else if (btn.hasAttribute('data-reload')) load();
    else if (key && key !== filter) {
      filter = key;
      selected.clear();
      limit = pageSize;
      $('.modal-body').scrollTop = 0;
      render();
      $('button[data-filter="' + key + '"]').focus({ preventScroll: true });
    } else if (view) {
      pair = view === 'pair';
      modal.querySelectorAll('[data-view]').forEach(b => {
        b.classList.toggle('active', b === btn);
        b.setAttribute('aria-pressed', b === btn);
      });
      render();
    } else if (btn.hasAttribute('data-next')) {
      limit += pageSize;
      render();
    } else if (btn === download) {
      const rows = shown.filter(r => r.category === 'text' && r.fields.length);
      report(rows, from.selectedOptions[0].text, to.selectedOptions[0].text);
      toast('已导出筛选范围内的正文改动，包含旧文本，不含批注和术语表。', 'success');
    } else if (btn === apply || btn.hasAttribute('data-cancel-restore')) {
      confirming = btn === apply;
      controls();
    } else if (btn.hasAttribute('data-do-restore') && confirming && !workspace.stale) {
      busy = workspace.restoring = true;
      modal.dataset.committing = 'true';
      btn.disabled = true;
      try {
        await api(url + from.value + '/restore-segments', { method: 'POST', body: { ids: [...selected], fingerprint } });
        try { sessionStorage.setItem('pw-restored-parts', workspace.paperId); } catch { /* optional */ }
        if (!workspace.destroyed) window.location.reload();
      } catch (err) {
        busy = workspace.restoring = confirming = false;
        delete modal.dataset.committing;
        btn.disabled = false;
        if (err.code === 'snapshot_conflict') fingerprint = null;
        error.textContent = err.message;
        error.hidden = false;
        controls();
      }
    }
  });
  load();
}
