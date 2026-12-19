// Shared UI primitives, icons, formatters and diff helpers.

const ICONS = {
  star: '<path d="m12 3 2.85 5.8 6.4.94-4.63 4.51 1.09 6.37L12 17.6l-5.71 3.02 1.09-6.37-4.63-4.51 6.4-.94Z"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
  expand: '<path d="M9 4H4v5M15 4h5v5M4 15v5h5M20 15v5h-5"/>',
  shrink: '<path d="M4 9h5V4M20 9h-5V4M9 20v-5H4M15 20v-5h5"/>',
  outline: '<rect x="3" y="4" width="18" height="16" rx="2.2"/><path d="M9 4v16"/>',
  swap: '<path d="M3 8h17l-4-4m5 12H4l4 4"/>',
  folder: '<path d="M3 7V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Zm0 3h18"/>',
  corner: '<path d="M6 18 18 6M6 6h12v12"/>',
  arrowLeft: '<path d="M19 12H5"/><path d="m12 19-7-7 7-7"/>',
  arrowRight: '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>',
  chevronRight: '<path d="m9 18 6-6-6-6"/>',
  chevronLeft: '<path d="m15 18-6-6 6-6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="m4 12.5 5 5L20 6.5"/>',
  checkCircle: '<circle cx="12" cy="12" r="9"/><path d="m8.2 12.3 2.6 2.6 5-5.4"/>',
  alertCircle: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.2"/><path d="M12 16.3v.2"/>',
  alertTriangle: '<path d="M10.3 3.7 2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.7a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4"/><path d="M12 16.8v.2"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.6v.2"/>',
  upload: '<path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16"/>',
  download: '<path d="M12 4v12"/><path d="m7 11 5 5 5-5"/><path d="M4 17v1.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V17"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
  settings: '<path d="M4 7h7M15 7h5M4 12h2M10 12h10M4 17h9M17 17h3"/><circle cx="13" cy="7" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="15" cy="17" r="2"/>',
  more: '<circle cx="5" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  trash: '<path d="M4 7h16"/><path d="M9 7V4.8A.8.8 0 0 1 9.8 4h4.4a.8.8 0 0 1 .8.8V7"/><path d="M6.5 7 7.4 19a1.5 1.5 0 0 0 1.5 1.4h6.2a1.5 1.5 0 0 0 1.5-1.4L17.5 7"/><path d="M10 11v5.5M14 11v5.5"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
  sparkles: '<path d="m12 3 1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3Z"/><path d="m19 15 .8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2Z"/><path d="m5 15 .6 1.4L7 17l-1.4.6L5 19l-.6-1.4L3 17l1.4-.6L5 15Z"/>',
  fileText: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h4"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/><path d="M12 15v2"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.6-4.3L4 8"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.6 4.3L20 16"/><path d="M20 20v-4h-4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
  history: '<path d="M3.5 12a8.5 8.5 0 1 0 2.7-6.2L3.5 8"/><path d="M3.5 3.8V8h4.2"/><path d="M12 7.5v5l3 1.8"/>',
  bookOpen: '<path d="M12 6.5C10.3 5 7.8 4.5 4.5 5v13c3.3-.5 5.8 0 7.5 1.5 1.7-1.5 4.2-2 7.5-1.5V5c-3.3-.5-5.8 0-7.5 1.5Z"/><path d="M12 6.5v13"/>',
  library: '<path d="M4 19.5V5.2A1.7 1.7 0 0 1 5.7 3.5h3.6A1.7 1.7 0 0 1 11 5.2v14.3"/><path d="M11 7h3.5A1.5 1.5 0 0 1 16 8.5v11"/><path d="m16 8 3.4-.9a1 1 0 0 1 1.2.7l1.2 10.4"/><path d="M3 19.5h19"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3c2.6 2.5 4 5.5 4 9s-1.4 6.5-4 9c-2.6-2.5-4-5.5-4-9s1.4-6.5 4-9Z"/>',
  pen: '<path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3Z"/><path d="m13.8 8.2 2.8 2.8"/><path d="M4 20h16" opacity=".35"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4Z"/>',
  eye: '<path d="M2.2 12S5.5 5.5 12 5.5 21.8 12 21.8 12 18.5 18.5 12 18.5 2.2 12 2.2 12Z"/><circle cx="12" cy="12" r="2.8"/>',
  eyeOff: '<path d="m3 3 18 18"/><path d="M10.6 5.8c.5-.1.9-.1 1.4-.1 6.5 0 9.8 6.3 9.8 6.3a17 17 0 0 1-2.7 3.5"/><path d="M6.2 6.7A16.7 16.7 0 0 0 2.2 12s3.3 6.5 9.8 6.5c1.6 0 3-.4 4.3-.9"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
  save: '<path d="M5 3.5h11L20 7.5V19a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 19V5A1.5 1.5 0 0 1 5.5 3.5Z"/><path d="M8 3.5V9h7V3.5"/><path d="M8 20.5v-6h8v6"/>',
  shield: '<path d="M12 3 4.5 6v5.2c0 4.5 3 8.2 7.5 9.8 4.5-1.6 7.5-5.3 7.5-9.8V6L12 3Z"/><path d="m8.6 12 2.4 2.4 4.4-4.6"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8.5-8.5"/><path d="m16 7 3 3"/><path d="m13.5 9.5 2 2"/>',
  zap: '<path d="M13 2.5 4.5 13.5H11L10 21.5l9-11.5h-6.4L13 2.5Z"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1" fill="currentColor" stroke="none"/><circle cx="4" cy="12" r="1" fill="currentColor" stroke="none"/><circle cx="4" cy="18" r="1" fill="currentColor" stroke="none"/>',
  loader: '<path d="M12 3a9 9 0 1 0 9 9" />',
  external: '<path d="M14 4h6v6"/><path d="m20 4-9 9"/><path d="M18 13.5V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4.5"/>',
  filter: '<path d="M4 6h16l-6.3 7.4v5.1l-3.4 1.7v-6.8L4 6Z"/>',
  sort: '<path d="M8 4v16M4.5 7.5 8 4l3.5 3.5"/><path d="M16 20V4M12.5 16.5 16 20l3.5-3.5"/>',
  message: '<path d="M20 14.5a2 2 0 0 1-2 2H9l-4 3.2v-3.2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2Z"/>',
  panel: '<rect x="3.5" y="4" width="17" height="16" rx="2.2"/><path d="M14.5 4v16"/>',
  target: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1" fill="currentColor" stroke="none"/>',
  quote: '<path d="M9.5 6.5H5.8A1.8 1.8 0 0 0 4 8.3v4.2a1.8 1.8 0 0 0 1.8 1.8h2.7v1.2c0 1.6-1 2.6-2.8 2.8"/><path d="M19.5 6.5h-3.7a1.8 1.8 0 0 0-1.8 1.8v4.2a1.8 1.8 0 0 0 1.8 1.8h2.7v1.2c0 1.6-1 2.6-2.8 2.8"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.6 9.2A2.5 2.5 0 0 1 12 7.5c1.4 0 2.5.9 2.5 2.2 0 1.7-2.2 1.9-2.2 3.5"/><path d="M12.2 16.5v.2"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12.5 9 5 9-5"/><path d="m3 16.5 9 5 9-5"/>',
  arrowUp: '<path d="M12 19V5"/><path d="m6 11 6-6 6 6"/>',
  dot: '<circle cx="12" cy="12" r="3" fill="currentColor" stroke="none"/>',
  wind: '<path d="M3 8h11a3 3 0 1 0-2.7-4.3"/><path d="M3 12h16a3 3 0 1 1-2.7 4.3"/><path d="M3 16h7a2.5 2.5 0 1 1-2.3 3.4"/>',
};

