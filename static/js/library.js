// Local paper library. Browser preferences only contain IDs and display choices.
import { api } from './api.js';
import {
  icon, brandMark, esc, toast, formatNumber, relativeTime, prettyTitle, STATUS_META,
  FORMAT_META, openModal, modalIsOpen, readPref, writePref,
} from './ui.js';

const FILTERS = { all: '全部', starred: '星标', polishing: '精修中', draft: '草稿', review: '审阅中', done: '已完成' };

function guide() {
  const steps = [
    ['upload', '导入或新建', '把论文直接拖到论文库，或从空白稿开始。带文本层的 PDF、DOCX、单文件 LaTeX、Markdown 和 TXT 均可导入。'],
    ['swap', '双语对照', '配置模型后，编辑任一侧即可自动重译另一侧。用 Ctrl / ⌘ + Enter 立即同步。手动录入双语稿时，可先在设置中关闭自动同步。'],
    ['sparkles', '审阅与批注', '选中段落，预览润色建议。接受后才会写入正文。用段落批注记录待核对的问题，按 F8 进入专注模式。'],
    ['download', '检查与导出', '在「检查」中复核数字和术语。正文可导出为 Word、PDF、LaTeX 等格式。JSON 备份另含修订历史和批注。'],
  ];
  openModal(`<div class="modal-head"><div><h2>使用指南</h2><p>没有配置模型时，也能本地编辑、批注、质检和导出。</p></div>
    <button class="icon-btn" aria-label="关闭" data-close>${icon('x')}</button></div>
    <div class="modal-body guide">${steps.map(([i, t, p]) => `<section>${icon(i, 20)}<div><b>${t}</b><p>${p}</p></div></section>`).join('')}
    <div class="assist-tip">${icon('shield', 17)}<span>稿件保存在本机。翻译、改写和术语提取会将相关文本发送给你配置的模型服务。请勿公开数据目录。</span></div>
    <p><a class="link-btn" href="https://github.com/panandicoding/PaperWeave" target="_blank" rel="noopener noreferrer">PaperWeave 源代码 · AGPL-3.0</a></p></div>
    <div class="modal-foot"><button class="btn btn-primary" data-close>知道了</button></div>`);
}

