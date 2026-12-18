// PaperWeave SPA shell: routing, settings/import/export/profile modals, actions.
import { api, ApiError } from './api.js';
import {
  icon, brandMark, esc, toast, openModal, closeModal, modalIsOpen, confirmDialog,
  initModalRoot, setButtonLoading, formatBytes, prettyTitle, PROVIDERS, STATUS_META, FORMAT_META,
} from './ui.js';
import { mountLibrary } from './library.js';
import { snapshotTime } from './snapshots.js';
import { mountWorkspace } from './workspace.js';

const App = {
  settings: null,
  view: null,
  library: null,
  workspace: null,
  libraryState: { query: '', filter: 'all', sort: 'updated' },
};

const appEl = document.getElementById('app');

const actions = {
  navigate(hash) {
    if (location.hash === hash) route();
    else location.hash = hash;
  },
  async backToLibrary() {
    if (App.workspace) await App.workspace.beforeLeave();
    if (location.hash === '#/library' || !location.hash) route();
    else location.hash = '#/library';
  },
  getSettings() { return App.settings; },
  async reloadSettings() {
    App.settings = await api('/settings');
    if (App.workspace && App.workspace.onSettingsUpdated) App.workspace.onSettingsUpdated(App.settings);
    return App.settings;
  },
  openSettings(onSaved) { openSettingsModal(onSaved); },
  openImport(file) { openImportModal(file); },
  openExport(paper, segments, qa, onReviewQa) { openExportModal(paper, segments, qa, onReviewQa); },
  openPaperModal(paper, onSaved, opts = {}) { openPaperModal(paper, onSaved, opts); },
  async deletePaper(paper, onDeleted) {
    const ok = await confirmDialog({
      title: '删除这篇论文？',
      message: `将永久删除《${prettyTitle(paper.title) || '未命名论文'}》及其全部双语段落、批注、术语表、修订记录和整篇快照，无法恢复。`,
      confirmText: '永久删除',
      danger: true,
    });
    if (!ok) return false;
    try {
      await api('/papers/' + paper.id, { method: 'DELETE' });
      toast('论文已删除', 'success');
      if (onDeleted) onDeleted();
      return true;
    } catch (err) {
      toast(err.message || '删除失败', 'error');
      return false;
    }
  },
  async duplicatePaper(paper, onCreated) {
    try {
      const res = await api('/papers/' + paper.id + '/duplicate', { method: 'POST' });
      toast('已创建副本', 'success');
      if (onCreated) onCreated(res.paper);
      return res.paper;
    } catch (err) {
      toast(err.message || '创建副本失败', 'error');
      return null;
    }
  },
};

// ---------------------------------------------------------------------------
// Routing
// ---------------------------------------------------------------------------

