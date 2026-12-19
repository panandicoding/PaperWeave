import { api } from './api.js';
import { openModal, esc, icon, toast, formatDateTime } from './ui.js';
import { openComparison } from './comparison.js';

export function snapshotTime(s) {
  return formatDateTime(s.created_at) + s.created_at.slice(16, 19);
}

export function openSnapshots(workspace) {
  const url = `/papers/${workspace.paperId}/snapshots`;
  const modal = openModal(`
    <div class="modal-head">
      <div><div class="review-location">${icon('history',16)} 版本管理</div>
        <h2>整篇快照</h2><p>保存双语正文、批注、术语和论文信息。回滚前会自动保留一份当前稿。</p>
      </div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x',20)}</button>
    </div>
    <div class="modal-body">
      <form class="snapshot-form">
        <label class="field"><span>新快照名称</span>
          <input id="snapshot-name" type="text" autocomplete="off" required maxlength="80" autofocus placeholder="例如，导师一审前">
        </label>
        <button class="btn btn-primary" id="snapshot-save">${icon('plus',16)} 保存快照</button>
      </form>
      <div class="snapshot-title"><strong id="snapshot-summary">已保存的版本</strong>
        <button class="link-btn" data-refresh>${icon('refresh',14)} 刷新</button>
      </div>
      <div class="form-error" hidden role="alert"></div>
      <div id="snapshot-list" aria-live="polite">正在读取快照…</div>
    </div>
    <div class="modal-foot"><span>快照只保存在本机，删除论文时会一并删除。</span>
      <button class="btn btn-outline" data-close>完成</button>
    </div>`, { className: 'snapshot-modal' });
  const $ = (sel) => modal.querySelector(sel);
  const list = $('#snapshot-list');
  const input = $('#snapshot-name');
  const error = $('.form-error');
  let items = [], fingerprint = '', busy = false;

  function render(confirmId, action) {
    $('#snapshot-summary').textContent = `已保存的版本 · ${items.length}`;
    list.innerHTML = items.map((s) => {
      const restoring = action === 'restore';
      return `<article class="snapshot-item" data-id="${s.id}">
        <div class="snapshot-line">
          <span class="snapshot-icon">${icon(s.automatic ? 'history' : 'fileText',18)}</span>
          <div><strong>${esc(s.name)}</strong><small>${snapshotTime(s)} · ${s.segment_count} 段 · ${s.note_count} 条批注 · ${s.term_count} 个术语</small></div>
          <div class="snapshot-actions">
            <button type="button" class="btn btn-outline btn-sm" data-snap="compare">对比</button>
            <button type="button" class="btn btn-outline btn-sm" data-snap="restore">回滚</button>
            <button type="button" class="icon-btn" aria-label="删除快照 ${esc(s.name)}" data-snap="delete">${icon('trash',15)}</button>
          </div>
        </div>
        ${confirmId === s.id ? `<div class="snapshot-confirm">
          <p>${restoring ? '确认将整篇论文恢复到这个版本？当前稿会自动保存为快照，可再次回滚。' : '确定永久删除这份快照？当前稿不会改变。'}</p>
          <button class="btn btn-sm btn-ghost" data-cancel>取消</button>
          <button class="btn btn-sm ${restoring ? 'btn-primary' : 'btn-danger'}" data-confirm="${action}">${restoring ? '确认回滚' : '永久删除'}</button>
        </div>` : ''}
      </article>`;
    }).join('') || `<div class="snapshot-empty">${icon('history',24)}<b>还没有快照</b><span>保存第一份后，就能在这里回滚，或在导出 Word 时对比两个版本。</span></div>`;
  }

  async function request(task) {
    if (busy || workspace.destroyed || workspace.stale) return;
    busy = true;
    error.hidden = true;
    modal.setAttribute('aria-busy', 'true');
    modal.querySelectorAll('button:not([data-close]),input').forEach(el => { el.disabled = true; });
    try {
      if (task) await task();
      if (workspace.restoring) return;
      const data = await api(url);
      items = data.snapshots;
      fingerprint = data.fingerprint;
      render();
    } catch (err) {
      delete modal.dataset.committing;
      workspace.restoring = false;
      error.textContent = err.message === '接口不存在。' ? '请先重新启动纸间服务，再使用快照。' : err.message;
      error.hidden = false;
      render();
      error.scrollIntoView({ block: 'nearest' });
    } finally {
      busy = false;
      modal.removeAttribute('aria-busy');
      modal.querySelectorAll('button,input').forEach(el => { el.disabled = false; });
    }
  }

  $('form').addEventListener('submit', (e) => {
    e.preventDefault();
    request(async () => {
      await api(url, { method: 'POST', body: { name: input.value.trim() } });
      input.value = '';
      toast('已保存整篇快照', 'success');
    });
  });
  $('[data-refresh]').addEventListener('click', () => request());
  list.addEventListener('click', (e) => {
    const button = e.target.closest('button');
    if (!button || busy) return;
    const id = button.closest('article').dataset.id;
    if (button.hasAttribute('data-cancel')) {
      render();
    } else if (button.dataset.snap === 'compare') {
      openComparison(workspace, items, id, () => openSnapshots(workspace));
    } else if (button.dataset.snap) {
      render(id, button.dataset.snap);
      $('[data-cancel]').focus();
      $('.snapshot-confirm').scrollIntoView({ block: 'nearest' });
    } else if (button.dataset.confirm === 'delete') {
      request(async () => {
        await api(`${url}/${id}`, { method: 'DELETE' });
        toast('快照已删除', 'success');
      });
    } else if (button.dataset.confirm === 'restore') {
      request(async () => {
        modal.dataset.committing = "true";
        workspace.restoring = true;
        await api(`${url}/${id}/restore`, { method: 'POST', body: { fingerprint } });
        try { sessionStorage.setItem('pw-restored', workspace.paperId); } catch { /* optional */ }
        if (!workspace.destroyed) window.location.reload();
      });
    }
  });
  request();
}
