/* FocusLock — SPA da interface desktop (sem frameworks, sem dependências). */
'use strict';

/* ------------------------------------------------------------------ token/api */
(function initToken() {
  const params = new URLSearchParams(location.search);
  const token = params.get('token');
  if (token) {
    sessionStorage.setItem('fl_token', token);
    history.replaceState({}, '', location.pathname + (location.hash || '#dashboard'));
  }
})();
const TOKEN = sessionStorage.getItem('fl_token') || '';

const API = {
  async req(path, opts = {}) {
    const res = await fetch(path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN), {
      method: opts.method || 'GET',
      headers: { 'Content-Type': 'application/json', 'X-FocusLock-Token': TOKEN },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (_) { data = {}; }
    if (!res.ok) throw new Error((data && data.error) || ('HTTP ' + res.status));
    return data;
  },
  get(p) { return this.req(p); },
  post(p, body) { return this.req(p, { method: 'POST', body: body || {} }); },
};

/* --------------------------------------------------------------------- estado */
const S = {
  boot: null,
  state: null,
  view: 'dashboard',
  pickProfile: null,
  minutes: 25,
  strict: false,
  appsQuery: '',
  appsList: [],
  running: [],
  appsProfile: null,
  sitesProfile: null,
  draft: null,
  modal: null,
  emergency: null,
  focusId: null,
};

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function scanInfo() {
  const st = S.appsStatus;
  if (!st) return '';
  if (st.scanning) {
    return `<div class="hint" style="margin:0 0 10px">⏳ Indexando todas as unidades (C:, D:, E:…) — ${st.count} programas em ${st.seconds}s. A lista se atualiza sozinha.</div>`;
  }
  if (st.error) return `<div class="hint" style="margin:0 0 10px;color:var(--warn)">Falha ao indexar: ${esc(st.error)}</div>`;
  return `<div class="hint" style="margin:0 0 10px">${st.count} programas indexados em todas as unidades locais.</div>`;
}

/* ------------------------------------------------------------------ utilidades */
function fmtClock(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return (h > 0 ? String(h).padStart(2, '0') + ':' : '') + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  if (h && m) return `${h}h ${m}min`;
  if (h) return `${h}h`;
  return `${m}min`;
}
function fmtTime(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
}
function fmtDateTime(ts) {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}
function toast(msg, kind = '') {  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), 5200);
}
function isActive() { return S.state && (S.state.state === 'ACTIVE_SESSION' || S.state.state === 'BREAK'); }
function profileById(id) { return (S.boot.profiles || []).find((p) => p.id === id) || null; }

/* ------------------------------------------------------------------- carregar */
async function loadBoot() {
  S.boot = await API.get('/api/bootstrap');
  S.state = S.boot.state;
  S.running = S.boot.running || [];
  if (!S.pickProfile || !profileById(S.pickProfile)) {
    const last = Number(S.boot.settings.last_profile_id || 0);
    S.pickProfile = profileById(last)?.id || S.boot.profiles[0]?.id || null;
  }
  if (!S.appsProfile) S.appsProfile = S.pickProfile;
  if (!S.sitesProfile) S.sitesProfile = S.pickProfile;
  const p = profileById(S.pickProfile);
  if (p && !S.minutesTouched) S.minutes = p.default_minutes;
}

function syncSidebar() {
  const st = S.state || {};
  const prot = st.protection || {};
  const dotP = $('#pill-protect .dot'), txtP = $('#pill-protect span:last-child');
  const dotB = $('#pill-browser .dot'), txtB = $('#pill-browser span:last-child');
  const dotS = $('#pill-state .dot'), txtS = $('#pill-state span:last-child');
  const apps = prot.apps || 'inactive';
  dotP.className = 'dot ' + (apps === 'active' ? 'ok' : apps === 'simulated' ? 'warn' : '');
  txtP.textContent = apps === 'active' ? 'Bloqueio de apps ativo' : apps === 'simulated' ? 'Modo simulação' : 'Bloqueio inativo';
  const br = prot.browser || 'not_required';
  dotB.className = 'dot ' + (br === 'active' ? 'ok' : br === 'disconnected' ? 'err' : '');
  txtB.textContent = br === 'active' ? 'Extensão conectada' : br === 'disconnected' ? 'Extensão desconectada' : 'Extensão ociosa';
  dotS.className = 'dot ' + (st.state === 'ACTIVE_SESSION' ? 'ok' : st.state === 'ERROR' || st.state === 'RECOVERY' ? 'warn' : '');
  txtS.textContent = st.state || 'IDLE';
}

/* ---------------------------------------------------------------- render base */
function render() {
  syncSidebar();
  document.querySelectorAll('.nav a').forEach((a) => a.classList.toggle('active', a.dataset.view === S.view));
  const view = {
    dashboard: viewDashboard,
    perfis: viewProfiles,
    aplicativos: viewApps,
    sites: viewSites,
    sessoes: viewSessions,
    estatisticas: viewStats,
    config: viewConfig,
  }[S.view] || viewDashboard;
  const html = view();
  const main = $('#view');
  main.innerHTML = html;
  if (S.focusId) {
    const el = document.getElementById(S.focusId);
    if (el) { el.focus(); try { el.setSelectionRange(el.value.length, el.value.length); } catch (_) {} }
  }
  if (S.view === 'dashboard' || S.view === 'sessoes') tickTimer();
}

function tickTimer() {
  const st = S.state;
  if (!st || !st.session) return;
  const rem = st.session.planned_seconds - st.session.focus_seconds;
  document.querySelectorAll('[data-timer]').forEach((el) => { el.textContent = fmtClock(rem); });
  document.querySelectorAll('[data-remaining-label]').forEach((el) => { el.textContent = fmtDur(rem); });
  document.querySelectorAll('[data-blocked-apps]').forEach((el) => { el.textContent = st.session.blocked_apps; });
  document.querySelectorAll('[data-blocked-sites]').forEach((el) => { el.textContent = st.session.blocked_sites; });
}