export function icon(name, size = 18, cls = '', stroke = 1.8) {
  const body = ICONS[name] || ICONS.dot;
  return `<svg class="icon ${cls}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

export function brandMark(size = 34) {
  return `<img class="brand-mark-svg" src="/static/favicon.svg" width="${size}" height="${size}" alt="">`;
}

export const PROVIDERS = [
  { key: 'opencode_go', name: 'OpenCode Go', mono: 'OG', base_url: 'https://opencode.ai/inference/go/openai/v1', model: 'deepseek-v4.1-flash', hint: 'OpenCode Go 套餐 · 使用订阅 API Key，套餐模型列表实时读取' },
  { key: 'deepseek', name: 'DeepSeek', mono: 'D', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', hint: '深度求索官方 API · 中文表达自然' },
  { key: 'qwen', name: '通义千问', mono: '通', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus', hint: '阿里云百炼 DashScope 兼容接口' },
  { key: 'kimi', name: 'Kimi', mono: 'K', base_url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k', hint: '月之暗面 Moonshot 开放平台' },
  { key: 'zhipu', name: '智谱 GLM', mono: 'G', base_url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash', hint: '智谱开放平台' },
  { key: 'openai', name: 'OpenAI', mono: 'O', base_url: 'https://api.openai.com/v1', model: 'gpt-4.1-mini', hint: 'OpenAI 官方接口' },
  { key: 'openrouter', name: 'OpenRouter', mono: 'R', base_url: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4.1-mini', hint: 'OpenRouter 聚合路由' },
  { key: 'siliconflow', name: '硅基流动', mono: 'S', base_url: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3', hint: 'SiliconFlow 托管模型' },
  { key: 'ollama', name: 'Ollama 本地', mono: 'L', base_url: 'http://localhost:11434/v1', model: 'qwen3:8b', hint: '本机模型，无需 API Key' },
  { key: 'custom', name: '自定义', mono: '自', base_url: '', model: '', hint: '任何 OpenAI 兼容的 /chat/completions 接口' },
];

export const STATUS_META = {
  draft: { label: '草稿', cls: 'draft' },
  polishing: { label: '精修中', cls: 'polishing' },
  review: { label: '审阅中', cls: 'review' },
  done: { label: '已完成', cls: 'done' },
};

export const FORMAT_META = {
  pdf: { label: 'PDF', cls: 'pdf' },
  docx: { label: 'DOCX', cls: 'docx' },
  tex: { label: 'LaTeX', cls: 'tex' },
  md: { label: 'MD', cls: 'md' },
  txt: { label: 'TXT', cls: 'txt' },
  blank: { label: '空白', cls: 'blank' },
};

export const ACTION_LABEL = {
  manual: '手动编辑',
  translate: '自动同步',
  humanize: '人工化重写',
  polish: '润色',
  restore: '恢复历史版本',
  snapshot: '按段恢复',
};

export function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

export function prettyTitle(value) {
  // Display-only cleanup for titles imported from LaTeX (line breaks and ~ ties).
  return String(value ?? '')
    .replace(/\\{2,}(?:\[[^\]]*\])?/g, ' ')
    .replace(/~/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function escapeRegExp(s) {
  return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export function formatNumber(n) {
  const num = Number(n || 0);
  return num.toLocaleString('zh-CN');
}

export function countEnWords(text) {
  const m = String(text || '').match(/[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*/g);
  return m ? m.length : 0;
}

export function countZhChars(text) {
  const m = String(text || '').match(/[\u4e00-\u9fff]/g);
  return m ? m.length : 0;
}

export function countZhWordsApprox(text) {
  const cjk = countZhChars(text);
  const latin = countEnWords(text);
  return Math.round(cjk / 1.62 + latin);
}

export function parseDate(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  return isNaN(d.getTime()) ? null : d;
}

export function relativeTime(iso) {
  const d = parseDate(iso);
  if (!d) return '';
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 45) return '刚刚';
  if (diff < 3600) return `${Math.max(1, Math.floor(diff / 60))} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 86400 * 7) return `${Math.floor(diff / 86400)} 天前`;
  const now = new Date();
  const md = `${d.getMonth() + 1}月${d.getDate()}日`;
  return d.getFullYear() === now.getFullYear() ? md : `${d.getFullYear()}年${md}`;
}