function parseRoute() {
  const hash = location.hash || '#/library';
  const m = hash.match(/^#\/paper\/([A-Za-z0-9_-]+)/);
  if (m) return { view: 'workspace', paperId: m[1] };
  return { view: 'library' };
}

async function route() {
  const r = parseRoute();
  // Tear down previous workspace.
  if (App.workspace && (r.view !== 'workspace' || App.workspace.paperId !== r.paperId)) {
    try { App.workspace.destroy(); } catch { /* noop */ }
    App.workspace = null;
  }
  if (App.library) {
    try { App.library.destroy(); } catch { /* noop */ }
    App.library = null;
  }
  closeModal();
  if (r.view === 'library') {
    document.title = '论文库 · 纸间 PaperWeave';
    App.view = 'library';
    App.library = mountLibrary(appEl, {
      actions,
      state: App.libraryState,
      getSettings: () => App.settings,
    });
  } else {
    document.title = '精修工作台 · 纸间 PaperWeave';
    App.view = 'workspace';
    App.workspace = await mountWorkspace(appEl, r.paperId, {
      actions,
      getSettings: () => App.settings,
    });
  }
}

// ---------------------------------------------------------------------------
// Settings modal
// ---------------------------------------------------------------------------

function openSettingsModal(onSaved) {
  const s = App.settings || {};
  let provider = s.provider || 'deepseek';
  let clearKey = false;
  const styles = s.styles || [];
  const styleOptions = styles.map((st) => `<option value="${esc(st.key)}" ${st.key === s.style_preset ? 'selected' : ''}>${esc(st.label)}</option>`).join('');
  const initialStyle = styles.find((x) => x.key === s.style_preset) || styles[0] || { desc: '' };
  const providerBtns = PROVIDERS.map((p) => `
    <button type="button" class="provider-btn ${p.key === provider ? 'active' : ''}" data-provider="${p.key}" title="${esc(p.hint)}">
      <span class="provider-mono">${esc(p.mono)}</span><span class="provider-name">${esc(p.name)}</span>
    </button>`).join('');
  const keyHint = s.has_api_key
    ? `已保存密钥 ${esc(s.api_key_hint || '••••')}${s.key_source === 'env' ? '（来自环境变量）' : '（仅保存在本机）'}，更换 API 地址时需填写新密钥或清除旧密钥。`
    : '密钥明文保存在本机 settings.json，调用时发送给所选服务商。可改用环境变量。';
  const html = `
    <div class="modal-head settings-head">
      <div>
        <div class="eyebrow eyebrow-teal">MODEL &amp; PREFERENCES</div>
        <h2>模型与同步设置</h2>
        <p>接入任意 OpenAI 兼容接口。设置只保存在这台设备上。</p>
      </div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x', 20)}</button>
    </div>
    <div class="modal-body settings-body">
      <section class="settings-section">
        <div class="sec-head"><h3>模型服务</h3><span class="sec-aside">${icon('shield', 14)} OpenAI 兼容 API</span></div>
        <div class="provider-grid">${providerBtns}</div>
        <div class="ocgo-panel" id="ocgo-panel" hidden>
          <div class="ocgo-head"><span class="ocgo-badge">${icon('sparkles', 14)} OpenCode Go 套餐模型</span><span class="ocgo-note" id="ocgo-note"></span></div>
          <select id="ocgo-model-select" aria-label="OpenCode Go 套餐模型目录"></select>
          <small>套餐可用模型列表来自 OpenCode Go 公开模型目录；选中后会自动填入下方「模型名称」，也可以直接手动填写模型 ID。切换模型后建议点一次「测试连接」。</small>
        </div>
        <div class="form-grid two">
          <label class="field"><span>API Base URL</span>
            <input id="set-base-url" type="url" value="${esc(s.base_url || '')}" placeholder="https://api.deepseek.com/v1" spellcheck="false" autocomplete="off">
            <small>一般以 <code>/v1</code> 结尾；也可直接填完整的 <code>/chat/completions</code> 地址。</small>
          </label>
          <label class="field"><span>模型名称</span>
            <input id="set-model" type="text" value="${esc(s.model || '')}" placeholder="deepseek-chat" spellcheck="false" autocomplete="off">
            <small id="provider-hint" class="field-hint">${esc((PROVIDERS.find((p) => p.key === provider) || {}).hint || '')}</small>
          </label>
        </div>
        <label class="field"><span>API Key <em id="key-source-tag">${s.key_source === 'env' ? '环境变量' : (s.has_api_key ? '已保存' : '未配置')}</em></span>
          <div class="input-with-btn">
            <input id="set-api-key" type="password" placeholder="${s.has_api_key ? '留空保持现有密钥不变' : 'sk-…'}" autocomplete="new-password" spellcheck="false">
            <button type="button" class="btn btn-ghost btn-sm input-tail-btn" id="btn-toggle-key">${icon('eye', 15)} 显示</button>
          </div>
          <div class="field-foot"><small id="key-hint">${keyHint}</small>${s.has_api_key && s.key_source === 'settings' ? `<button type="button" class="link-btn danger" id="btn-clear-key">清除本机密钥</button>` : ''}</div>
        </label>
        <div class="test-row">
          <button type="button" class="btn btn-outline btn-sm" id="btn-test">${icon('zap', 15)} 测试连接</button>
          <span id="test-result" class="test-result" role="status"></span>
        </div>
      </section>
      <section class="settings-section">
        <div class="sec-head"><h3>翻译与同步</h3><span class="sec-aside">AUTO SYNC</span></div>
        <div class="form-grid two">
          <label class="field"><span>学术风格预设</span>
            <select id="set-style">${styleOptions}</select>
            <small id="style-desc">${esc(initialStyle.desc || '')}</small>
          </label>
          <label class="field"><span>并行翻译数 <b id="conc-val">${esc(s.concurrency ?? 3)}</b> 路</span>
            <input type="range" id="set-concurrency" min="1" max="6" step="1" value="${esc(s.concurrency ?? 3)}">
            <small>全文翻译时同时请求的段落数，越大越快，也越容易触发限流。</small>
          </label>
          <label class="field"><span>停止输入后同步延迟 <b id="delay-val">${((s.sync_delay_ms ?? 600) / 1000).toFixed(1)} 秒</b></span>
            <input type="range" id="set-delay" min="300" max="2000" step="50" value="${esc(s.sync_delay_ms ?? 600)}">
            <small>在编辑器里停止输入约 0.3 秒保存后，再等待这段时间自动翻译另一侧。</small>
          </label>
          <label class="field"><span>上下文段落数 <b id="ctx-val">${esc(s.context_paragraphs ?? 1)}</b> 段</span>
            <input type="range" id="set-context" min="0" max="2" step="1" value="${esc(s.context_paragraphs ?? 1)}">
            <small>翻译时参考前后各 N 段，帮助衔接与术语一致。</small>
          </label>
          <label class="field"><span>改写温度 <b id="temp-val">${Number(s.temperature ?? 0.25).toFixed(2)}</b></span>
            <input type="range" id="set-temp" min="0" max="1" step="0.05" value="${esc(s.temperature ?? 0.25)}">
            <small>越低越稳定；自然化改写建议 0.2–0.4。</small>
          </label>
          <div class="field switch-field">
            <div><span>自动同步译文</span><small>关闭后，改动只标记为待同步；点击段落中央的同步徽标即可手动翻译。</small></div>
            <label class="switch"><input type="checkbox" id="set-auto-sync" ${s.auto_sync !== false ? 'checked' : ''}><span class="switch-track"></span></label>
          </div>
        </div>
        <label class="field"><span>全局写作偏好（可选）</span>
          <textarea id="set-custom-style" rows="2" maxlength="2400" placeholder="例如：保留第一人称复数；避免被动语态；不改变作者原有的 hedging 强度；专有名词保留英文。">${esc(s.custom_style || '')}</textarea>
        </label>
      </section>
      <div class="settings-footnote">${icon('lock', 14)}<span>翻译、改写与术语提取会向所选服务发送相关正文、术语及写作偏好。段落批注仅保存在本机，JSON 备份也包含批注。</span></div>
    </div>
    <div class="modal-foot">
      <button type="button" class="btn btn-ghost" data-close>取消</button>
      <button type="button" class="btn btn-primary" id="btn-save-settings">${icon('save', 16)} 保存设置</button>
    </div>`;
  const modal = openModal(html, { className: 'settings-modal' });
  if (!modal) return;
  const $ = (sel) => modal.querySelector(sel);
  const baseInput = $('#set-base-url');
  const modelInput = $('#set-model');
  const keyInput = $('#set-api-key');
  const testResult = $('#test-result');
  const baseKeyHint = keyHint;
  const ocgoPanel = $('#ocgo-panel');
  const ocgoSelect = $('#ocgo-model-select');
  const ocgoNote = $('#ocgo-note');
  let ocgoSeq = 0;

  const syncOcgoCustomOption = () => {
    if (!ocgoSelect || ocgoSelect.disabled) return;
    const v = modelInput.value.trim();
    const options = [...ocgoSelect.options];
    if (v && options.some((o) => o.value === v && o.value !== '')) {
      ocgoSelect.value = v;
      return;
    }
    let custom = ocgoSelect.querySelector('option[data-custom="1"]');
    if (!custom) {
      custom = document.createElement('option');
      custom.dataset.custom = '1';
      custom.value = '';
      ocgoSelect.insertBefore(custom, ocgoSelect.firstChild);
    }
    custom.textContent = `自定义 / 当前模型：${v || '（未填写）'}`;
    ocgoSelect.value = '';
  };

  async function loadOcgoModels() {
    if (!ocgoPanel) return;
    if (provider !== 'opencode_go') { ocgoPanel.hidden = true; return; }
    ocgoPanel.hidden = false;
    const seq = ++ocgoSeq;
    ocgoSelect.disabled = true;
    ocgoSelect.innerHTML = '<option value="">正在读取 OpenCode Go 模型列表…</option>';
    ocgoNote.textContent = '';
    try {
      const res = await api('/providers/opencode-go/models');
      if (seq !== ocgoSeq || provider !== 'opencode_go') return;
      const models = res.models || [];
      ocgoSelect.innerHTML = models.map((m) => `<option value="${esc(m.id)}">${esc(m.name)}${m.featured ? ' · 推荐' : ''} — ${esc(m.id)}</option>`).join('');
      ocgoSelect.disabled = models.length === 0;
      ocgoNote.textContent = `${res.source === 'live' ? '实时目录' : '离线备用目录'} · ${models.length} 个模型`;
      if (!modelInput.value.trim() && models.length) {
        const def = (res.default_model && models.some((m) => m.id === res.default_model)) ? res.default_model : models[0].id;
        modelInput.value = def;
      }
      const next = modelInput.value.trim();
      if (next && models.some((m) => m.id === next)) ocgoSelect.value = next;
      else syncOcgoCustomOption();
    } catch (err) {
      if (seq !== ocgoSeq) return;
      ocgoSelect.disabled = true;
      ocgoSelect.innerHTML = '<option value="">无法读取模型目录，请直接在下方填写模型 ID</option>';
      ocgoNote.textContent = '读取失败';
    }
  }

  modal.querySelectorAll('.provider-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.dataset.provider;
      provider = key;
      modal.querySelectorAll('.provider-btn').forEach((b) => b.classList.toggle('active', b === btn));
      const p = PROVIDERS.find((x) => x.key === key);
      if (p) {
        $('#provider-hint').textContent = p.hint;
        if (p.base_url) baseInput.value = p.base_url;
        if (p.model) modelInput.value = p.model;
      }
      testResult.textContent = '';
      testResult.className = 'test-result';
      const kh = $('#key-hint');
      if (kh) {
        if (!s.has_api_key && key === 'opencode_go') kh.textContent = '填写 OpenCode API Key（需有有效的 Go 套餐订阅）；Key 只保存在本机。';
        else if (!s.has_api_key) kh.textContent = baseKeyHint;
      }
      keyInput.placeholder = key === 'opencode_go'
        ? (s.has_api_key ? '留空保持现有密钥不变' : '粘贴 OpenCode Go 的 API Key')
        : (s.has_api_key ? '留空保持现有密钥不变' : 'sk-…');
      loadOcgoModels();
    });
  });

  ocgoSelect.addEventListener('change', () => {
    if (ocgoSelect.value) {
      modelInput.value = ocgoSelect.value;
      testResult.textContent = '';
      testResult.className = 'test-result';
    } else if (provider === 'opencode_go') {
      modelInput.focus();
    }
  });
  modelInput.addEventListener('input', () => {
    if (provider !== 'opencode_go' || ocgoSelect.disabled) return;
    syncOcgoCustomOption();
    testResult.textContent = '';
    testResult.className = 'test-result';
  });
  if (provider === 'opencode_go') loadOcgoModels();

  $('#btn-toggle-key').addEventListener('click', () => {
    const show = keyInput.type === 'password';
    keyInput.type = show ? 'text' : 'password';
    $('#btn-toggle-key').innerHTML = `${icon(show ? 'eyeOff' : 'eye', 15)} ${show ? '隐藏' : '显示'}`;
  });
  keyInput.addEventListener('input', () => {
    if (keyInput.value.trim()) { clearKey = false; }
  });
  const clearBtn = $('#btn-clear-key');
  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      clearKey = true;
      keyInput.value = '';
      keyInput.placeholder = '保存后将清除本机已保存的密钥';
      $('#key-hint').textContent = '保存设置后将清除本机保存的 API Key；环境变量中的密钥不受影响。';
      toast('保存设置后将清除本机密钥', 'info');
    });
  }

  const styleSelect = $('#set-style');
  styleSelect.addEventListener('change', () => {
    const st = styles.find((x) => x.key === styleSelect.value);
    $('#style-desc').textContent = st ? st.desc : '';
  });
  const bindRange = (id, labelId, fmt) => {
    const el = $(id);
    el.addEventListener('input', () => { $(labelId).textContent = fmt(el.value); });
  };
  bindRange('#set-concurrency', '#conc-val', (v) => v);
  bindRange('#set-delay', '#delay-val', (v) => `${(Number(v) / 1000).toFixed(1)} 秒`);
  bindRange('#set-context', '#ctx-val', (v) => v);
  bindRange('#set-temp', '#temp-val', (v) => Number(v).toFixed(2));

  const formValues = () => ({
    provider,
    base_url: baseInput.value.trim(),
    model: modelInput.value.trim(),
    temperature: Number($('#set-temp').value),
    concurrency: Number($('#set-concurrency').value),
    context_paragraphs: Number($('#set-context').value),
    sync_delay_ms: Number($('#set-delay').value),
    auto_sync: $('#set-auto-sync').checked,
    style_preset: styleSelect.value,
    custom_style: $('#set-custom-style').value.trim(),
  });

  const testBtn = $('#btn-test');
  testBtn.addEventListener('click', async () => {
    testResult.className = 'test-result';
    testResult.textContent = '';
    const vals = formValues();
    if (!vals.base_url || !vals.model) {
      testResult.className = 'test-result error';
      testResult.textContent = '请先填写 Base URL 和模型名称';
      return;
    }
    const payload = { ...vals };
    const typed = keyInput.value.trim();
    if (typed) payload.api_key = typed;
    setButtonLoading(testBtn, true, '正在连接…');
    try {
      const res = await api('/settings/test', { method: 'POST', body: payload });
      testResult.className = 'test-result ok';
      testResult.innerHTML = `${icon('checkCircle', 15)} 连接成功 · ${res.latency_ms} ms · ${esc(res.model)}${res.reply ? ` · 回复「${esc(res.reply)}」` : ''}`;
    } catch (err) {
      testResult.className = 'test-result error';
      testResult.innerHTML = `${icon('alertCircle', 15)} ${esc(err.message || '连接失败')}`;
    } finally {
      if (testBtn.isConnected) setButtonLoading(testBtn, false);
    }
  });

  $('#btn-save-settings').addEventListener('click', async () => {
    const vals = formValues();
    if (!vals.base_url) { toast('请填写 API Base URL', 'warn'); baseInput.focus(); return; }
    if (!/^https?:\/\//i.test(vals.base_url)) { toast('Base URL 应以 http:// 或 https:// 开头', 'warn'); baseInput.focus(); return; }
    if (!vals.model) { toast('请填写模型名称', 'warn'); modelInput.focus(); return; }
    const payload = { ...vals };
    const typed = keyInput.value.trim();
    if (typed) payload.api_key = typed;
    else if (clearKey) payload.clear_api_key = true;
    const btn = $('#btn-save-settings');
    setButtonLoading(btn, true, '保存中…');
    try {
      const res = await api('/settings', { method: 'POST', body: payload });
      App.settings = res;
      closeModal();
      toast('设置已保存', 'success');
      if (App.workspace && App.workspace.onSettingsUpdated) App.workspace.onSettingsUpdated(res);
      if (onSaved) onSaved(res);
    } catch (err) {
      toast(err.message || '保存失败', 'error');
      if (btn.isConnected) setButtonLoading(btn, false);
    }
  });
}