/* ---------------------------------------------------------------- dashboard */
function sessionCard(session, st) {
  const active = st.state === 'ACTIVE_SESSION';
  const endedAt = session.ends_at;
  const prot = st.protection || {};
  return `
  <div class="card session-card">
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap">
      <div>
        <div class="stat-label">${active ? 'Concentração em andamento' : 'Pausa programada'}</div>
        <h1 style="margin-top:6px">${esc(session.profile_name)}</h1>
      </div>
      <div class="btn-row">
        ${session.strict
          ? `<button class="btn danger" data-act="emergency-open">Recuperação de emergência</button>`
          : `<button class="btn danger" data-act="stop-session">Encerrar sessão</button>`}
      </div>
    </div>
    <div class="timer" data-timer style="margin-top:26px">${fmtClock(session.planned_seconds - session.focus_seconds)}</div>
    <div class="session-meta">
      <div>Termina às<b>${fmtTime(endedAt)}</b></div>
      <div>Aplicativos liberados<b>${session.apps.length}</b></div>
      <div>Sites liberados<b>${session.sites.length}</b></div>
      <div>Tentativas bloqueadas<b><span data-blocked-apps>${session.blocked_apps}</span> apps · <span data-blocked-sites>${session.blocked_sites}</span> sites</b></div>
      <div>Proteção<b>${prot.apps === 'active' ? 'Apps: ativa' : 'Apps: inativa'}${prot.browser === 'active' ? ' · Sites: ativa' : prot.browser === 'disconnected' ? ' · Sites: DESCONECTADA' : ''}</b></div>
      ${(session.closed_apps || []).length ? `<div>Reabertos no fim<b>${session.closed_apps.length} apps</b></div>` : ''}
    </div>
    ${session.strict ? '<div class="hint" style="margin-top:14px">Modo rigoroso: o perfil não pode ser editado e a sessão só termina no tempo previsto ou pela recuperação de emergência.</div>' : '<div class="hint" style="margin-top:14px">Precisa liberar algo agora? Vá em <b>Sites</b> ou <b>Aplicativos</b> e autorize: a sessão em andamento é atualizada na hora.</div>'}
    ${prot.extension_required && prot.browser === 'disconnected' ? '<div class="card tight" style="margin-top:14px;border-color:rgba(248,113,113,.35);background:rgba(248,113,113,.06)"><b>Proteção de navegação indisponível.</b> A extensão do navegador não está conectada — os sites NÃO estão sendo bloqueados. Abra o navegador com a extensão FocusLock instalada e ativa.</div>' : ''}
    ${prot.extension_outdated ? `<div class="card tight" style="margin-top:10px;border-color:rgba(251,191,36,.35);background:rgba(251,191,36,.06)"><b>Extensão desatualizada</b> (v${esc(prot.extension_version || 'antiga')} em uso, v${esc(prot.extension_expected)} em disco). Recarregue a extensão em <span class="mono">edge://extensions</span> para aplicar o bloqueio de abas já abertas.</div>` : ''}
  </div>`;
}

function startCard() {
  const profiles = S.boot.profiles || [];
  const p = profileById(S.pickProfile);
  if (!profiles.length) {
    return `<div class="card"><h2>Comece criando um perfil</h2>
      <p class="hint">Um perfil define quais aplicativos e sites ficam liberados durante a concentração.</p>
      <button class="btn primary" data-act="new-profile">Criar perfil</button></div>`;
  }
  const durations = [15, 25, 30, 45, 60, 90, 120, 180];
  return `
  <div class="card">
    <div style="display:flex;justify-content:space-between;gap:14px;flex-wrap:wrap;align-items:flex-end">
      <div>
        <div class="stat-label">Nova sessão</div>
        <h1 style="margin-top:6px">Iniciar concentração</h1>
      </div>
      <select style="max-width:280px" data-bind="pickProfile">
        ${profiles.map((pr) => `<option value="${pr.id}" ${pr.id === S.pickProfile ? 'selected' : ''}>${esc(pr.name)}</option>`).join('')}
      </select>
    </div>
    <div class="divider"></div>
    <div class="stat-label" style="margin-bottom:8px">Duração</div>
    <div class="chips">
      ${durations.map((d) => `<button class="chip ${S.minutes === d ? 'active' : ''}" data-act="set-minutes" data-min="${d}">${d} min</button>`).join('')}
      <input type="number" min="1" max="480" value="${S.minutes}" data-bind="minutes" style="width:104px" title="Duração personalizada (1–480 min)">
    </div>
    <div class="divider"></div>
    <div style="display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap">
      <label class="switch"><input type="checkbox" data-bind="strict" ${S.strict ? 'checked' : ''}><span class="track"></span> Modo rigoroso</label>
      <button class="btn primary lg" data-act="start-session">Iniciar sessão de ${S.minutes} min</button>
    </div>
    ${p ? `<div class="hint" style="margin-top:16px">
      <b>${esc(p.name)}</b> — ${p.apps.length} aplicativos e ${p.sites.length} sites autorizados.
      ${p.strict_default ? '<span class="badge warn">modo rigoroso padrão</span>' : ''}
      ${p.pause_every_minutes ? `<span class="badge">pausa ${p.pause_length_minutes}min a cada ${p.pause_every_minutes}min</span>` : ''}
      ${!p.apps.length ? '<span class="badge err">adicione aplicativos antes de iniciar</span>' : ''}
    </div>` : ''}
  </div>`;
}

function viewDashboard() {
  const st = S.state || {};
  const stats = S.boot.stats || {};
  const recent = (S.boot.recent || []).slice(0, 5);
  const hour = new Date().getHours();
  const greet = hour < 12 ? 'Bom dia' : hour < 18 ? 'Boa tarde' : 'Boa noite';
  const session = st.session;
  return `
  <div class="page-head">
    <div><h1>${greet}</h1><div class="sub">${new Date().toLocaleDateString('pt-BR', { weekday: 'long', day: 'numeric', month: 'long' })}</div></div>
    ${isActive() ? '' : '<button class="btn primary" data-act="go-start">Nova sessão</button>'}
  </div>
  ${isActive() && session ? sessionCard(session, st) : startCard()}
  <div class="grid cols-3" style="margin-top:14px">
    <div class="card tight"><div class="stat-label">Foco total</div><div class="stat-value">${fmtDur(stats.focus_seconds || 0)}</div><div class="stat-hint">${stats.sessions_completed || 0} sessões concluídas</div></div>
    <div class="card tight"><div class="stat-label">Tentativas bloqueadas</div><div class="stat-value">${(stats.blocked_apps || 0) + (stats.blocked_sites || 0)}</div><div class="stat-hint">${stats.blocked_apps || 0} apps · ${stats.blocked_sites || 0} sites</div></div>
    <div class="card tight"><div class="stat-label">Média por sessão</div><div class="stat-value">${fmtDur(stats.avg_session_seconds || 0)}</div><div class="stat-hint">${stats.sessions_interrupted || 0} interrompidas</div></div>
  </div>
  <div class="grid cols-2" style="margin-top:14px">
    <div class="card"><h2>Atividade recente</h2>
      ${recent.length ? `<div class="list">${recent.map((s) => `
        <div class="row"><span class="badge ${s.status === 'completed' ? 'ok' : 'warn'}">${s.status === 'completed' ? 'concluída' : 'interrompida'}</span>
        <div class="grow"><div class="name">${esc(s.profile_name)}</div><div class="path">${fmtDateTime(s.started_at)}</div></div>
        <div class="meta">${fmtDur(s.focus_seconds)}</div></div>`).join('')}</div>`
      : '<div class="empty">Nenhuma sessão registrada ainda.<br>Suas sessões aparecem aqui com dados reais.</div>'}
    </div>
    <div class="card"><h2>Últimos 14 dias</h2>${chartHtml(stats.daily || [], 14)}</div>
  </div>`;
}

function chartHtml(daily, days) {
  const map = new Map((daily || []).map((d) => [d.day, d.seconds]));
  const out = [];
  const now = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - i);
    const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    out.push({ label: d.getDate(), secs: map.get(key) || 0 });
  }
  const max = Math.max(60, ...out.map((o) => o.secs));
  return `<div class="chart">${out.map((o) => `<div class="bar" style="height:${Math.max(3, (o.secs / max) * 100)}%" title="${fmtDur(o.secs)}"><span>${o.label}</span></div>`).join('')}</div>
    <div class="hint" style="margin-top:26px">Altura proporcional ao tempo de concentração registrado no dia.</div>`;
}

/* ------------------------------------------------------------------- perfis */
function viewProfiles() {
  const profiles = S.boot.profiles || [];
  return `
  <div class="page-head"><div><h1>Perfis</h1><div class="sub">Cada perfil tem sua própria lista de permissões.</div></div>
    <button class="btn primary" data-act="new-profile" ${S.state.state === 'ACTIVE_SESSION' && S.state.session?.strict ? 'disabled' : ''}>Novo perfil</button></div>
  <div class="grid cards">
    ${profiles.map((p) => `
      <div class="card">
        <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start">
          <div><div class="name" style="font-size:15px;font-weight:600">${esc(p.name)}</div>
            <div class="hint" style="margin-top:4px">${esc(p.description || 'Sem descrição')}</div></div>
          ${p.strict_default ? '<span class="badge warn">rigoroso</span>' : ''}
        </div>
        <div class="divider"></div>
        <div style="display:flex;gap:18px">
          <div><div class="stat-label">Apps</div><div class="stat-value" style="font-size:19px">${p.apps.length}</div></div>
          <div><div class="stat-label">Sites</div><div class="stat-value" style="font-size:19px">${p.sites.length}</div></div>
          <div><div class="stat-label">Duração</div><div class="stat-value" style="font-size:19px">${p.default_minutes}min</div></div>
        </div>
        <div class="btn-row" style="margin-top:16px">
          <button class="btn sm" data-act="edit-profile" data-id="${p.id}">Editar</button>
          <button class="btn sm" data-act="dup-profile" data-id="${p.id}">Duplicar</button>
          <button class="btn sm danger" data-act="del-profile" data-id="${p.id}">Excluir</button>
        </div>
      </div>`).join('') || '<div class="card empty">Nenhum perfil criado.</div>'}
  </div>`;
}

function openProfileEditor(profile) {
  S.draft = profile ? JSON.parse(JSON.stringify(profile)) : {
    id: null, name: '', description: '', default_minutes: 25, strict_default: false,
    pause_every_minutes: 0, pause_length_minutes: 0, break_mode: 'keep', apps: [], sites: [],
  };
  S.modal = 'profile';
  S.tab = 'dados';
  S.appsQuery = '';
  S.appsList = [];
  renderModal();
  loadInstalled('');
}

function profileModalHtml() {
  const d = S.draft;
  const tab = S.tab || 'dados';
  const runningSet = new Set((S.running || []).map((r) => (r.exe_path || '').toLowerCase()));
  const q = (S.appsQuery || '').toLowerCase();
  const draftAppsFiltered = (d.apps || []).filter((a) => !q || (a.name || '').toLowerCase().includes(q) || (a.exe_path || '').toLowerCase().includes(q));
  let body = '';
  if (tab === 'dados') {
    body = `
      <label class="field"><span>Nome</span><input type="text" data-draft="name" value="${esc(d.name)}" placeholder="Trabalho"></label>
      <label class="field"><span>Descrição</span><input type="text" data-draft="description" value="${esc(d.description)}" placeholder="Sessões de trabalho profundo"></label>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
        <label class="field"><span>Duração padrão (min)</span><input type="number" min="1" max="480" data-draft="default_minutes" value="${d.default_minutes}"></label>
        <label class="field"><span>Modo rigoroso padrão</span>
          <label class="switch" style="margin-top:9px"><input type="checkbox" data-draft="strict_default" ${d.strict_default ? 'checked' : ''}><span class="track"></span> ativar</label></label>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px">
        <label class="field"><span>Pausa a cada (min)</span><input type="number" min="0" max="240" data-draft="pause_every_minutes" value="${d.pause_every_minutes}"></label>
        <label class="field"><span>Duração da pausa</span><input type="number" min="0" max="120" data-draft="pause_length_minutes" value="${d.pause_length_minutes}"></label>
        <label class="field"><span>Durante a pausa</span>
          <select data-draft="break_mode">
            <option value="keep" ${d.break_mode === 'keep' ? 'selected' : ''}>Manter bloqueio</option>
            <option value="free" ${d.break_mode === 'free' ? 'selected' : ''}>Liberar apps</option>
          </select></label>
      </div>
      <div class="hint">0 = sem pausas programadas.</div>`;
  } else if (tab === 'apps') {
    body = `
      <div class="toolbar">
        <input class="search" type="text" id="app-search" data-bind="appsQuery" value="${esc(S.appsQuery)}" placeholder="Pesquisar em todos os discos (C:, D:, E:…)…">
        <button class="btn sm" data-act="refresh-apps">Reindexar</button>
      </div>
      ${scanInfo()}
      <h2>Em execução agora</h2>
      <div style="max-height:150px;overflow:auto;border:1px solid var(--border);border-radius:10px;margin-bottom:12px">
        ${runningRows(d, 'draft-add-running', q)}
      </div>
      <h2>Programas indexados</h2>
      <div style="max-height:190px;overflow:auto;border:1px solid var(--border);border-radius:10px">
        ${(S.appsList || []).length ? S.appsList.map((a) => `
          <div class="row"><div class="grow"><div class="name">${esc(a.name)}${runningSet.has((a.exe_path || '').toLowerCase()) ? ' <span class="badge ok">executando</span>' : ''}</div><div class="path">${esc(a.exe_path)}</div></div>
          <button class="btn sm" data-act="draft-add-app" data-path="${esc(a.exe_path)}" data-name="${esc(a.name)}">Adicionar</button></div>`).join('')
        : `<div class="empty">${S.appsStatus && S.appsStatus.scanning ? 'Indexando…' : 'Nenhum programa indexado ainda. Clique em Reindexar.'}</div>`}
      </div>
      <div class="toolbar" style="margin-top:12px">
        <input class="search" type="text" id="manual-path" placeholder="Caminho completo ou nome do processo (ex.: C:\\Jogos\\app.exe ou Notepad.exe)">
        <button class="btn sm" data-act="draft-add-manual">Adicionar</button>
      </div>
      <div class="hint">Apps da Microsoft Store aparecem pelo nome do processo (ex.: Notepad.exe, CalculatorApp.exe) — é a única identificação disponível para eles.</div>
      <div class="divider"></div>
      <h2>Autorizados (${draftAppsFiltered.length}${q && draftAppsFiltered.length !== d.apps.length ? ` de ${d.apps.length}` : ''})</h2>
      <div class="list">
        ${d.apps.map((a, i) => ({ a, i })).filter(({ a }) => !q || (a.name || '').toLowerCase().includes(q) || (a.exe_path || '').toLowerCase().includes(q))
          .map(({ a, i }) => `<div class="row"><div class="grow"><div class="name">${esc(a.name)} ${runningSet.has((a.exe_path || '').toLowerCase()) ? '<span class="badge ok">executando</span>' : ''} ${a.match_type === 'name' ? '<span class="badge">por nome</span>' : ''}</div><div class="path">${esc(a.exe_path)}</div></div>
          <button class="btn sm danger" data-act="draft-del-app" data-idx="${i}">Remover</button></div>`).join('') || '<div class="empty">Nenhum aplicativo autorizado.</div>'}
      </div>`;
  } else {
    body = `
      <div class="toolbar">
        <input class="search" type="text" id="site-input" placeholder="github.com ou https://docs.github.com/x">
        <label class="switch" style="margin-right:8px"><input type="checkbox" id="site-sub" checked><span class="track"></span> subdomínios</label>
        <button class="btn sm" data-act="draft-add-site">Adicionar</button>
      </div>
      <div class="list">
        ${d.sites.map((s, i) => `<div class="row"><div class="grow"><div class="name">${esc(s.pattern)}</div>
          <div class="path">${s.include_subdomains ? 'inclui subdomínios' : 'somente o domínio exato'}</div></div>
          <button class="btn sm danger" data-act="draft-del-site" data-idx="${i}">Remover</button></div>`).join('') || '<div class="empty">Nenhum site autorizado — toda navegação será bloqueada durante a sessão.</div>'}
      </div>`;
  }
  return `
    <div class="modal-backdrop"><div class="modal">
      <h2>${d.id ? 'Editar perfil' : 'Novo perfil'}</h2>
      <div class="sub">${d.id ? esc(d.name) : 'Defina as permissões da sua atividade'}</div>
      <div class="tabs">
        <button class="${tab === 'dados' ? 'active' : ''}" data-act="tab" data-tab="dados">Dados</button>
        <button class="${tab === 'apps' ? 'active' : ''}" data-act="tab" data-tab="apps">Aplicativos (${d.apps.length})</button>
        <button class="${tab === 'sites' ? 'active' : ''}" data-act="tab" data-tab="sites">Sites (${d.sites.length})</button>
      </div>
      ${body}
      <div class="divider"></div>
      <div class="btn-row" style="justify-content:flex-end">
        <button class="btn ghost" data-act="close-modal">Cancelar</button>
        <button class="btn primary" data-act="save-profile">Salvar perfil</button>
      </div>
    </div></div>`;
}

function runningRows(p, act = 'add-running', q = '') {
  const apps = p.apps || [];
  const query = (q || '').toLowerCase();
  const known = (r) => apps.some((a) => {
    const av = (a.exe_path || '').toLowerCase();
    return av === (r.exe_path || '').toLowerCase() || av === (r.name || '').toLowerCase();
  });
  let list = (S.running || []).filter((r) => r.exe_path && !known(r));
  if (query) list = list.filter((r) => (r.name || '').toLowerCase().includes(query) || (r.exe_path || '').toLowerCase().includes(query));
  if (!list.length) return `<div class="empty">${query ? 'Nada em execução corresponde à busca.' : 'Nada em execução fora da allowlist.'}</div>`;
  return list.slice(0, 60).map((r) => `
    <div class="row"><div class="grow"><div class="name">${esc(r.name)}</div>
      <div class="path">${esc(r.exe_path)}${r.match_type === 'name' ? ' · por nome' : ''}</div></div>
      <button class="btn sm" data-act="${act}" data-name="${esc(r.name)}"
        data-path="${esc(r.exe_path)}" data-type="${r.match_type || 'path'}">Autorizar</button></div>`).join('');
}

/* ------------------------------------------------------------------- apps */
function viewApps() {
  const profiles = S.boot.profiles || [];
  const p = profileById(S.appsProfile) || profiles[0];
  const runningSet = new Set((S.running || []).map((r) => (r.exe_path || '').toLowerCase()));
  const q = (S.appsQuery || '').toLowerCase();
  const authFiltered = (p?.apps || []).filter((a) => !q || (a.name || '').toLowerCase().includes(q) || (a.exe_path || '').toLowerCase().includes(q));
  if (!p) return '<div class="card empty">Crie um perfil primeiro.</div>';
  return `
  <div class="page-head"><div><h1>Aplicativos</h1><div class="sub">Tudo que não está nesta lista é encerrado durante a sessão.</div></div>
    <select style="max-width:260px" data-bind="appsProfile">${profiles.map((pr) => `<option value="${pr.id}" ${pr.id === p.id ? 'selected' : ''}>${esc(pr.name)}</option>`).join('')}</select></div>
  <div class="toolbar">
    <input class="search" id="apps-search" type="text" data-bind="appsQuery" value="${esc(S.appsQuery)}" placeholder="Pesquisar em todos os discos…">
    <button class="btn sm" data-act="refresh-apps">Reindexar</button>
  </div>
  ${scanInfo()}
  <div class="card" style="margin-bottom:14px">
    <h2>Em execução agora</h2>
    <div class="hint" style="margin-bottom:10px">Autorize pelo nome do processo. Isso funciona também para apps da Microsoft Store (Bloco de Notas, Calculadora, Fotos…), que não têm caminho acessível.</div>
    <div class="list" style="max-height:220px;overflow:auto">
      ${runningRows(p, 'add-running', q)}
    </div>
  </div>
  <div class="card" style="margin-bottom:14px">
    <h2>Encontrados</h2>
    <div class="list" style="max-height:280px;overflow:auto">
      ${(S.appsList || []).map((a) => {
        const already = p.apps.some((x) => (x.exe_path || '').toLowerCase() === a.exe_path.toLowerCase());
        return `<div class="row"><div class="grow"><div class="name">${esc(a.name)}</div><div class="path">${esc(a.exe_path)}</div></div>
          ${runningSet.has(a.exe_path.toLowerCase()) ? '<span class="badge ok">executando</span>' : ''}
          <button class="btn sm" data-act="add-app" data-path="${esc(a.exe_path)}" data-name="${esc(a.name)}" ${already ? 'disabled' : ''}>${already ? 'Autorizado' : 'Autorizar'}</button></div>`;
      }).join('') || `<div class="empty">${S.appsStatus && S.appsStatus.scanning ? 'Indexando todas as unidades… aguarde.' : 'Nenhum programa indexado. Clique em Reindexar.'}</div>`}
    </div>
    <div class="toolbar" style="margin-top:12px">
      <input class="search" type="text" id="manual-path2" placeholder="Caminho completo ou nome do processo (ex.: D:\\Jogos\\game.exe ou Notepad.exe)">
      <button class="btn sm" data-act="add-manual">Adicionar</button>
    </div>
  </div>
  <div class="card"><h2>Autorizados em ${esc(p.name)} (${authFiltered.length}${q && authFiltered.length !== p.apps.length ? ` de ${p.apps.length}` : ''})</h2>
    <div class="list">${authFiltered.map((a) => `<div class="row"><div class="grow"><div class="name">${esc(a.name)} ${runningSet.has((a.exe_path || '').toLowerCase()) ? '<span class="badge ok">executando</span>' : ''} ${a.match_type === 'name' ? '<span class="badge">por nome</span>' : ''}</div><div class="path">${esc(a.exe_path)}</div></div>
      <button class="btn sm danger" data-act="del-app" data-id="${a.id}">Remover</button></div>`).join('') || '<div class="empty">Nenhum aplicativo autorizado. Sem isso, a sessão nem inicia.</div>'}
    </div></div>`;
}

/* --------------------------------------------------------------------- sites */
function viewSites() {
  const profiles = S.boot.profiles || [];
  const p = profileById(S.sitesProfile) || profiles[0];
  if (!p) return '<div class="card empty">Crie um perfil primeiro.</div>';
  return `
  <div class="page-head"><div><h1>Sites</h1><div class="sub">Allowlist aplicada pela extensão do navegador em Chrome, Brave e Edge.</div></div>
    <select style="max-width:260px" data-bind="sitesProfile">${profiles.map((pr) => `<option value="${pr.id}" ${pr.id === p.id ? 'selected' : ''}>${esc(pr.name)}</option>`).join('')}</select></div>
  <div class="card" style="margin-bottom:14px">
    <div class="toolbar" style="margin-bottom:0">
      <input class="search" type="text" id="site-input2" placeholder="instagram.com · docs.github.com · https://chatgpt.com/…">
      <label class="switch"><input type="checkbox" id="site-sub2" checked><span class="track"></span> incluir subdomínios</label>
      <button class="btn primary" data-act="add-site">Adicionar site</button>
    </div>
  </div>
  <div class="card"><h2>Autorizados em ${esc(p.name)} (${p.sites.length})</h2>
    <div class="list">${p.sites.map((s) => `<div class="row"><div class="grow"><div class="name">${esc(s.pattern)}</div>
      <div class="path">${s.include_subdomains ? 'domínio + subdomínios' : 'apenas o domínio exato'}</div></div>
      <button class="btn sm danger" data-act="del-site" data-id="${s.id}">Remover</button></div>`).join('') || '<div class="empty">Nenhum site liberado — com a extensão ativa, toda navegação será bloqueada.</div>'}
    </div></div>`;
}

/* ------------------------------------------------------------------ sessões */
function viewSessions() {
  const st = S.state || {};
  const hist = S.boot.recent || [];
  return `
  <div class="page-head"><div><h1>Sessões</h1><div class="sub">Histórico real, gravado no banco local.</div></div></div>
  ${isActive() && st.session ? sessionCard(st.session, st) : '<div class="card"><h2>Nenhuma sessão ativa</h2><div class="hint">Volte ao dashboard para iniciar uma concentração.</div><div class="btn-row" style="margin-top:14px"><button class="btn primary" data-act="go-start">Nova sessão</button></div></div>'}
  <div class="card" style="margin-top:14px"><h2>Histórico</h2>
    ${hist.length ? `<div class="list">${hist.map((s) => `<div class="row">
      <span class="badge ${s.status === 'completed' ? 'ok' : 'warn'}">${s.status === 'completed' ? 'concluída' : 'interrompida'}</span>
      <div class="grow"><div class="name">${esc(s.profile_name)} ${s.strict ? '<span class="badge">rigoroso</span>' : ''}</div>
        <div class="path">${fmtDateTime(s.started_at)} → ${fmtTime(s.ended_at)} · ${esc(s.end_reason || '')}</div></div>
      <div class="meta">${fmtDur(s.focus_seconds)} · ${s.blocked_apps + s.blocked_sites} bloqueios</div></div>`).join('')}</div>`
    : '<div class="empty">Sem sessões registradas.</div>'}
  </div>`;
}

/* ------------------------------------------------------------------ stats */
function viewStats() {
  const stats = S.boot.stats || {};
  return `
  <div class="page-head"><div><h1>Estatísticas</h1><div class="sub">Tentativas bloqueadas são registradas como acesso não autorizado, não como procrastinação.</div></div></div>
  <div class="grid cols-3">
    <div class="card tight"><div class="stat-label">Tempo de concentração</div><div class="stat-value">${fmtDur(stats.focus_seconds || 0)}</div></div>
    <div class="card tight"><div class="stat-label">Sessões concluídas</div><div class="stat-value">${stats.sessions_completed || 0}</div><div class="stat-hint">${stats.sessions_interrupted || 0} interrompidas</div></div>
    <div class="card tight"><div class="stat-label">Perfil mais usado</div><div class="stat-value" style="font-size:19px">${esc(stats.top_profile || '—')}</div><div class="stat-hint">média ${fmtDur(stats.avg_session_seconds || 0)} por sessão</div></div>
  </div>
  <div class="card" style="margin-top:14px"><h2>Concentração por dia (14 dias)</h2>${chartHtml(stats.daily || [], 14)}</div>
  <div class="card" style="margin-top:14px"><h2>Por perfil</h2>
    <div class="list">${(stats.per_profile || []).map((r) => `<div class="row"><div class="grow"><div class="name">${esc(r.name)}</div><div class="path">${r.sessions} sessões</div></div><div class="meta">${fmtDur(r.seconds)}</div></div>`).join('') || '<div class="empty">Sem dados ainda.</div>'}</div>
  </div>`;
}

/* ------------------------------------------------------------------ config */
function viewConfig() {
  const s = S.boot.settings || {};
  return `
  <div class="page-head"><div><h1>Configurações</h1><div class="sub">Tudo é local. Nada é enviado para servidores.</div></div></div>
  <div class="grid cols-2">
    <div class="card">
      <h2>Comportamento</h2>
      <label class="switch" style="margin-bottom:14px"><input type="checkbox" data-setting="autostart" ${s.autostart === '1' ? 'checked' : ''}><span class="track"></span> Iniciar com o Windows</label><br>
      <label class="switch" style="margin-bottom:14px"><input type="checkbox" data-setting="notifications" ${s.notifications === '1' ? 'checked' : ''}><span class="track"></span> Notificações do Windows</label>
      <label class="field" style="margin-top:6px"><span>Política de recuperação após falha</span>
        <select data-setting="recovery_policy">
          <option value="ask" ${s.recovery_policy === 'ask' ? 'selected' : ''}>Perguntar ao abrir</option>
          <option value="resume" ${s.recovery_policy === 'resume' ? 'selected' : ''}>Retomar automaticamente</option>
          <option value="end" ${s.recovery_policy === 'end' ? 'selected' : ''}>Encerrar a sessão</option>
        </select></label>
      <label class="field"><span>Espera da recuperação de emergência (segundos)</span>
        <input type="number" min="10" max="600" data-setting="recovery_wait_seconds" value="${esc(s.recovery_wait_seconds || '60')}"></label>
      <div class="divider"></div>
      <label class="field"><span>Código de recuperação de emergência ${s.recovery_code_set ? '<span class="badge ok">definido</span>' : '<span class="badge warn">não definido</span>'}</span>
        <div style="display:flex;gap:8px"><input type="password" id="code-input" placeholder="novo código (mín. 4 caracteres)"><button class="btn sm" data-act="set-code">Salvar</button></div></label>
    </div>
    <div class="card">
      <h2>Extensão do navegador</h2>
      <div class="hint" style="margin-bottom:12px">
        Status: <span class="badge ${S.state.protection?.extension_connected ? 'ok' : 'warn'}">${S.state.protection?.extension_connected ? 'conectada' : 'desconectada'}</span>
        ${S.state.protection?.extension_version ? `<span class="badge">v${esc(S.state.protection.extension_version)}</span>` : ''}
        &nbsp;Host nativo: <span class="badge ${S.boot.native_host_installed ? 'ok' : 'err'}">${S.boot.native_host_installed ? 'instalado' : 'não instalado'}</span>
      </div>
      ${S.state.protection?.extension_outdated ? `<div class="hint" style="margin-bottom:12px;color:var(--warn)">
        <b>Extensão desatualizada</b> (em uso: ${esc(S.state.protection.extension_version || 'antiga')}, em disco: v${esc(S.state.protection.extension_expected)}).
        Abra <span class="mono">edge://extensions</span>, ative o modo do desenvolvedor e clique em <b>Recarregar</b> na extensão FocusLock. Sem isso, abas já abertas e novas regras não são aplicadas.
      </div>` : ''}
      <div class="btn-row" style="margin-bottom:14px">
        <button class="btn" data-act="install-host">1. Instalar host nativo</button>
        <button class="btn" data-act="open-ext-folder">2. Abrir pasta da extensão</button>
        <button class="btn" data-act="check-ext">Testar conexão</button>
      </div>
      <div class="hint">
        Depois de instalar o host: abra <span class="mono">edge://extensions</span> (ou <span class="mono">chrome://extensions</span> / <span class="mono">brave://extensions</span>), ligue <b>Modo do desenvolvedor</b>, clique em <b>Carregar sem compactação</b> e escolha a pasta que o botão 2 abriu.<br><br>
        A extensão precisa estar <b>ativa e habilitada</b> no navegador que você usa. Se o status acima ficar “desconectada” durante a sessão, o FocusLock avisa que os sites não estão sendo bloqueados.
      </div>
    </div>
  </div>
  <div class="card" style="margin-top:14px">
    <h2>Limitações conhecidas</h2>
    <div class="hint">
      • O Windows não permite impedir a criação de processos sem driver de kernel: aplicativos não autorizados são <b>encerrados em ~1s</b>, não impedidos de abrir.<br>
      • Apenas navegadores com a extensão instalada são filtrados; outros navegadores aparecem como "sem cobertura".<br>
      • Um usuário administrador sempre pode encerrar o FocusLock ou editar o banco local — não há (nem deve haver) ocultação ou persistência forçada.<br>
      • Nada aqui é um driver, keylogger ou serviço de coleta: os dados ficam em <span class="mono">%LOCALAPPDATA%\\FocusLock\\focuslock.db</span>.
    </div>
  </div>`;
}

/* -------------------------------------------------------------------- modal */
function renderModal() {
  const root = $('#modal-root');
  if (!S.modal) { root.innerHTML = ''; return; }
  if (S.modal === 'profile') root.innerHTML = profileModalHtml();
  else if (S.modal === 'start') root.innerHTML = startModalHtml();
  else if (S.modal === 'emergency') root.innerHTML = emergencyModalHtml();
  else if (S.modal === 'recovery') root.innerHTML = recoveryModalHtml();
}

function startModalHtml() {
  const info = S.preflight || { open_apps: [] };
  const p = profileById(S.pickProfile);
  const open = info.open_apps || [];
  return `<div class="modal-backdrop"><div class="modal">
    <h2>Confirmar sessão</h2>
    <div class="sub">${esc(p?.name || '')} · ${S.minutes} minutos · ${S.strict ? 'modo rigoroso' : 'modo normal'}</div>
    <div class="list">
      <div class="row"><div class="grow"><div class="name">Aplicativos liberados</div></div><div class="meta">${p?.apps.length || 0}</div></div>
      <div class="row"><div class="grow"><div class="name">Sites liberados</div></div><div class="meta">${p?.sites.length || 0}</div></div>
      <div class="row"><div class="grow"><div class="name">Tipo de bloqueio</div></div><div class="meta">allowlist de apps + navegação</div></div>
    </div>
    ${open.length ? `<div class="divider"></div>
      <div class="hint" style="color:var(--warn)"><b>Atenção:</b> estes aplicativos estão abertos e NÃO estão autorizados. Eles serão encerrados ao iniciar e <b>reabertos automaticamente quando a sessão terminar</b> — salve seu trabalho antes de continuar.</div>
      <div class="list" style="margin-top:10px;max-height:170px;overflow:auto">
        ${open.map((a) => `<div class="row"><div class="grow"><div class="name">${esc(a.name)}</div><div class="path">${esc(a.exe_path)}</div></div></div>`).join('')}
      </div>` : '<div class="hint" style="margin-top:12px">Nenhum aplicativo não autorizado aberto no momento.</div>'}
    <div class="divider"></div>
    <div class="btn-row" style="justify-content:flex-end">
      <button class="btn ghost" data-act="close-modal">Cancelar</button>
      ${open.length ? `
        <button class="btn" data-act="confirm-start" data-close="0">Iniciar sem encerrar</button>
        <button class="btn primary" data-act="confirm-start" data-close="1">Encerrar ${open.length} app(s) e iniciar</button>`
      : `<button class="btn primary" data-act="confirm-start" data-close="0">Iniciar sessão</button>`}
    </div>
  </div></div>`;
}

function emergencyModalHtml() {
  const e = S.emergency || {};
  const left = Math.max(0, Math.ceil((e.pending_until || 0) - Date.now() / 1000));
  return `<div class="modal-backdrop"><div class="modal">
    <h2>Recuperação de emergência</h2>
    <div class="sub">Encerra a sessão e libera todos os recursos. A interrupção fica registrada no histórico.</div>
    ${!e.pending_until ? `<div class="hint">Será necessário aguardar ${e.wait_seconds || 60}s antes de confirmar.</div>
      <div class="btn-row" style="margin-top:16px;justify-content:flex-end">
        <button class="btn ghost" data-act="close-modal">Cancelar</button>
        <button class="btn danger" data-act="emergency-request">Solicitar recuperação</button></div>`
    : `<div class="hint">${left > 0 ? `Aguarde <b id="emg-left">${left}</b>s para confirmar.` : 'Você já pode confirmar.'}</div>
      ${e.code_required ? '<label class="field" style="margin-top:14px"><span>Código de recuperação</span><input type="password" id="emg-code" placeholder="código definido nas configurações"></label>' : ''}
      <div class="btn-row" style="margin-top:16px;justify-content:flex-end">
        <button class="btn ghost" data-act="close-modal">Cancelar</button>
        <button class="btn danger" data-act="emergency-confirm" ${left > 0 ? 'disabled' : ''}>Confirmar interrupção</button></div>`}
  </div></div>`;
}

function recoveryModalHtml() {
  const st = S.state || {};
  const s = st.session || {};
  return `<div class="modal-backdrop"><div class="modal">
    <h2>Sessão recuperada</h2>
    <div class="sub">O aplicativo foi fechado com uma sessão em andamento.</div>
    <div class="list">
      <div class="row"><div class="grow"><div class="name">Perfil</div></div><div class="meta">${esc(s.profile_name || '')}</div></div>
      <div class="row"><div class="grow"><div class="name">Tempo restante</div></div><div class="meta">${fmtDur((s.planned_seconds || 0) - (s.focus_seconds || 0))}</div></div>
    </div>
    <div class="hint" style="margin-top:12px">Retomar reaplica os bloqueios. Encerrar registra a sessão como interrompida.</div>
    <div class="btn-row" style="margin-top:16px;justify-content:flex-end">
      <button class="btn ghost" data-act="recovery-end">Encerrar sessão</button>
      <button class="btn primary" data-act="recovery-resume">Retomar</button>
    </div>
  </div></div>`;
}

/* -------------------------------------------------------------------- ações */
const ACTIONS = {
  'go-start'() {
    S.view = 'dashboard'; location.hash = 'dashboard'; window.scrollTo(0, 0);
    // Já no dashboard o clique antes não fazia nada: abre o fluxo de início.
    if (!isActive()) ACTIONS['start-session']();
  },
  'new-profile'() { openProfileEditor(null); },
  'edit-profile'(d) { const p = profileById(Number(d.id)); if (p) openProfileEditor(p); },
  async 'dup-profile'(d) {
    const name = prompt('Nome do novo perfil:', (profileById(Number(d.id))?.name || 'Perfil') + ' (cópia)');
    if (!name) return;
    try { await API.post('/api/profiles/duplicate', { id: Number(d.id), name }); await loadBoot(); render(); toast('Perfil duplicado', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'del-profile'(d) {
    if (!confirm('Excluir este perfil? As sessões do histórico são mantidas.')) return;
    try { await API.post('/api/profiles/delete', { id: Number(d.id) }); await loadBoot(); render(); toast('Perfil excluído', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
  },
  'set-minutes'(d) { S.minutes = Number(d.min); S.minutesTouched = true; render(); },
  async 'start-session'() {
    const p = profileById(S.pickProfile);
    if (!p) return toast('Crie um perfil primeiro', 'err');
    if (!p.apps.length) return toast('Adicione aplicativos ao perfil antes de iniciar', 'err');
    try {
      S.preflight = await API.post('/api/session/preflight', { profile_id: p.id });
      S.modal = 'start'; renderModal();
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'confirm-start'(d) {
    try {
      await API.post('/api/session/start', {
        profile_id: S.pickProfile, minutes: S.minutes, strict: S.strict,
        close_existing: d.close === '1',
      });
      S.modal = null; renderModal();
      await refreshState(true);
      toast('Sessão iniciada', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'stop-session'() {
    if (!confirm('Encerrar a sessão agora? Ela será registrada como interrompida.')) return;
    try { await API.post('/api/session/stop', {}); await refreshState(true); toast('Sessão encerrada'); }
    catch (e) { toast(e.message, 'err'); }
  },
  'emergency-open'() { S.emergency = { wait_seconds: Number(S.boot.settings.recovery_wait_seconds || 60) }; S.modal = 'emergency'; renderModal(); },
  async 'emergency-request'() {
    try {
      const r = await API.post('/api/session/emergency/request', {});
      S.emergency = r; renderModal();
      const iv = setInterval(() => {
        if (!S.emergency || !S.emergency.pending_until) return clearInterval(iv);
        if (S.modal === 'emergency') renderModal();
        if (Date.now() / 1000 > S.emergency.pending_until) clearInterval(iv);
      }, 1000);
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'emergency-confirm'() {
    const code = $('#emg-code')?.value || '';
    try { await API.post('/api/session/emergency/confirm', { code }); S.modal = null; S.emergency = null; renderModal(); await refreshState(true); toast('Sessão interrompida por emergência'); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'recovery-resume'() {
    try { await API.post('/api/recovery/resume', {}); S.modal = null; renderModal(); await refreshState(true); toast('Sessão retomada', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'recovery-end'() {
    try { await API.post('/api/recovery/end', {}); S.modal = null; renderModal(); await refreshState(true); toast('Sessão encerrada'); }
    catch (e) { toast(e.message, 'err'); }
  },
  'close-modal'() { S.modal = null; renderModal(); },
  tab(d) { S.tab = d.tab; S.focusId = null; renderModal(); if (d.tab === 'apps' && S.draft?.id && !S.appsList.length) loadInstalled(''); },
  async 'refresh-apps'() { await loadInstalled(S.appsQuery, true); renderModal(); },
  'draft-add-app'(d) {
    if (S.draft.apps.some((a) => a.exe_path.toLowerCase() === d.path.toLowerCase())) return toast('Já autorizado');
    S.draft.apps.push({ name: d.name, exe_path: d.path, match_type: 'path' });
    renderModal();
  },
  'draft-del-app'(d) { S.draft.apps.splice(Number(d.idx), 1); renderModal(); },
  'draft-add-manual'() {
    const v = $('#manual-path')?.value?.trim(); if (!v) return toast('Informe o caminho', 'err');
    const isName = !v.includes('\\') && !v.includes('/') && v.toLowerCase().endsWith('.exe');
    S.draft.apps.push({ name: v.split('\\').pop(), exe_path: v, match_type: isName ? 'name' : 'path' });
    renderModal();
  },
  'draft-add-site'() {
    const v = $('#site-input')?.value?.trim(); if (!v) return toast('Informe o domínio', 'err');
    const sub = $('#site-sub')?.checked ?? true;
    const clean = v.replace(/^https?:\/\//i, '').split('/')[0].replace(/^www\./i, '').toLowerCase();
    if (!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(clean)) return toast('Domínio inválido', 'err');
    if (S.draft.sites.some((s) => s.pattern === clean)) return toast('Já autorizado');
    S.draft.sites.push({ pattern: clean, include_subdomains: sub });
    renderModal();
  },
  'draft-del-site'(d) { S.draft.sites.splice(Number(d.idx), 1); renderModal(); },
  async 'save-profile'() {
    const d = S.draft;
    if (!d.name.trim()) return toast('Informe o nome do perfil', 'err');
    const body = {
      id: d.id, name: d.name, description: d.description, default_minutes: Number(d.default_minutes) || 25,
      strict_default: !!d.strict_default, pause_every_minutes: Number(d.pause_every_minutes) || 0,
      pause_length_minutes: Number(d.pause_length_minutes) || 0, break_mode: d.break_mode,
    };
    try {
      const saved = await API.post('/api/profiles', body);
      const id = saved.profile.id;
      const remote = saved.profile;
      const remoteApps = remote.apps || [];
      const remoteSites = remote.sites || [];
      for (const a of d.apps) {
        if (!remoteApps.some((x) => x.exe_path.toLowerCase() === a.exe_path.toLowerCase())) {
          await API.post('/api/apps', { profile_id: id, name: a.name, exe_path: a.exe_path, match_type: a.match_type });
        }
      }
      for (const a of remoteApps) {
        if (!d.apps.some((x) => x.exe_path.toLowerCase() === a.exe_path.toLowerCase())) {
          await API.post('/api/apps/delete', { id: a.id });
        }
      }
      for (const s of d.sites) {
        if (!remoteSites.some((x) => x.pattern === s.pattern)) {
          await API.post('/api/sites', { profile_id: id, pattern: s.pattern, include_subdomains: s.include_subdomains });
        }
      }
      for (const s of remoteSites) {
        if (!d.sites.some((x) => x.pattern === s.pattern)) await API.post('/api/sites/delete', { id: s.id });
      }
      S.modal = null; renderModal();
      await loadBoot(); render(); toast('Perfil salvo', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'add-app'(d) {
    try {
      await API.post('/api/apps', { profile_id: S.appsProfile, name: d.name, exe_path: d.path, match_type: d.type || 'path' });
      await loadBoot(); render(); toast('Aplicativo autorizado', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  },
  'draft-add-running'(d) {
    const key = (d.path || '').toLowerCase();
    if (S.draft.apps.some((a) => (a.exe_path || '').toLowerCase() === key)) return toast('Já autorizado');
    S.draft.apps.push({ name: d.name, exe_path: d.path, match_type: d.type || 'name' });
    renderModal();
  },
  async 'add-running'(d) {
    const pid = S.appsProfile || (S.boot.profiles[0] || {}).id;
    try {
      await API.post('/api/apps', { profile_id: pid, name: d.name, exe_path: d.path, match_type: d.type || 'name' });
      await loadBoot(); render(); toast('Aplicativo autorizado', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'add-manual'() {
    const v = $('#manual-path2')?.value?.trim(); if (!v) return toast('Informe o caminho', 'err');
    const isName = !v.includes('\\') && !v.includes('/') && v.toLowerCase().endsWith('.exe');
    const pid = S.appsProfile || (S.boot.profiles[0] || {}).id;
    try {
      await API.post('/api/apps', { profile_id: pid, name: v.split('\\').pop(), exe_path: v, match_type: isName ? 'name' : 'path' });
      await loadBoot(); render(); toast('Aplicativo autorizado', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'del-app'(d) {
    try { await API.post('/api/apps/delete', { id: Number(d.id) }); await loadBoot(); render(); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'add-site'() {
    const v = $('#site-input2')?.value?.trim(); if (!v) return toast('Informe o domínio', 'err');
    const pid = S.sitesProfile || (S.boot.profiles[0] || {}).id;
    try {
      await API.post('/api/sites', { profile_id: pid, pattern: v, include_subdomains: $('#site-sub2')?.checked ?? true });
      await loadBoot(); render(); toast('Site autorizado', 'ok');
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'del-site'(d) {
    try { await API.post('/api/sites/delete', { id: Number(d.id) }); await loadBoot(); render(); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'set-code'() {
    const code = $('#code-input')?.value || '';
    try { await API.post('/api/security/code', { code }); await loadBoot(); render(); toast('Código de recuperação salvo', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'install-host'() {
    try {
      const r = await API.post('/api/nativehost/install', {});
      await loadBoot(); render();
      toast(r.ok ? 'Host nativo instalado' : 'Falha ao instalar. Veja o terminal.', r.ok ? 'ok' : 'err');
    } catch (e) { toast(e.message, 'err'); }
  },
  async 'open-ext-folder'() {
    try { await API.post('/api/open', { target: 'extension' }); toast('Pasta da extensão aberta no Explorer', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
  },
  async 'check-ext'() {
    await refreshState(true);
    const ok = S.state.protection && S.state.protection.extension_connected;
    toast(ok ? 'Extensão conectada e pronta.' : 'Extensão NÃO conectada: carregue-a no navegador e mantenha-o aberto.',
      ok ? 'ok' : 'err');
  },
};

/* --------------------------------------------------------- delegação de eventos */
document.addEventListener('click', (ev) => {
  const el = ev.target.closest('[data-act]');
  if (!el) return;
  const fn = ACTIONS[el.dataset.act];
  if (fn) { ev.preventDefault(); fn(el.dataset, el, ev); }
});

document.addEventListener('input', (ev) => {
  const el = ev.target;
  const bind = el.dataset.bind;
  if (!bind) return;
  if (bind === 'pickProfile') { S.pickProfile = Number(el.value); const p = profileById(S.pickProfile); if (p) { S.minutes = p.default_minutes; } S.minutesTouched = false; render(); }
  else if (bind === 'appsProfile') { S.appsProfile = Number(el.value); S.appsList = []; render(); loadInstalled(''); }
  else if (bind === 'sitesProfile') { S.sitesProfile = Number(el.value); render(); }
  else if (bind === 'appsQuery') {
    S.appsQuery = el.value; S.focusId = el.id;
    clearTimeout(window.__appTimer);
    window.__appTimer = setTimeout(() => loadInstalled(S.appsQuery), 300);
  }
  else if (bind === 'minutes') { S.minutes = Math.max(1, Math.min(480, Number(el.value) || 1)); S.minutesTouched = true; }
});

document.addEventListener('change', async (ev) => {
  const el = ev.target;
  if (el.dataset.setting) {
    const body = {};
    body[el.dataset.setting] = el.type === 'checkbox' ? (el.checked ? '1' : '0') : el.value;
    try { await API.post('/api/settings', body); await loadBoot(); render(); toast('Configuração salva', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
    return;
  }
  if (el.dataset.bind === 'strict') { S.strict = el.checked; render(); return; }
  const draft = el.dataset.draft;
  if (draft) {
    S.draft[draft] = el.type === 'checkbox' ? el.checked : (el.type === 'number' ? Number(el.value) || 0 : el.value);
  }
});

/* ------------------------------------------------------------------ carga */
async function loadInstalled(query, refresh = false) {
  try {
    const r = await API.get('/api/apps/installed?q=' + encodeURIComponent(query || '') + (refresh ? '&refresh=1' : ''));
    S.appsList = r.apps || [];
    S.appsStatus = r.status || null;
    if (S.modal === 'profile') renderModal(); else render();
    if (S.appsStatus && S.appsStatus.scanning) {
      clearTimeout(window.__scanTimer);
      window.__scanTimer = setTimeout(() => loadInstalled(S.appsQuery), 2500);
    }
  } catch (e) { toast(e.message, 'err'); }
}

async function refreshState(force = false) {
  try {
    const st = await API.get('/api/state');
    const prevKey = S.state ? `${S.state.state}:${S.state.session?.id || 0}` : '';
    S.state = st;
    const key = `${st.state}:${st.session?.id || 0}`;
    if (force || key !== prevKey) {
      await loadBoot();
      render();
      if (st.state === 'RECOVERY' && S.modal !== 'recovery') { S.modal = 'recovery'; renderModal(); }
      if (st.state !== 'RECOVERY' && S.modal === 'recovery') { S.modal = null; renderModal(); }
    } else {
      syncSidebar();
      tickTimer();
      if (S.modal === 'recovery') renderModal();
    }
  } catch (e) {
    /* servidor reiniciando ou fechado — tenta de novo no próximo ciclo */
  }
}

async function main() {
  try {
    await loadBoot();
    if (S.state.state === 'RECOVERY') { S.modal = 'recovery'; renderModal(); }
    render();
    setInterval(() => refreshState(false), 1000);
    setInterval(async () => { try { const r = await API.get('/api/apps/running'); S.running = r.running; } catch (_) {} }, 8000);
  } catch (e) {
    $('#view').innerHTML = `<div class="card"><h2>Falha ao conectar</h2><div class="hint">${esc(e.message)}<br>Verifique se o FocusLock está em execução e recarregue.</div></div>`;
  }
}

window.addEventListener('hashchange', () => {
  const v = location.hash.replace('#', '') || 'dashboard';
  S.view = v; S.focusId = null; render();
});
S.view = location.hash.replace('#', '') || 'dashboard';
main();
