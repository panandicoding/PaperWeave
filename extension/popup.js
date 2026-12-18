const $ = id => document.getElementById(id);
const fields = ['title', 'en', 'zh'];
const status = text => { $('status').textContent = text; };
const { draft = {} } = await chrome.storage.session.get('draft');
const { port = 5180 } = await chrome.storage.local.get('port');
$('port').value = port;
let clearTimer;
const numbers = text => (text.normalize('NFKC').replace(/(\d),(?=\d{3}\b)/g, '$1')
  .match(/\d+(?:\.\d+)?%?/g) || []).sort();

function refresh() {
  const en = $('en').value, zh = $('zh').value;
  $('wc').textContent = `${en.match(/[a-z0-9]+(?:['’-][a-z0-9]+)*/gi)?.length || 0} 词`;
  $('cc').textContent = `${zh.match(/\p{Script=Han}/gu)?.length || 0} 字`;
  const mismatch = en.trim() && zh.trim() && numbers(en).join('|') !== numbers(zh).join('|');
  $('numbers').hidden = !mismatch;
  $('numbers').textContent = mismatch ? '两侧的数字或百分比不同，请核对原文。' : '';
  $('send').disabled = $('copy').disabled = !(en.trim() || zh.trim());
}
async function save() {
  refresh();
  $('clear').textContent = '清空';
  const draft = Object.fromEntries(fields.map(key => [key, $(key).value]));
  await chrome.storage.session.set({ draft });
  status('本次浏览器会话内暂存');
}
for (const key of fields) {
  $(key).value = draft[key] || '';
  $(key).addEventListener('input', save);
}
refresh();
function localPort() {
  if (!$('port').value || !$('port').reportValidity()) return null;
  const n = Number($('port').value);
  chrome.storage.local.set({ port: n });
  return n;
}
$('port').onchange = localPort;
$('home').onclick = () => {
  const port = localPort();
  if (port) chrome.tabs.create({ url: `http://127.0.0.1:${port}/` });
};
$('clip').onclick = async () => {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!/^https?:/.test(tab.url || '')) throw new Error();
    const [frame] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func: () => window.getSelection()?.toString().trim(),
    });
    const text = frame.result;
    if (!text) { status('请先在网页中选中文字'); return; }
    const input = $(/\p{Script=Han}/u.test(text) ? 'zh' : 'en');
    const next = [input.value, text].filter(Boolean).join('\n\n');
    if (next.length > input.maxLength) { status('内容过长，请分次摘录'); return; }
    input.value = next;
    await save();
    status(input.id === 'en' ? '已追加到英文栏' : '已追加到中文栏');
  } catch {
    status('当前页面不支持读取，请手动粘贴');
  }
};
$('copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(fields.map(key => $(key).value.trim()).filter(Boolean).join('\n\n'));
    status('已复制到剪贴板');
  } catch { status('复制失败，请手动选择并复制'); }
};
$('clear').onclick = async () => {
  if ($('clear').textContent !== '确认清空') {
    $('clear').textContent = '确认清空';
    clearTimeout(clearTimer);
    clearTimer = setTimeout(() => { $('clear').textContent = '清空'; }, 3500);
    return;
  }
  for (const key of fields) $(key).value = '';
  $('clear').textContent = '清空';
  await chrome.storage.session.remove('draft');
  refresh();
  status('摘录已清空');
};
$('send').onclick = async () => {
  const port = localPort();
  if (!port) return;
  await save();
  $('send').disabled = true;
  try {
    if (!await chrome.runtime.sendMessage({ type: 'open', port })) throw new Error();
    status('已打开新标签页，若未连接请先启动纸间');
  } catch { status('未能送入，摘录仍在本次会话中'); }
  finally { refresh(); }
};