// ---------------------------------------------------------------------------
// Import modal
// ---------------------------------------------------------------------------

const IMPORT_EXTS = ['.pdf', '.docx', '.tex', '.md', '.markdown', '.txt'];

function openImportModal(initialFile) {
  const configured = !!(App.settings && App.settings.configured);
  let file = null;
  const html = `
    <div class="modal-head">
      <div>
        <div class="eyebrow eyebrow-teal">IMPORT PAPER</div>
        <h2>导入一篇论文</h2>
        <p>解析为按段落对齐的双语工作稿；原文件会原样备份在本地。</p>
      </div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x', 20)}</button>
    </div>
    <div class="modal-body">
      <div class="dropzone" id="import-dropzone" tabindex="0" role="button" aria-label="选择论文文件">
        <input type="file" id="import-file" hidden accept=".pdf,.docx,.tex,.md,.markdown,.txt">
        <div class="dropzone-empty" id="dz-empty">
          <span class="dz-icon">${icon('upload', 26)}</span>
          <strong>拖入论文文件，或点击选择</strong>
          <span class="dz-sub">支持 PDF · DOCX · LaTeX (.tex) · Markdown · TXT，最大 40 MB</span>
        </div>
        <div class="dropzone-file" id="dz-file" hidden></div>
      </div>
      <div class="import-grid">
        <label class="field"><span>显示标题（可选）</span>
          <input type="text" id="import-title" maxlength="300" placeholder="留空则自动识别论文标题">
        </label>
        <label class="check-row ${configured ? '' : 'disabled'}">
          <input type="checkbox" id="import-auto" ${configured ? 'checked' : 'disabled'}>
          <span class="check-box">${icon('check', 13)}</span>
          <span class="check-text"><strong>导入后自动翻译全文</strong><small>${configured ? '使用已配置的模型并发生相应 API 费用，可随时在右上角取消。' : '需先配置模型 API；导入后可手动点击「翻译待同步」。'}</small></span>
        </label>
      </div>
      <div class="form-error" id="import-error" hidden></div>
      <div class="import-note">${icon('info', 15)}<span>PDF 会按文本结构重建段落，复杂图表和版式可能需要手动校对；LaTeX 单文件中的公式、图表、参考文献等会被锁定保护并原样导出。多文件 <code>\\input</code> 项目请先合并，或改传 PDF。</span></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-ghost" data-close>取消</button>
      <button class="btn btn-primary" id="btn-do-import" disabled>${icon('upload', 16)} 开始导入</button>
    </div>`;
  const modal = openModal(html, { className: 'import-modal' });
  if (!modal) return;
  const $ = (s) => modal.querySelector(s);
  const dz = $('#import-dropzone');
  const fileInput = $('#import-file');
  const dzEmpty = $('#dz-empty');
  const dzFile = $('#dz-file');
  const errBox = $('#import-error');
  const btn = $('#btn-do-import');

  const setError = (msg) => {
    if (!msg) { errBox.hidden = true; errBox.textContent = ''; return; }
    errBox.hidden = false;
    errBox.innerHTML = `${icon('alertCircle', 15)} <span>${esc(msg)}</span>`;
  };
  const setFile = (f) => {
    if (!f) return;
    const ext = (f.name.match(/\.[^.]+$/) || [''])[0].toLowerCase();
    if (!IMPORT_EXTS.includes(ext)) { setError(`不支持的文件类型 ${ext || '（未知）'}。请选择 PDF、DOCX、.tex、Markdown 或 TXT。`); return; }
    if (f.size > 40 * 1024 * 1024) { setError('文件超过 40 MB 限制，请压缩或拆分后再导入。'); return; }
    if (f.size === 0) { setError('这个文件是空的。'); return; }
    file = f;
    setError('');
    dz.classList.add('has-file');
    dzEmpty.hidden = true;
    dzFile.hidden = false;
    dzFile.innerHTML = `<span class="dz-file-icon">${icon('fileText', 26)}</span><span class="dz-file-meta"><strong>${esc(f.name)}</strong><small>${formatBytes(f.size)} · 点击或拖入可更换文件</small></span><span class="dz-change">更换</span>`;
    btn.disabled = false;
  };
  setFile(initialFile);
  const clearFile = () => {
    file = null;
    btn.disabled = true;
    dz.classList.remove('has-file');
    dzEmpty.hidden = false;
    dzFile.hidden = true;
    fileInput.value = '';
  };

  dz.addEventListener('click', (e) => {
    fileInput.click();
  });
  dz.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); } });
  fileInput.addEventListener('change', () => { if (fileInput.files && fileInput.files[0]) setFile(fileInput.files[0]); });
  ['dragenter', 'dragover'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); e.stopPropagation(); dz.classList.add('dragging'); }));
  ['dragleave', 'dragend'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove('dragging'); }));
  dz.addEventListener('drop', (e) => {
    e.preventDefault(); e.stopPropagation();
    dz.classList.remove('dragging');
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) setFile(f);
  });

  btn.addEventListener('click', async () => {
    if (!file) return;
    setError('');
    const fd = new FormData();
    fd.append('file', file);
    fd.append('title', $('#import-title').value.trim());
    fd.append('auto_translate', $('#import-auto').checked && configured ? 'true' : 'false');
    fd.append('status', 'polishing');
    setButtonLoading(btn, true, '正在解析文档…');
    try {
      const res = await api('/papers/import', { method: 'POST', body: fd });
      const paper = res.paper;
      const pending = res.job ? res.job.total : 0;
      closeModal();
      toast(res.job ? `已导入并开始翻译 ${pending} 个段落` : '论文已导入，可开始精修', 'success');
      actions.navigate(`#/paper/${paper.id}`);
    } catch (err) {
      setError(err.message || '导入失败');
      if (btn.isConnected) setButtonLoading(btn, false);
    }
  });
}