export function formatClock(iso) {
  const d = parseDate(iso);
  if (!d) return '';
  const now = new Date();
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  if (sameDay) return `${hh}:${mm}`;
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${hh}:${mm}`;
}

export function formatDateTime(iso) {
  const d = parseDate(iso);
  if (!d) return '';
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

// ---------------------------------------------------------------------------
// Toasts
// ---------------------------------------------------------------------------

const TOAST_ICON = { success: 'checkCircle', error: 'alertCircle', warn: 'alertTriangle', info: 'info' };

export function toast(message, type = 'info', opts = {}) {
  const root = document.getElementById('toast-root');
  if (!root) return null;
  while (root.children.length >= 3) root.firstElementChild.remove();
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.setAttribute('role', type === 'error' ? 'alert' : 'status');
  el.innerHTML = `<span class="toast-ico">${icon(TOAST_ICON[type] || 'info', 18)}</span><span class="toast-msg">${esc(message)}</span><button class="toast-x" aria-label="关闭">${icon('x', 15)}</button>`;
  const remove = () => {
    if (!el.isConnected) return;
    el.classList.remove('show');
    setTimeout(() => el.remove(), 220);
  };
  el.querySelector('.toast-x').addEventListener('click', remove);
  root.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  const duration = opts.duration ?? (type === 'error' ? 7000 : type === 'warn' ? 5600 : 3800);
  setTimeout(remove, duration);
  return el;
}

// ---------------------------------------------------------------------------
// Modals
// ---------------------------------------------------------------------------

let modalState = { open: false, onClose: null, lastFocus: null, confirming: false, confirmResolve: null };

function modalRoot() { return document.getElementById('modal-root'); }

export function openModal(html, { className = '', onClose = null } = {}) {
  const root = modalRoot();
  if (!root) return null;
  modalState.lastFocus = document.activeElement;
  modalState.onClose = onClose || null;
  root.innerHTML = `<div class="modal-backdrop" data-modal-backdrop><div class="modal ${className}" role="dialog" aria-modal="true" tabindex="-1">${html}</div></div>`;
  document.body.classList.add('modal-open');
  document.getElementById('app').inert = true;
  modalState.open = true;
  requestAnimationFrame(() => {
    const back = root.querySelector('.modal-backdrop');
    if (back) back.classList.add('show');
    const modal = root.querySelector('.modal');
    if (modal) {
      const focusable = modal.querySelector('[autofocus], input:not([type=hidden]):not([disabled]), textarea, select, button:not([data-close])');
      (focusable || modal).focus({ preventScroll: true });
    }
  });
  return root.querySelector('.modal');
}

export function closeModal(result) {
  const root = modalRoot();
  if (!root || !modalState.open || root.querySelector('[data-committing]')) return;
  const cb = modalState.onClose;
  const last = modalState.lastFocus;
  const resolve = modalState.confirmResolve;
  modalState.open = false;
  modalState.onClose = null;
  modalState.confirmResolve = null;
  modalState.confirming = false;
  const back = root.querySelector('.modal-backdrop');
  if (back) back.classList.remove('show');
  document.body.classList.remove('modal-open');
  document.getElementById('app').inert = false;
  setTimeout(() => {
    if (!modalState.open) root.innerHTML = '';
    if (!modalState.open && last && last.isConnected) { try { last.focus({ preventScroll: true }); } catch { /* noop */ } }
  }, 180);
  if (cb) { try { cb(result); } catch (e) { console.error(e); } }
  if (resolve) resolve(result === true);
}

export function modalIsOpen() { return modalState.open; }

export function confirmDialog({ title = '确认操作', message = '', confirmText = '确认', cancelText = '取消', danger = false } = {}) {
  return new Promise((resolve) => {
    // If another modal is already open (e.g. delete inside a dialog), stack a simple overlay above it.
    const root = modalRoot();
    if (modalState.open) {
      const overlay = document.createElement('div');
      overlay.className = 'modal-backdrop confirm-stack show';
      overlay.innerHTML = `<div class="modal confirm-modal" role="alertdialog" aria-modal="true">
        <div class="confirm-head"><span class="confirm-ico ${danger ? 'danger' : ''}">${icon(danger ? 'alertTriangle' : 'help', 22)}</span><h3>${esc(title)}</h3></div>
        <p class="confirm-msg">${esc(message)}</p>
        <div class="modal-foot"><button class="btn btn-ghost" data-cf-cancel>${esc(cancelText)}</button><button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-cf-ok>${esc(confirmText)}</button></div>
      </div>`;
      const done = (val) => { overlay.classList.remove('show'); setTimeout(() => overlay.remove(), 160); resolve(val); };
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay || e.target.closest('[data-cf-cancel]')) done(false);
        else if (e.target.closest('[data-cf-ok]')) done(true);
      });
      root.appendChild(overlay);
      return;
    }
    modalState.confirmResolve = resolve;
    openModal(`<div class="confirm-head"><span class="confirm-ico ${danger ? 'danger' : ''}">${icon(danger ? 'alertTriangle' : 'help', 22)}</span><h3>${esc(title)}</h3></div>
      <p class="confirm-msg">${esc(message)}</p>
      <div class="modal-foot"><button class="btn btn-ghost" data-close>${esc(cancelText)}</button><button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-cf-ok>${esc(confirmText)}</button></div>`,
      { className: 'confirm-modal' });
    const ok = root.querySelector('[data-cf-ok]');
    if (ok) ok.addEventListener('click', () => closeModal(true));
  });
}

export function initModalRoot() {
  const root = modalRoot();
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', (e) => {
    const modal = e.target.closest('.modal');
    if (!modal) return;
    if (e.target.closest('[data-cf-ok]')) return;
    if (e.target.closest('[data-close]')) {
      closeModal(false);
      return;
    }
    if (e.target.classList.contains('modal-backdrop') && modalState.open) closeModal(false);
  });
}

export function setButtonLoading(btn, loading, text = '') {
  if (!btn) return;
  if (loading) {
    if (!btn.dataset.origHtml) btn.dataset.origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add('is-loading');
    btn.innerHTML = `${icon('loader', 16, 'spin')}<span>${esc(text || '处理中…')}</span>`;
  } else {
    btn.disabled = false;
    btn.classList.remove('is-loading');
    if (btn.dataset.origHtml) {
      btn.innerHTML = btn.dataset.origHtml;
      delete btn.dataset.origHtml;
    }
  }
}

// ---------------------------------------------------------------------------
// Text diff + marker highlight
// ---------------------------------------------------------------------------

function tokenizeDiff(text) {
  return String(text || '').match(/[\u4e00-\u9fff]|\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*|\s+|[^\sA-Za-z0-9\u4e00-\u9fff]+/g) || [];
}

export function diffHtml(prevText, nextText) {
  const a = tokenizeDiff(prevText);
  const b = tokenizeDiff(nextText);
  if (!a.length && !b.length) return '';
  if (!a.length) return `<ins>${esc(nextText)}</ins>`;
  if (!b.length) return `<del>${esc(prevText)}</del>`;
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length, endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA--; endB--; }
  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);
  const prefix = a.slice(0, start).join('');
  const suffix = a.slice(endA).join('');
  let midHtml = '';
  if (midA.length * midB.length > 1000000) {
    midHtml = (midA.length ? `<del>${esc(midA.join(''))}</del>` : '') + (midB.length ? `<ins>${esc(midB.join(''))}</ins>` : '');
  } else {
    const n = midA.length, m = midB.length;
    const cols = m + 1;
    const dp = new Uint32Array((n + 1) * (m + 1));
    for (let i = n - 1; i >= 0; i--) {
      for (let j = m - 1; j >= 0; j--) {
        if (midA[i] === midB[j]) dp[i * cols + j] = dp[(i + 1) * cols + j + 1] + 1;
        else dp[i * cols + j] = Math.max(dp[(i + 1) * cols + j], dp[i * cols + j + 1]);
      }
    }
    let i = 0, j = 0;
    let out = '';
    let delBuf = '', insBuf = '';
    const flush = () => {
      if (delBuf) { out += `<del>${esc(delBuf)}</del>`; delBuf = ''; }
      if (insBuf) { out += `<ins>${esc(insBuf)}</ins>`; insBuf = ''; }
    };
    while (i < n && j < m) {
      if (midA[i] === midB[j]) {
        flush(); out += esc(midA[i]); i++; j++;
      } else if (dp[(i + 1) * cols + j] >= dp[i * cols + j + 1]) {
        delBuf += midA[i]; i++;
      } else {
        insBuf += midB[j]; j++;
      }
    }
    while (i < n) { delBuf += midA[i++]; }
    while (j < m) { insBuf += midB[j++]; }
    flush();
    midHtml = out;
  }
  return esc(prefix) + midHtml + esc(suffix);
}

export function highlightMarkers(text, terms) {
  const raw = String(text || '');
  const list = [...new Set((terms || []).map((t) => String(t || '').trim()).filter(Boolean))].sort((a, b) => b.length - a.length);
  if (!list.length) return esc(raw);
  try {
    const re = new RegExp('(' + list.map(escapeRegExp).join('|') + ')', 'gi');
    return raw.split(re).map((part, idx) => (idx % 2 === 1 ? `<mark>${esc(part)}</mark>` : esc(part))).join('');
  } catch {
    return esc(raw);
  }
}

export function debounce(fn, ms) {
  let t = null;
  const wrapped = (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
  wrapped.cancel = () => clearTimeout(t);
  return wrapped;
}

export function isMobile() { return window.innerWidth < 860; }

// Preferences stay usable even when the browser blocks persistent storage.
export function readPref(key) {
  try { return localStorage.getItem('pw_' + key); } catch { return null; }
}

export function writePref(key, value) {
  try {
    if (value === null) localStorage.removeItem('pw_' + key);
    else localStorage.setItem('pw_' + key, value);
  } catch { /* Only this session will remember the choice. */ }
}
