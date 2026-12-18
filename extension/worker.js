// No host permissions or HTTP requests. One ticket, one local tab, two minutes.
const storage = chrome.storage.session;
const retrieving = new Set();

async function openDraft(port) {
  if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error();
  const { draft } = await storage.get('draft');
  if (!draft || !(draft.en.trim() || draft.zh.trim())) throw new Error();
  const nonce = crypto.randomUUID();
  const origin = `http://127.0.0.1:${port}`;
  const tab = await chrome.tabs.create({ url: 'about:blank', active: false });
  const expires = Date.now() + 120000;
  await storage.set({ [nonce]: { draft, origin, tab: tab.id, expires } });
  chrome.alarms.create(nonce, { when: expires });
  await chrome.tabs.update(tab.id, {
    active: true, url: `${origin}/#/clip/${chrome.runtime.id}/${nonce}`,
  });
}

chrome.runtime.onMessage.addListener((msg, sender, respond) => {
  if (sender.url !== chrome.runtime.getURL('popup.html') || msg?.type !== 'open') return;
  openDraft(msg.port).then(() => respond(true), () => respond(false));
  return true;
});

async function retrieve(id, sender) {
  if (sender.frameId !== 0 || !sender.tab || !/^[0-9a-f-]{36}$/.test(id) || retrieving.has(id)) return null;
  retrieving.add(id);
  try {
    const data = (await storage.get(id))[id];
    if (!data || data.tab !== sender.tab.id || data.origin !== sender.origin || Date.now() >= data.expires) return null;
    await storage.remove(id);
    await chrome.alarms.clear(id);
    return data.draft;
  } finally {
    retrieving.delete(id);
  }
}
chrome.runtime.onMessageExternal.addListener((msg, sender, respond) => {
  if (msg?.type !== 'claim' || typeof msg.id !== 'string') return;
  retrieve(msg.id, sender).then(respond, () => respond(null));
  return true;
});
chrome.alarms.onAlarm.addListener(({name}) => {
  if (/^[0-9a-f-]{36}$/.test(name)) storage.remove(name);
});