// ---------------------------------------------------------------------------
// Export modal
// ---------------------------------------------------------------------------

const EXPORT_FORMATS = [
  { key: 'docx', label: 'Word 文档', ext: '.docx', desc: '排版整洁，可继续批注或提交', ico: 'fileText', tag: '推荐' },
  { key: 'pdf', label: 'PDF', ext: '.pdf', desc: '本地排版，适合阅读与打印', ico: 'bookOpen' },
  { key: 'tex', label: 'LaTeX 源码', ext: '.tex', desc: '按原导言区重建的单文件 .tex', ico: 'layers' },
  { key: 'md', label: 'Markdown', ext: '.md', desc: '纯文本，便于版本管理与分享', ico: 'quote' },
  { key: 'txt', label: '纯文本', ext: '.txt', desc: '无格式文本，方便快速取用', ico: 'list' },
  { key: 'json', label: '项目备份', ext: '.json', desc: '含段落、批注、术语与修订', ico: 'shield' },
];

function openExportModal(paper, segments, qa = null, onReviewQa = null) {
  const openNotes = segments.filter((s) => s.meta?.review_note && !s.meta.review_note.resolved).length;
  let format = 'docx';
  let lang = 'bi';
  let busy = false;
  const visible = (segments || []).filter((s) => s.kind !== 'locked' && !(s.meta || {}).hidden && s.kind !== 'title');
  const cards = EXPORT_FORMATS.map((f) => `
    <button type="button" class="export-card ${f.key === format ? 'selected' : ''}" data-format="${f.key}">
      <span class="export-ico">${icon(f.ico, 20)}</span>
      <span class="export-name">${esc(f.label)}${f.tag ? `<em>${esc(f.tag)}</em>` : ''}</span>
      <span class="export-desc">${esc(f.desc)}</span>
      <span class="export-check">${icon('check', 13)}</span>
    </button>`).join('');
  const html = `
    <div class="modal-head">
      <div>
        <div class="eyebrow eyebrow-teal">EXPORT</div>
        <h2>导出论文</h2>
        <p class="export-sub">${icon('fileText', 14)} ${esc(prettyTitle(paper.title) || '未命名论文')}</p>
      </div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x', 20)}</button>
    </div>
    <div class="modal-body">
      <div class="field-label-row"><span class="field-label">导出格式</span></div>
      <div class="export-grid">${cards}</div>
      <div id="export-lang-section">
        <div class="field-label-row"><span class="field-label">语言版本</span><span class="field-label-hint" id="lang-hint"></span></div>
        <div class="segmented lang-seg" id="export-lang">
          <button type="button" data-lang="en">${icon('globe', 14)} 英文稿</button>
          <button type="button" data-lang="zh">中文稿</button>
          <button type="button" data-lang="bi" class="active">双语对照</button>
        </div>
      </div>
      <div id="word-options">
        <label class="track-label"><input type="checkbox" id="word-track">导出 Word 原生修订<span>可在 Word 中接受或拒绝修改</span></label>
        <div id="baseline-select" hidden>
          <label class="field"><span>对比基准</span><select id="word-baseline">
            <option value="source">原稿 · 导入原文与初始译文</option>
          </select></label>
          <small id="baseline-hint" role="status"></small>
        </div>
      </div>
      <div class="export-note" id="export-note"></div>
      ${openNotes ? `<div class="export-notes">${icon('message',15)} ${openNotes} 条批注待处理
        <button type="button" class="link-btn" id="show-notes">查看批注 ${icon('chevronRight',14)}</button></div>` : ''}
      ${qa && qa.summary && qa.status ? `<div class="export-qa qa-${esc(qa.status.key || 'pass')}" id="export-qa">
        <span class="eq-ico">${icon(qa.status.key === 'pass' ? 'checkCircle' : (qa.status.key === 'attention' ? 'alertTriangle' : 'alertCircle'), 18)}</span>
        <div class="eq-text"><strong>提交质检：${esc(qa.status.label || '')}</strong><span>${Number(qa.summary.errors || 0)} 项错误 · ${Number(qa.summary.warnings || 0)} 项提醒${qa.status.key !== 'pass' ? ' · 仍可导出，建议先复核' : ''}</span></div>
        ${qa.status.key !== 'pass' && typeof onReviewQa === 'function' ? `<button type="button" class="eq-btn" id="btn-export-review-qa">查看质检</button>` : ''}
      </div>` : ''}
      <div class="form-error" id="export-error" hidden></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-ghost" data-close>取消</button>
      <button class="btn btn-primary" id="btn-do-export">${icon('download', 16)} <span id="export-btn-label">导出双语对照 · Word 文档</span></button>
    </div>`;
  const modal = openModal(html, { className: 'export-modal' });
  if (!modal) return;
  const $ = (s) => modal.querySelector(s);
  $('#show-notes')?.addEventListener('click', () => {
    closeModal();
    onReviewQa?.('notes');
  });
  const noteEl = $('#export-note');
  const errEl = $('#export-error');
  const reviewQaBtn = $('#btn-export-review-qa');
  if (reviewQaBtn) {
    reviewQaBtn.addEventListener('click', () => {
      closeModal();
      if (typeof onReviewQa === 'function') onReviewQa();
    });
  }
  const langSection = $('#export-lang-section');
  const btn = $('#btn-do-export');

  const refresh = () => {
    modal.querySelectorAll('.export-card').forEach((c) => c.classList.toggle('selected', c.dataset.format === format));
    const fmt = EXPORT_FORMATS.find((x) => x.key === format);
    const isJson = format === 'json';
    const tracked = format === 'docx' && $('#word-track').checked;
    $('#word-options').hidden = format !== 'docx';
    $('#baseline-select').hidden = !tracked;
    langSection.style.display = isJson ? 'none' : '';
    modal.querySelectorAll('#export-lang button').forEach((b) => {
      const isBi = b.dataset.lang === 'bi';
      b.classList.toggle('active', b.dataset.lang === lang);
      b.disabled = format === 'tex' && isBi;
      b.title = format === 'tex' && isBi ? 'LaTeX 仅支持单一语言' : '';
    });
    if (format === 'tex' && lang === 'bi') lang = 'en';
    modal.querySelectorAll('#export-lang button').forEach((b) => b.classList.toggle('active', b.dataset.lang === lang));
    $('#lang-hint').textContent = format === 'tex' ? 'LaTeX 仅支持单语言导出' : '修改稿与译文均可导出';
    let text = '';
    if (isJson) {
      text = '导出当前稿的元数据、双语段落、批注、术语表与修订记录。仅用于归档，不含快照、附件或 API Key。';
    } else if (tracked) {
      text = '修订稿包含被删原文。导出的是基准到当前稿的文字变化，批注和图片不标记修订。分享前请检查敏感内容。';
    } else if (format === 'docx') {
      if (lang === 'bi') text = '每个英文段落后紧跟中文译文：英文使用衬线体，中文以暖色底纹与左侧色条区分，方便导师审阅或对照阅读。标题层级可直接用于 Word 导航。';
      else if (lang === 'zh') text = '整洁的中文 Word 稿，方便继续批注与提交；缺失译文处会临时保留英文原文。';
      else text = '整洁的英文 Word 稿，保留锁定内容（参考文献、公式、表格）并标注原样区域。';
    } else if (format === 'pdf') {
      text = '由本地排版引擎生成 PDF。公式、图表等锁定环境会作为原样文本区域输出；推荐需要正式排版时使用 LaTeX 导出或双语 Word。';
    } else if (format === 'tex') {
      text = lang === 'zh'
        ? '按原导言区重建单文件 .tex，正文替换为中文稿，锁定环境原样保留。中文稿建议使用 XeLaTeX 编译，并确认导言区已加载 ctex 或 xeCJK。'
        : '按原导言区重建单文件 .tex，正文替换为英文当前稿；引用、公式、图表环境与 \\input 等结构命令原样保留。非 LaTeX 来源会生成通用 article 导言区。';
    } else if (format === 'md') {
      text = lang === 'bi' ? '英文段落在上，中文译文以引用块（>）紧随其后，适合纯文本阅读或放入知识库。' : '按标题层级输出为 Markdown，适合版本管理、分享或粘贴到其他工具。';
    } else {
      text = lang === 'bi' ? '英文段落后紧跟中文译文，段间空行分隔，适合快速复制或全文检索。' : '按段落输出为纯文本，不保留 Markdown 标记。';
    }
    let extra = '';
    if (!isJson) {
      let missing = 0;
      if (lang === 'zh') missing = visible.filter((s) => !(s.zh || '').trim() && (s.en || '').trim()).length;
      else if (lang === 'en') missing = visible.filter((s) => !(s.en || '').trim() && (s.zh || '').trim()).length;
      else missing = visible.filter((s) => !(s.zh || '').trim() && (s.en || '').trim()).length;
      if (missing > 0) {
        extra = ` 当前有 ${missing} 个段落缺少${lang === 'bi' ? '中文译文（双语稿中仅输出英文）' : (lang === 'zh' ? '中文译文（将临时使用英文原文）' : '英文译文（将临时使用中文原文）')}。`;
      }
    }
    noteEl.innerHTML = `${icon('info', 15)}<span>${esc(text + extra)}</span>`;
    const fmtLabel = tracked ? 'Word 修订稿' : (fmt ? fmt.label : '');
    let langLabel = lang === 'bi' ? '双语对照' : (lang === 'zh' ? '中文稿' : '英文稿');
    if (isJson) $('#export-btn-label').textContent = '导出项目备份';
    else $('#export-btn-label').textContent = `导出${langLabel} · ${fmtLabel}`;
  };

  $('#word-track').addEventListener('change', () => {
    refresh();
    if (!$('#word-track').checked) return;
    $('#baseline-hint').textContent = '正在读取快照…';
    api(`/papers/${paper.id}/snapshots`).then(({ snapshots }) => {
      const select = $('#word-baseline');
      const previous = select.value;
      select.length = 1;
      snapshots.forEach(s => select.add(new Option(`${s.name} · ${snapshotTime(s)}`, s.id)));
      if (snapshots.some(s => s.id === previous)) select.value = previous;
      $('#baseline-hint').textContent = snapshots.length ? '' : '还没有快照。可从「修订 → 整篇快照」保存一个对比版本。';
    }).catch(() => { $('#baseline-hint').textContent = '快照读取失败，请确认服务已更新。'; });
  });
  modal.querySelectorAll('.export-card').forEach((c) => c.addEventListener('click', () => {
    format = c.dataset.format; errEl.hidden = true; refresh();
  }));
  modal.querySelectorAll('#export-lang button').forEach((b) => b.addEventListener('click', () => {
    if (b.disabled) return;
    lang = b.dataset.lang; errEl.hidden = true; refresh();
  }));
  refresh();

  btn.addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    errEl.hidden = true;
    const fmt = format, lng = format === 'json' ? 'en' : lang;
    setButtonLoading(btn, true, '正在生成文件…');
    try {
      const query = new URLSearchParams({ format: fmt, lang: lng });
      if (fmt === 'docx' && $('#word-track').checked) {
        query.set('tracked', '1');
        query.set('baseline', $('#word-baseline').value);
      }
      const res = await fetch(`/api/papers/${paper.id}/export?${query}`);
      if (!res.ok) {
        let msg = `导出失败（HTTP ${res.status}）`;
        try { const data = await res.json(); if (data && data.error) msg = data.error; } catch { /* noop */ }
        throw new Error(msg);
      }
      if (query.has('tracked') && res.headers.get('X-PaperWeave-Tracked') !== '1') {
        throw new Error('当前后台未生成 Word 修订稿，请先重启纸间服务并刷新页面。');
      }
      const blob = await res.blob();
      const cd = res.headers.get('Content-Disposition') || '';
      let filename = '';
      const m = cd.match(/filename\*=UTF-8''([^;]+)/i);
      if (m) { try { filename = decodeURIComponent(m[1].replace(/^"|"$/g, '')); } catch { filename = ''; } }
      if (!filename) {
        const f = EXPORT_FORMATS.find((x) => x.key === fmt);
        const safe = (paper.title || 'paper').replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 70) || 'paper';
        const suffix = fmt === 'json' ? '_backup' : (lng === 'bi' ? '_Bilingual' : (lng === 'zh' ? '_ZH' : '_EN'));
        filename = `${safe}${fmt === 'json' ? '' : suffix}.${fmt}`;
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = filename;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      const label = fmt === 'json' ? '项目备份' : (EXPORT_FORMATS.find((x) => x.key === fmt) || {}).label || fmt.toUpperCase();
      closeModal();
      toast(`已导出 ${label} · ${filename}`, 'success');
    } catch (err) {
      errEl.hidden = false;
      errEl.innerHTML = `${icon('alertCircle', 15)} <span>${esc(err.message || '导出失败')}</span>`;
      busy = false;
      if (btn.isConnected) setButtonLoading(btn, false);
      errEl.scrollIntoView({ block: 'nearest' });
      refresh();
    }
  });
}

