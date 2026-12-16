/* FocusLock — service worker da extensão.
 * Recebe o estado da sessão pelo Native Messaging e aplica a allowlist via
 * declarativeNetRequest (bloqueio real, antes da requisição sair). */
'use strict';

const HOST = 'com.focuslock.bridge';
const BLOCK_PAGE = 'blockpage.html';

let port = null;
let state = { active: false, sites: [], rules: [], profile: null, remaining: 0, phase: null };
let lastRulesKey = '';
let lastEnforceKey = '';
let reconnectDelay = 1000;
const recentBlocks = new Map();
const lastBlockByTab = new Map();

/* --------------------------------------------------------------- native host */
function connect() {
  try {
    port = chrome.runtime.connectNative(HOST);
    port.postMessage({ type: 'hello', version: chrome.runtime.getManifest().version });
  } catch (e) {
    port = null;
    scheduleReconnect();
    return;
  }
  port.onMessage.addListener((msg) => {
    if (!msg || typeof msg !== 'object') return;    if (msg.type === 'state' || msg.active !== undefined) {
      state = {
        active: !!msg.active,
        sites: Array.isArray(msg.sites) ? msg.sites : [],
        rules: Array.isArray(msg.rules) ? msg.rules : [],
        profile: msg.profile || null,
        remaining: msg.remaining || 0,
        phase: msg.phase || null,
      };
      reconnectDelay = 1000;
      applyRules(state.active ? state.rules : []);
      const enforceKey = state.active ? JSON.stringify(state.sites) : '';
      if (enforceKey && enforceKey !== lastEnforceKey) {
        lastEnforceKey = enforceKey;
        enforceOpenTabs();
      }
      if (!state.active) lastEnforceKey = '';
      updateBadge();
    }
  });
  port.onDisconnect.addListener(() => {
    port = null;
    state = { ...state, active: false };
    lastEnforceKey = '';
    applyRules([]);
    updateBadge();
    scheduleReconnect();
  });
}

function scheduleReconnect() {
  clearTimeout(connect._t);
  connect._t = setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(15000, reconnectDelay * 1.6);
}

function sendToHost(payload) {
  try {
    if (port) port.postMessage(payload);
  } catch (e) {
    /* host encerrado: será reconectado */
  }
}

connect();
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);

/* ------------------------------------------------------------------- regras */
async function applyRules(rules) {
  const key = JSON.stringify(rules);
  if (key === lastRulesKey) return;
  lastRulesKey = key;
  try {
    const existing = await chrome.declarativeNetRequest.getSessionRules();
    const removeRuleIds = existing.map((r) => r.id);
    const addRules = rules.map((r) => ({
      id: r.id,
      priority: r.priority,
      action: r.action,
      condition: r.condition,
    }));
    await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds, addRules });
  } catch (e) {
    lastRulesKey = '';
  }
}

function updateBadge() {
  try {
    chrome.action.setBadgeText({ text: state.active ? 'ON' : '' });
    chrome.action.setBadgeBackgroundColor({ color: state.active ? '#6f8cff' : '#555' });
  } catch (e) {}
}

/* ------------------------------------------------------------- contagem/bloqueio */
function hostAllowed(url) {
  try {
    const host = new URL(url).hostname.toLowerCase().replace(/\.$/, '');
    if (host === 'localhost' || host === '127.0.0.1' || host === '[::1]' || host === '::1') return true;
    return state.sites.some((s) => {
      const p = String(s.pattern || '').toLowerCase();
      if (!p) return false;
      return host === p || (s.include_subdomains && host.endsWith('.' + p));
    });
  } catch (e) {
    return true;
  }
}

function reportBlock(url, tabId) {
  lastBlockByTab.set(tabId, url);
  const now = Date.now();
  if (recentBlocks.has(url) && now - recentBlocks.get(url) < 10000) return;
  recentBlocks.set(url, now);
  if (recentBlocks.size > 300) recentBlocks.clear();
  sendToHost({ type: 'block', url, tab_id: tabId });
}

/* Abas já abertas: redireciona só as URLs fora da allowlist (nunca fecha o navegador). */
async function enforceOpenTabs() {
  if (!state.active) return;
  try {
    const tabs = await chrome.tabs.query({ url: ['http://*/*', 'https://*/*'] });
    for (const tab of tabs) {
      if (tab.id === undefined || !tab.url || hostAllowed(tab.url)) continue;
      reportBlock(tab.url, tab.id);
      try {
        await chrome.tabs.update(tab.id, { url: chrome.runtime.getURL(BLOCK_PAGE) });
      } catch (e) {
        /* aba fechada durante o processo */
      }
    }
  } catch (e) {
    /* sem permissão momentânea: novas navegações continuam bloqueadas pelo DNR */
  }
}

chrome.webNavigation.onBeforeNavigate.addListener((details) => {
  if (!state.active || details.frameId !== 0) return;
  if (!/^https?:/i.test(details.url)) return;
  if (hostAllowed(details.url)) return;
  reportBlock(details.url, details.tabId);
}, { url: [{ schemes: ['http', 'https'] }] });

/* --------------------------------------------------------------- blockpage */
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg && msg.type === 'get-info') {
    const tabId = sender && sender.tab ? sender.tab.id : undefined;
    sendResponse({
      active: state.active,
      profile: state.profile,
      remaining: state.remaining,
      phase: state.phase,
      url: (tabId !== undefined && lastBlockByTab.get(tabId)) || msg.url || '',
    });
    return true;
  }
  if (msg && msg.type === 'ping') {
    sendResponse({ ok: true, connected: !!port, active: state.active });
    return true;
  }
  return false;
});

// Mantém o service worker vivo enquanto o host estiver conectado.
setInterval(() => { if (!port) connect(); }, 20000);