export function mountLibrary(container, { actions, state, getSettings }) {
  const aborter = new AbortController();
  const { signal } = aborter;
  let papers = [];
  let loaded = false;
  let menuId = null;
  let layout = readPref('library-layout') === 'list' ? 'list' : 'grid';
  const fetchStars = () => new Set((readPref('stars') || '').split(',').filter(Boolean));
  let starred = fetchStars();
  window.addEventListener('storage', (e) => {
    if (e.key === 'pw_stars') { starred = fetchStars(); renderGrid(); }
  }, { signal });
  container.innerHTML = `
    <div class="lib-page">
      <header class="lib-topbar">
        <div class="lib-topbar-inner">
          <button class="lib-brand" id="lib-brand" aria-label="纸间首页">
            ${brandMark(36)}<strong>纸间</strong><span>PaperWeave</span>
          </button>
          <div class="lib-actions">
            <span class="local-indicator" title="稿件保存在本机，AI 功能会调用你配置的模型">${icon('shield',16)} 本地存储</span>
            <button id="guide" aria-label="使用指南" title="使用指南">${icon('help',17)}<span>使用指南</span></button>
            <button class="model-chip" id="lib-settings-chip" title="模型与同步设置"></button>
          </div>
        </div>
      </header>
      <main class="lib-main">
        <section class="lib-hero">
          <h1>双语论文精修工作台</h1>
          <p>中英逐段对照，双向同步，逐条审阅改写建议。</p>
          <div class="hero-actions">
            <button class="btn btn-primary" id="lib-import">${icon('upload', 17)} 导入论文</button>
            <button class="btn btn-paper" id="lib-blank">${icon('plus', 18)} 新建空白稿</button>
          </div>
        </section>
        <section class="lib-titlebar">
          <h2>我的论文</h2><div id="desk-stats"></div>
          <div class="toolbar-right">
            <label class="search-box">${icon('search', 17)}
              <input type="search" id="lib-search" placeholder="搜索标题、作者或期刊" autocomplete="off" aria-label="搜索论文"><kbd>/</kbd>
            </label>
            <label class="sort-box">
              ${icon('sort', 16)}
              <select id="lib-sort" aria-label="排序方式">
                <option value="updated">最近更新</option><option value="created">最近创建</option>
                <option value="title">标题 A–Z</option><option value="pending">待处理优先</option>
                <option value="ai">风格高分</option>
              </select>${icon('chevronDown', 14)}
            </label>
            <div class="layout-switch" role="group" aria-label="显示方式">
              <button data-layout="grid" title="卡片视图" aria-label="卡片视图">${icon('grid',17)}</button>
              <button data-layout="list" title="列表视图" aria-label="列表视图">${icon('list',18)}</button>
            </div>
          </div>
        </section>
        <nav class="filter-tabs" id="lib-filters" aria-label="按状态筛选"></nav>
        <div class="papers-grid" id="papers-grid" aria-live="polite">正在读取论文库…</div>
      </main>
      <footer class="lib-footer"><span>${icon('folder',15)} 将文件拖到此处即可导入</span><span>PDF · DOCX · LaTeX · Markdown · TXT</span></footer>
      <div class="drop-overlay" hidden>${icon('upload',32)} 松开以导入论文</div>
    </div>`;
  const root = container.querySelector('.lib-page');
  const $ = (sel) => root.querySelector(sel);
  const grid = $('#papers-grid');
  const filters = $('#lib-filters');
  const search = $('#lib-search');
  const sort = $('#lib-sort');
  search.value = state.query || '';
  sort.value = state.sort || 'updated';

  function updateModelChip() {
    const s = getSettings() || {};
    $('#lib-settings-chip').innerHTML = `${s.configured ? '<i></i>' : ''}<span>${s.configured ? esc(s.model || '模型已就绪') : '模型设置'}</span>${icon('settings', 16)}`;
  }
  updateModelChip();

  function filteredPapers() {
    const q = state.query.trim().toLowerCase();
    const list = papers.filter((p) => {
      if (state.filter === 'starred' ? !starred.has(p.id) : state.filter !== 'all' && state.filter !== p.status) return false;
      return !q || [p.title, p.authors, p.venue, p.source_filename].some((v) => (v || '').toLowerCase().includes(q));
    });
    const updated = (a, b) => b.updated_at.localeCompare(a.updated_at);
    return list.sort({
      created: (a, b) => b.created_at.localeCompare(a.created_at),
      title: (a, b) => a.title.localeCompare(b.title, 'zh-CN'),
      pending: (a, b) => b.stats.pending - a.stats.pending || updated(a, b),
      ai: (a, b) => b.stats.ai_score - a.stats.ai_score || updated(a, b),
    }[state.sort] || updated);
  }

  function cardHtml(p) {
    const st = p.stats;
    const status = STATUS_META[p.status] || STATUS_META.draft;
    const fmt = FORMAT_META[p.source_format] || FORMAT_META.blank;
    const star = starred.has(p.id);
    const title = prettyTitle(p.title) || '未命名论文';
    const subtitle = [p.authors, p.venue].filter(Boolean).join('  ·  ') || p.source_filename || '未填写作者与期刊';
    return `<article class="paper-card ${menuId === p.id ? 'menu-open' : ''}" data-id="${p.id}">
      <div class="card-top">
        <span class="fmt-badge fmt-${fmt.cls}">${icon('fileText', 15)} ${p.is_demo ? '示例论文' : fmt.label}</span>
        <span class="status-pill st-${status.cls}"><span class="sp-dot"></span>${status.label}</span>
        <button class="icon-btn star-btn" data-star="${p.id}" aria-pressed="${star}" title="${star ? '取消星标' : '添加星标'}" aria-label="${star ? '取消星标' : '添加星标'}">${icon('star', 17)}</button>
        <button class="icon-btn card-more-btn" data-menu-toggle="${p.id}" aria-label="更多操作" aria-expanded="${menuId === p.id}" aria-haspopup="menu">${icon('more', 19)}</button>
      </div>
      <div class="card-info">
        <h3 class="card-title"><a href="#/paper/${p.id}" title="${esc(title)}">${esc(title)}</a></h3>
        <div class="card-meta" title="${esc(subtitle)}">${esc(subtitle)}</div>
      </div>
      <div class="card-progress" title="${st.pending} 段待同步，${st.errors} 段失败">
        <div><span>双语同步</span><b>${st.total ? `${st.synced} / ${st.total} 段` : '尚无内容'}</b></div>
        <div class="progress-track"><span style="width:${st.percent}%"></span></div>
      </div>
      <div class="card-stats" title="写作体检为启发式风格评分，仅供复核">
        <span>${formatNumber(st.words_en)} 英文词</span><i></i><span>${st.polished} 段已改</span><i></i><span>风格指数 ${st.total ? st.ai_score : '—'}</span>
      </div>
      <div class="card-foot">
        <span>${icon('clock',14)} ${relativeTime(p.updated_at)}更新</span>
        <b>${st.total ? '继续精修' : '开始写作'} ${icon('arrowRight', 16)}</b>
      </div>
      <div class="card-menu" role="menu">
        <button data-menu-action="open" role="menuitem">${icon('bookOpen', 15)} 打开精修</button>
        <button data-menu-action="edit" role="menuitem">${icon('edit', 15)} 编辑信息与偏好</button>
        <button data-menu-action="duplicate" role="menuitem">${icon('copy', 15)} 创建副本</button>
        <div class="menu-sep"></div>
        <button data-menu-action="delete" role="menuitem" class="danger">${icon('trash', 15)} 删除论文</button>
      </div>
    </article>`;
  }

  function render() {
    if (!loaded) return;
    const total = (key) => formatNumber(papers.reduce((n,p) => n + p.stats[key], 0));
    $('#desk-stats').innerHTML = `<b>${papers.length}</b><span>${total('total')} 个双语段落 · ${total('pending')} 段待同步</span>`;
    filters.hidden = !papers.length;
    $('.toolbar-right').hidden = !papers.length;
    filters.innerHTML = Object.entries(FILTERS).map(([key, label]) =>
      `<button class="filter-tab" aria-pressed="${key === state.filter}" data-filter="${key}">${key === 'starred' ? icon('star', 14) : ''}${label}</button>`
    ).join('');
    renderGrid();
  }

  function renderGrid() {
    if (!loaded) return;
    grid.dataset.layout = layout;
    root.querySelectorAll('[data-layout]:is(button)').forEach((b) => b.setAttribute('aria-pressed', b.dataset.layout === layout));
    const list = filteredPapers();
    if (papers.length && !list.length) {
      grid.innerHTML = `<div class="no-results">${icon(state.filter === 'starred' ? 'star' : 'search', 26)}
        <h3>${state.filter === 'starred' && !state.query ? '点击论文上的星标，收藏常用稿件' : '没有找到匹配的论文'}</h3>
        <button class="btn btn-outline btn-sm" data-clear-filter>查看全部论文</button></div>`;
      return;
    }
    const add = (state.filter === 'all' && !state.query.trim()) || !papers.length;
    grid.innerHTML = list.map(cardHtml).join('') + (add ? `
      <button class="new-paper-card" id="new-paper-card"><span>${icon('plus', 24)}</span>
        <b>${papers.length ? '导入更多论文' : '导入第一篇论文'}</b><small>拖拽文件到这里，或点击选择</small>
      </button>` : '');
  }

  async function loadData() {
    try {
      const res = await api('/papers');
      papers = res.papers || [];
      loaded = true;
      render();
    } catch (err) {
      if (loaded) toast(err.message || '刷新失败', 'error');
      else grid.innerHTML = `<div class="no-results"><h3>论文库加载失败</h3><p>${esc(err.message)}</p><button class="btn btn-primary" data-retry>重试</button></div>`;
    }
  }

  function closeMenu() {
    if (menuId) {
      menuId = null;
      $('.menu-open [data-menu-toggle]')?.setAttribute('aria-expanded', 'false');
      $('.menu-open')?.classList.remove('menu-open');
    }
  }

  root.addEventListener('click', (e) => {
    const t = e.target;
    const card = t.closest('.paper-card');
    const p = card && papers.find((paper) => paper.id === card.dataset.id);
    const filter = t.closest('[data-filter]');
    const view = t.closest('button[data-layout]');
    const item = t.closest('[data-menu-action]');
    const toggle = t.closest('[data-menu-toggle]');
    const prev = menuId;
    closeMenu();
    if (t.closest('#lib-import, #new-paper-card')) actions.openImport();
    else if (t.closest('#lib-blank')) actions.openPaperModal(null, (res) => actions.navigate(`#/paper/${res.paper.id}`), { create: true });
    else if (t.closest('#lib-settings-chip')) actions.openSettings(updateModelChip);
    else if (t.closest('#guide')) guide();
    else if (t.closest('[data-retry]')) loadData();
    else if (t.closest('#lib-brand, [data-clear-filter]')) {
      state.filter = 'all'; state.query = ''; search.value = ''; render();
    } else if (filter) {
      state.filter = filter.dataset.filter;
      render();
      filters.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true });
    } else if (view) {
      layout = view.dataset.layout;
      writePref('library-layout', layout);
      renderGrid();
    } else if (p && toggle) {
      if (prev !== p.id) {
        menuId = p.id;
        card.classList.add('menu-open');
        toggle.setAttribute('aria-expanded', 'true');
        card.querySelector('.card-menu').scrollIntoView({ block: 'nearest' });
      }
    } else if (p && item) {
      const action = item.dataset.menuAction;
      if (action === 'open') actions.navigate(`#/paper/${p.id}`);
      if (action === 'edit') actions.openPaperModal(p, loadData);
      if (action === 'duplicate') actions.duplicatePaper(p, loadData);
      if (action === 'delete') actions.deletePaper(p, () => {
        starred.delete(p.id);
        writePref('stars', [...starred].join(','));
        writePref('position-' + p.id, null);
        return loadData();
      });
    } else if (p && t.closest('[data-star]')) {
      if (starred.has(p.id)) starred.delete(p.id); else starred.add(p.id);
      writePref('stars', [...starred].join(','));
      renderGrid();
      grid.querySelector(`[data-star="${p.id}"]`)?.focus({ preventScroll: true });
    } else if (p && !t.closest('.card-menu, a')) actions.navigate(`#/paper/${p.id}`);
  });
  search.addEventListener('input', () => { state.query = search.value; menuId = null; renderGrid(); });
  sort.addEventListener('change', () => { state.sort = sort.value; menuId = null; renderGrid(); });
  document.addEventListener('keydown', (e) => {
    if (modalIsOpen() || e.isComposing) return;
    if (e.key === 'Escape') closeMenu();
    if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && e.target !== search && papers.length) {
      e.preventDefault(); search.focus(); search.select();
    }
  }, { signal });
  const overlay = $('.drop-overlay');
  root.addEventListener('dragover', (e) => {
    if (!e.dataTransfer.types.includes('Files')) return;
    e.preventDefault(); overlay.hidden = false;
  });
  root.addEventListener('dragleave', (e) => { if (!root.contains(e.relatedTarget)) overlay.hidden = true; });
  root.addEventListener('drop', (e) => {
    e.preventDefault(); overlay.hidden = true;
    if (e.dataTransfer.files.length !== 1) return toast('请一次导入一篇论文', 'info');
    actions.openImport(e.dataTransfer.files[0]);
  });
  loadData();
  return { destroy() { aborter.abort(); } };
}
