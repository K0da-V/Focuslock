'use strict';

function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(sec / 3600);
  const m = Math.round((sec % 3600) / 60);
  return h ? `${h}h ${m}min` : `${m}min`;
}

const params = new URLSearchParams(location.search);
const blockedUrl = params.get('u') || document.referrer || '';
if (blockedUrl) document.getElementById('url').textContent = blockedUrl;

document.getElementById('back').addEventListener('click', () => {
  if (history.length > 1) history.back();
  else location.href = 'about:newtab';
});

chrome.runtime.sendMessage({ type: 'get-info', url: blockedUrl }, (info) => {
  if (!info) return;
  document.getElementById('profile').textContent = info.profile || '—';
  document.getElementById('remaining').textContent = info.active ? fmtDur(info.remaining) : 'sessão encerrada';
  document.getElementById('phase').textContent = info.phase === 'break' ? 'pausa' : 'concentração';
});
