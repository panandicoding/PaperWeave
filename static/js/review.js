// Previews and private notes share the editor's modal root.
import { api } from './api.js';
import { openModal, closeModal, setButtonLoading, esc, icon, diffHtml, toast } from './ui.js';

function errorMessage(err) {
  if (err.status === 404 && err.message === '接口不存在。') {
    return '后台仍是旧版。请在保存后重新启动纸间服务并刷新页面。';
  }
  return err.message;
}

const close = `<button type="button" class="icon-btn" data-close aria-label="关闭">${icon('x', 20)}</button>`;

export function reviewRewrite(seg, body, location, isCurrent) {
  const url = `/segments/${seg.id}/rewrite`;
  const lang = body.side === 'zh' ? '中文' : '英文';
  const abort = new AbortController();
  return new Promise((resolve) => {
    let closed = false;
    const modal = openModal(`
      <div class="modal-head">
        <div><div class="review-location">${icon('sparkles', 16)} ${esc(location)} · ${lang}</div>
          <h2>审阅改写建议</h2></div>${close}
      </div>
      <div class="modal-body" aria-live="polite">
        <div class="review-wait">${icon('loader',21,'spin')} 正在生成建议，原稿已保留…</div>
      </div>
      <div class="modal-foot"><button class="btn btn-outline" data-close>放弃预览</button></div>`, {
      className: 'review-modal',
      onClose(value) {
        closed = true;
        abort.abort();
        resolve(value || null);
      },
    });
    const main = modal.querySelector('.modal-body');
    const foot = modal.querySelector('.modal-foot');
    const fail = (message) => {
      main.innerHTML = `<div class="form-error">${icon('alertTriangle', 16)} ${esc(message)}</div>`;
      foot.innerHTML = '<button class="btn btn-outline" data-close>关闭</button>';
    };
    api(url + '/preview', { method: 'POST', body, signal: abort.signal }).then((res) => {
      if (closed) return;
      if (res.unchanged) {
        closeModal();
        toast('当前段落没有产生变化', 'info');
        return;
      }
      if (!res.preview || !res.ticket) {
        fail('服务版本不匹配，请重启纸间服务并刷新页面。');
        return;
      }
      const { before, after, groups } = res;
      if (!Array.isArray(groups)) {
        fail('请重新启动纸间服务，加载逐句审阅功能。');
        return;
      }
      const changes = groups.map((g, i) => i).filter(i => groups[i].changed);
      const selected = new Set(changes);
      let busy = false, stale = false;
      main.innerHTML = `
        <div class="review-toolbar">
          <b>${body.action === 'humanize' ? '自然化改写' : esc(res.label)}</b>
          <div class="segmented" role="group" aria-label="预览方式">
            <button data-mode="sentences">逐句审阅</button><button data-mode="diff">显示差异</button><button data-mode="pair">并排对照</button><button data-mode="clean">改写后</button>
          </div>
        </div>
        <div class="review-selection">
          <span aria-live="polite"></span>
          <button class="link-btn" data-select="all">全选</button>
          <button class="link-btn" data-select="none">全不选</button>
        </div>
        <div class="row-notice warn" hidden>${icon('alertTriangle', 16)} 所选建议涉及数字变化，请核实后再接受。</div>
        <div class="review-copy" lang="${body.side}"></div>
        <p class="review-caption">${icon('info', 15)} 未勾选的句子保留原文。拆句和合句可能一起显示，接受后按当前设置同步另一侧。</p>
        <div class="form-error" hidden role="alert"></div>`;
      foot.innerHTML = `<button class="btn btn-outline" data-close>保留原文</button>
        <button class="btn btn-primary" id="review-accept"></button>`;
      const accept = foot.querySelector('#review-accept');
      const copy = main.querySelector('.review-copy');
      const error = main.querySelector('.form-error');
      const warning = main.querySelector('.row-notice');
      function composed() {
        if (!selected.size) return before;
        if (selected.size === changes.length) return after;
        let text = '';
        groups.forEach((g, i) => {
          const chunk = selected.has(i) ? g.after : g.before;
          if (chunk && /[.!?]$/.test(text) && !/^\s/.test(chunk)) text += ' ';
          text += chunk;
        });
        return text.trim();
      }
      function update() {
        main.querySelector('.review-selection span').textContent = `已选 ${selected.size} / ${changes.length} 条建议`;
        warning.hidden = selected.size === changes.length ? !res.numbers_changed
          : !changes.some(i => selected.has(i) && groups[i].numbers_changed);
        accept.disabled = stale || !selected.size || busy;
        accept.innerHTML = `${icon('check',16)} 接受所选（${selected.size}）`;
        if (!stale) error.hidden = true;
      }
      function sentences() {
        return groups.map((g, i) => {
          if (!g.changed) return `<p class="sentence-context">${esc(g.before)}</p>`;
          const title = !g.before ? '新增' : !g.after ? '删除' :
            g.before.trim() === g.after.trim() ? '空白调整' : '改写';
          return `<label class="sentence-row">
            <input type="checkbox" data-sentence="${i}" ${selected.has(i) ? 'checked' : ''}>
            <span><span class="sentence-meta">${title} · ${String(i + 1).padStart(2, '0')}
              ${g.numbers_changed ? '<em>数字变化</em>' : ''}<small></small></span>
              <span class="sentence-diff">${diffHtml(g.before, g.after)}</span>
            </span>
          </label>`;
        }).join('');
      }
      function display(mode) {
        for (const btn of main.querySelectorAll('button[data-mode]')) {
          const active = btn.dataset.mode === mode;
          btn.classList.toggle('active', active);
          btn.setAttribute('aria-pressed', active);
        }
        const text = composed();
        copy.dataset.mode = mode;
        copy.innerHTML = mode === 'sentences' ? sentences() : mode === 'pair'
          ? `<section><b>当前稿</b>${esc(before)}</section><section><b>所选改写</b>${esc(text)}</section>`
          : mode === 'diff' ? `<section>${diffHtml(before, text)}</section>` : `<section>${esc(text)}</section>`;
        update();
      }
      main.addEventListener('click', (e) => {
        if (busy) return;
        const button = e.target.closest('button');
        if (button?.dataset.mode) display(button.dataset.mode);
        if (button?.dataset.select) {
          selected.clear();
          if (button.dataset.select === 'all') changes.forEach(i => selected.add(i));
          display(copy.dataset.mode);
        }
      });
      copy.addEventListener('change', (e) => {
        if (!e.target.matches('[data-sentence]') || busy) return;
        const i = Number(e.target.dataset.sentence);
        if (e.target.checked) selected.add(i);
        else selected.delete(i);
        update();
      });
      display('sentences');
      function conflict(message, permanent = true) {
        stale = permanent;
        error.hidden = false;
        error.textContent = message;
        accept.disabled = permanent;
        error.scrollIntoView({ block: 'nearest' });
      }
      const refreshed = '这段文字已更新，请保留原文并重新生成建议。';
      if (!isCurrent()) conflict(refreshed);
      accept.addEventListener('click', async () => {
        if (busy || stale || !selected.size) return;
        if (!isCurrent()) { conflict(refreshed); return; }
        busy = true;
        main.inert = true;
        modal.dataset.committing = "true";
        setButtonLoading(accept, true, '写入中…');
        try {
          const saved = await api(url + '/accept', {
            method: 'POST', body: { ticket: res.ticket, selected: changes.filter(i => selected.has(i)) },
          });
          delete modal.dataset.committing;
          if (!closed) closeModal(saved);
        } catch (err) {
          if (closed) return;
          busy = false;
          delete modal.dataset.committing;
          main.inert = false;
          setButtonLoading(accept, false);
          conflict(err.message, err.code !== 'invalid_selection' && !!err.status && err.status < 500);
        }
      });
    }).catch((err) => { if (!closed) fail(errorMessage(err)); });
  });
}