// ---------------------------------------------------------------------------
// Paper profile modal (edit / create blank)
// ---------------------------------------------------------------------------

function openPaperModal(paper, onSaved, { create = false } = {}) {
  const isEdit = !!paper && !create;
  const v = paper || { title: '', authors: '', venue: '', status: 'draft', notes: '' };
  const statusOpts = Object.entries(STATUS_META).map(([k, m]) => `<option value="${k}" ${v.status === k ? 'selected' : ''}>${esc(m.label)}</option>`).join('');
  const html = `
    <div class="modal-head">
      <div>
        <div class="eyebrow eyebrow-teal">${isEdit ? 'PAPER PROFILE' : 'NEW MANUSCRIPT'}</div>
        <h2>${isEdit ? '论文信息与写作偏好' : '新建空白论文'}</h2>
        <p>${isEdit ? '标题和写作偏好可作为翻译与改写的上下文，发送给配置的模型。' : '创建一篇空白稿，之后可以直接在左右两侧输入英文或中文开始写作。'}</p>
      </div>
      <button class="icon-btn" data-close aria-label="关闭">${icon('x', 20)}</button>
    </div>
    <div class="modal-body">
      <label class="field"><span>论文标题 <em>必填</em></span>
        <input type="text" id="paper-title" maxlength="300" value="${esc(v.title || '')}" placeholder="例如：Beyond Fluency: Auditing Citation Faithfulness in LLM-Assisted Writing" autocomplete="off">
      </label>
      <div class="form-grid two">
        <label class="field"><span>作者</span><input type="text" id="paper-authors" maxlength="300" value="${esc(v.authors || '')}" placeholder="作者姓名，多作者用逗号分隔"></label>
        <label class="field"><span>目标期刊 / 会议</span><input type="text" id="paper-venue" maxlength="200" value="${esc(v.venue || '')}" placeholder="例如：ACL 2027 · 投稿中"></label>
      </div>
      <label class="field"><span>当前状态</span><select id="paper-status">${statusOpts}</select></label>
      <label class="field"><span>写作偏好 / 风格要求（可选）</span>
        <textarea id="paper-notes" rows="3" maxlength="5000" placeholder="例如：目标 ACL 主会；偏好简洁、克制的表达；保留作者原有的 hedging 强度；方法名保留英文原名；不要增加原文没有的贡献声明。">${esc(v.notes || '')}</textarea>
        <small>会随每次翻译与改写发送给模型，帮助保持全文语气与术语一致。</small>
      </label>
      <div class="form-error" id="paper-error" hidden></div>
    </div>
    <div class="modal-foot">
      <button class="btn btn-ghost" data-close>取消</button>
      <button class="btn btn-primary" id="btn-save-paper">${isEdit ? `${icon('save', 16)} 保存信息` : `${icon('plus', 16)} 创建并开始写作`}</button>
    </div>`;
  const modal = openModal(html, { className: 'paper-modal' });
  if (!modal) return;
  const $ = (s) => modal.querySelector(s);
  const titleInput = $('#paper-title');
  const errEl = $('#paper-error');
  const saveBtn = $('#btn-save-paper');
  const doSave = async () => {
    const title = titleInput.value.trim();
    if (!title) {
      errEl.hidden = false;
      errEl.innerHTML = `${icon('alertCircle', 15)} <span>请填写论文标题。</span>`;
      titleInput.focus();
      return;
    }
    errEl.hidden = true;
    const payload = {
      title,
      authors: $('#paper-authors').value.trim(),
      venue: $('#paper-venue').value.trim(),
      status: $('#paper-status').value,
      notes: $('#paper-notes').value.trim(),
    };
    setButtonLoading(saveBtn, true, isEdit ? '保存中…' : '创建中…');
    try {
      const res = isEdit
        ? await api('/papers/' + paper.id, { method: 'PATCH', body: payload })
        : await api('/papers', { method: 'POST', body: payload });
      closeModal();
      toast(isEdit ? '论文信息已更新' : '空白论文已创建', 'success');
      if (onSaved) onSaved(res, isEdit);
    } catch (err) {
      errEl.hidden = false;
      errEl.innerHTML = `${icon('alertCircle', 15)} <span>${esc(err.message || '保存失败')}</span>`;
      if (saveBtn.isConnected) setButtonLoading(saveBtn, false);
    }
  };
  saveBtn.addEventListener('click', doSave);
  titleInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); doSave(); } });
}

