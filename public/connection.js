function viewPref(key, fallback) {
  try { return JSON.parse(localStorage.getItem('orgboard.view.'+key)) ?? fallback; }
  catch { return fallback; }
}
function saveViewPref(key, value) {
  try { localStorage.setItem('orgboard.view.'+key, JSON.stringify(value)); } catch {}
}
const pinnedAgents = new Set(viewPref('pins', []).filter?.(v => typeof v === 'string') || []);
const samplePins = new Set();
let compactView = viewPref('compact', false) === true;
function pinKey(card) { return card?.orgId || card?.org?.id || card?.id; }
function isPinned(card) { return (state.demo ? samplePins : pinnedAgents).has(pinKey(card)); }
function togglePin(card) {
  const key = pinKey(card); if (!key) return;
  const pins = state.demo ? samplePins : pinnedAgents;
  if (pins.has(key)) pins.delete(key); else pins.add(key);
  if (!state.demo) saveViewPref('pins', [...pins]);
  renderNow();
}
function renderConnectionTools() {
  const root = $('connection-tools'); if (!root) return;
  root.hidden = !!state.demo;
  if (state.demo) { root.replaceChildren(); return; }
  const offline = navigator.onLine === false;
  const stale = state.disconnected || offline;
  const time = state.receivedAt ? state.receivedAt.toLocaleTimeString(currentLang(), {hour:'2-digit',minute:'2-digit',second:'2-digit'}) : t('net.never');
  root.classList.toggle('needs-connection', stale);
  root.innerHTML = `<details class="connection-drawer"><summary><span class="connection-orbit" aria-hidden="true">${stale?'↻':'✓'}</span><span><strong>${escapeHtml(t(stale ? offline?'net.offline':'net.retrying':'net.healthy'))}</strong><small>${escapeHtml(t('net.last'))} · ${escapeHtml(time)}</small></span><span class="connection-expand" aria-hidden="true">⌄</span></summary><div class="connection-body"><p>${escapeHtml(t('net.auto'))}</p><div class="connection-stats"><span>${escapeHtml(t('net.response'))}<b>${lastRoundTrip === null ? '—' : (lastRoundTrip / 1000).toFixed(1)+'s'}</b></span><span>${escapeHtml(t('net.last'))}<b>${escapeHtml(time)}</b></span></div><div class="connection-actions"><button type="button" id="reconnect-now">${escapeHtml(t('net.retry'))}</button><button type="button" id="toggle-density" aria-pressed="${compactView}">${escapeHtml(t(compactView?'net.roomy':'net.dense'))}</button></div></div></details>`;
  root.querySelector('details').open = !!state.connectionOpen;
  root.querySelector('details').addEventListener('toggle', e => state.connectionOpen = e.target.open);
  $('reconnect-now').onclick = () => { $('reconnect-now').disabled = true; void reconnectNow(); };
  $('toggle-density').onclick = () => {
    compactView = !compactView; saveViewPref('compact',compactView);
    document.body.classList.toggle('compact-view',compactView); renderConnectionTools();
  };
}
function setupConnectionTools() {
  document.body.classList.toggle('compact-view',compactView);
  window.addEventListener('online', () => { if (!state.demo && !state.authRequired) void reconnectNow(); });
  window.addEventListener('offline', () => {
    if (state.demo) return;
    state.disconnected = true; document.body.classList.add('is-stale');
    invalidateFlow(); displayFlow(null);
    renderConnection(); if (!state.detail) renderNow(); renderCounts();
  });
  document.addEventListener('visibilitychange', () => {
    if (state.demo) return;
    if (document.hidden) clearTimeout(state.liveTimer);
    else if (!state.authRequired) void reconnectNow();
  });
}