export function editNote(seg, location, onSaved) {
  const existing = seg.meta?.review_note;
  const version = seg.meta?.note_version || 0;
  let closed = false;
  const modal = openModal(`
    <div class="modal-head"><div><div class="review-location">${icon('message',16)} ${esc(location)}</div><h2>段落批注</h2></div>${close}</div>
    <div class="modal-body">
      <label class="field">
        <span>记录待核对的问题或修改思路</span>
        <textarea id="note-draft" rows="5" maxlength="2000" autofocus placeholder="例如，核对本段样本量与表 2 是否一致"></textarea>
      </label>
      <div class="review-caption">${icon('lock',15)} 仅保存在本机和 JSON 备份中，不进入模型提示或正文导出。</div>
      <div class="form-error" hidden role="alert"></div>
    </div>
    <div class="modal-foot">
      ${existing ? `<button class="icon-btn" data-note="remove" title="删除批注" aria-label="删除批注">${icon('trash', 17)}</button>
         <button class="btn btn-outline" data-note="resolve">${existing.resolved ? '重新打开' : '标为已解决'}</button>` : '<button class="btn btn-outline" data-close>取消</button>'}
      <button class="btn btn-primary" data-note="save">保存批注</button>
    </div>`, { className: 'note-modal', onClose() { closed = true; } });
  const input = modal.querySelector('#note-draft');
  const error = modal.querySelector('.form-error');
  input.value = existing?.text || '';
  modal.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-note]');
    if (!b) return;
    const action = b.dataset.note;
    if (action === 'remove') {
      b.dataset.note = 'delete';
      b.className = 'btn btn-danger';
      b.textContent = '确认删除';
      return;
    }
    const text = action === 'delete' ? '' : input.value.trim();
    if (action !== 'delete' && !text) { input.focus(); toast('请先填写批注', 'info'); return; }
    const resolved = action === 'resolve' ? !existing.resolved : !!existing?.resolved;
    const buttons = modal.querySelectorAll('[data-note]');
    buttons.forEach((btn) => { btn.disabled = true; });
    try {
      const ev = await api(`/segments/${seg.id}/note`, { method: 'PUT', body: { version, text, resolved } });
      onSaved(ev);
      if (!closed) closeModal();
      toast(text ? '批注已保存' : '批注已删除', 'success');
    } catch (err) {
      if (closed) return;
      error.hidden = false;
      error.textContent = errorMessage(err);
      buttons.forEach((btn) => { btn.disabled = false; });
    }
  });
}