// ---------------------------------------------------------------------------
// Boot + global keys
// ---------------------------------------------------------------------------

window.addEventListener('error', (e) => {
  if (e && e.message) console.error('[PaperWeave]', e.message);
});

window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && modalIsOpen()) {
    e.preventDefault();
    closeModal(false);
  }
});

async function receiveClip() {
  const match = location.hash.match(/^#\/clip\/([a-p]{32})\/([a-f0-9-]{36})$/);
  if (!match) return;
  history.replaceState(null, '', '#/library');
  try {
    const clip = await window.chrome?.runtime?.sendMessage(match[1], { type: 'claim', id: match[2] });
    if (!clip || typeof clip.en !== 'string' || typeof clip.zh !== 'string') {
      throw new Error('摘录交接已过期，请从扩展重新发送。');
    }
    const { paper_id } = await api('/papers/clip', {
      method: 'POST', body: { title: clip.title, en: clip.en, zh: clip.zh },
    });
    history.replaceState(null, '', '#/paper/' + paper_id);
    toast('已保存为新稿，未启动模型翻译。', 'success');
  } catch {
    toast('未能接收摘录，请检查端口或在扩展中重新发送。', 'warn');
  }
}

async function boot() {
  initModalRoot();
  try {
    App.settings = await api('/settings');
  } catch (err) {
    appEl.innerHTML = `<div class="fatal-screen"><div class="fatal-card"><span class="fatal-ico">${icon('alertTriangle', 28)}</span><h2>无法连接本地服务</h2><p>${esc(err.message || '请确认 PaperWeave 正在运行。')}</p><button class="btn btn-primary" id="retry-boot">${icon('refresh', 16)} 重新加载</button></div></div>`;
    document.getElementById('retry-boot').onclick = () => location.reload();
    return;
  }
  // Static files may have been updated while an older local server is still running.
  api('/health').then(({ version }) => {
    if (/^1\.[0-5]\./.test(version || '')) {
      toast('后台仍是旧版。请在保存后重新启动纸间服务，再使用新版功能。', 'warn', { duration: 12000 });
    }
  }).catch(() => {});
  await receiveClip();
  window.addEventListener('hashchange', route);
  await route();
}

boot();
