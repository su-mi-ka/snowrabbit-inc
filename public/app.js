
const $ = (id) => document.getElementById(id);

async function loadBrand() {
  const generation = boardGeneration;
  try {
    const brand = await api("/api/brand");
    if (generation !== boardGeneration) return;
    state.brand = brand;
  } catch {
    if (generation !== boardGeneration) return;
  }
  applyChrome();
}

function applyChrome() {
  const brand=state.brand || state.overview && state.overview.brand;
  const name = brandName(brand);
  const accent=brand?.accentColor || brand?.colors?.accent || brand?.accent;if(accent && CSS.supports("color",accent))document.documentElement.style.setProperty("--accent",accent);
  document.querySelector(".workspace-watermark")?.replaceChildren(document.createTextNode(name));
  document.title = name;
  const apple = document.querySelector('meta[name="apple-mobile-web-app-title"]');
  if (apple) apple.setAttribute("content", name);
  const bootBrand=$("loading-brand"),bootLabel=$("loading-label");if(bootBrand)bootBrand.textContent=name;if(bootLabel)bootLabel.textContent=t("connecting");
  const title = $("app-title");
  if (title) title.textContent = name;
  const tag = $("app-tagline");
  if (tag) tag.textContent = t("tagline");
  const loginTitle = $("login-title");
  if (loginTitle) loginTitle.textContent = name;
  const lead = $("login-lead");
  if (lead) lead.textContent = t("loginLead");
  const user = $("username");
  if (user) user.setAttribute("placeholder", t("usernamePlaceholder"));
  const pw = $("password");
  if (pw) pw.setAttribute("placeholder", t("passwordPlaceholder"));
  const ul=$("login-user-label"),pl=$("login-pass-label");if(ul)ul.textContent=t("ui.username");if(pl)pl.textContent=t("ui.password");
  document.querySelector(".header-menu>summary")?.setAttribute("aria-label",t("ui.menu"));
  const loginBtn = $("login-btn");
  if (loginBtn) loginBtn.textContent = t("enter");
  const refresh = $("refresh");
  if (refresh) refresh.textContent = t("refresh");
  const conn = $("conn-label");
  if (conn && !state.overview) conn.textContent = t("connecting");
  const navNow = $("nav-now");
  if (navNow) navNow.textContent = t("ui.team");
  const preview = $("flow-preview");
  if (preview) preview.textContent = t("flow.preview");
  const demoIndicator = $("demo-indicator");
  if (demoIndicator) {
    demoIndicator.hidden = !state.demo;
    demoIndicator.textContent = t("flow.sample");
  }
  window.BoardFlow?.appearance(currentLang(), brand);
  const navBench = $("nav-bench");
  if (navBench) navBench.textContent = t("bench");
  const navSet = $("nav-settings");
  if (navSet) navSet.textContent = t("settings");
  document.querySelectorAll("[data-lang]").forEach((btn) => {
    btn.classList.toggle("on", btn.getAttribute("data-lang") === currentLang());
  });

  const wsBtn = $("btn-workspace");
  if (wsBtn) wsBtn.textContent = t("workspaceEnter");
  const redactBtn = $("btn-redact");
  if (redactBtn) {
    redactBtn.textContent = state.redactPreviews ? t("redactOn") : t("redactOff");
    redactBtn.setAttribute("aria-pressed", state.redactPreviews ? "true" : "false");
  }
  const wsExit = $("workspace-exit");
  if (wsExit) wsExit.textContent = t("workspaceExit");
  renderHeaderReports();
}


function changeLang(lang) {
  setLang(lang);
  const url = new URL(location.href);
  if (url.searchParams.has("lang") || state.demo) {
    url.searchParams.set("lang", lang);
    history.replaceState(history.state, "", url);
  }
  if (state.demo) {
    renderSampleBoard();
    return;
  }
  applyChrome();
  if (state.overview) renderAll();
  invalidateFlow();
  void refreshFlow();
}

const state = { overview: null, detail: null, panel: "now", showReason: false, brand: null, workspaceOpen: false, redactPreviews: false, liveSeen: new Set(), liveReady: false, liveTimer: null, query: "", filter: "all", familyOpen: new Set(), selectedWorkers: new Set(), disconnected: false };
state.demo = false;
let boardGeneration = 0;
let writeRequests = 0;
const cancellableRequests = new Set();

let flowRequest = null;
let flowUpdatedAt = 0;
let flowSnapshot = null;
let flowPeople = new Map();
const FLOW_REFRESH_MS = 60000;

function invalidateFlow() {
  flowRequest?.abort();
  flowRequest = null;
  flowUpdatedAt = 0;
  flowSnapshot = null;
  flowPeople = new Map();
  window.BoardFlow?.clear({lang: currentLang()});
}

function displayFlow(snapshot) {
  flowSnapshot = snapshot;
  flowPeople = new Map((snapshot?.agents || []).map(person => [person.id, person]));
  window.BoardFlow?.render(snapshot, {lang: currentLang(), demo: state.demo, authRequired: state.authRequired});
}

function syncFlowVisibility() {
  const root = $("flow-root");
  if (root) root.hidden = !!state.detail || state.panel !== "now";
  document.body.classList.toggle("showing-agent-detail", !!state.detail && state.panel === "now");
}

async function refreshFlow(force = false) {
  syncFlowVisibility();
  if (state.demo || !state.overview?.ok || state.authRequired || state.disconnected ||
      state.detail || state.panel !== "now" || document.hidden || !window.FlowData || flowRequest) return;
  if (!force && Date.now() - flowUpdatedAt < FLOW_REFRESH_MS) return;
  const request = new AbortController();
  flowRequest = request;
  try {
    const snapshot = await FlowData.load(currentLang(), state.overview, request.signal);
    if (flowRequest !== request) return;
    displayFlow(snapshot);
    if (!state.detail && state.panel === "now") renderNow();
  } catch (error) {
    if (flowRequest !== request) return;
    if (error.status === 401 || error.status === 403) { stopLivePoll(); showLogin(); }
    else displayFlow(null);
  } finally {
    if (flowRequest === request) {
      flowUpdatedAt = Date.now();
      flowRequest = null;
    }
  }
}

async function api(path, options = {}) {
  if (state.demo) throw new Error(t("flow.sample"));
  const generation = boardGeneration;
  const controller = new AbortController();
  const abortFromCaller = () => controller.abort();
  if (options.signal?.aborted) controller.abort();
  else options.signal?.addEventListener("abort", abortFromCaller, {once: true});
  const writing = !!options.method && !["GET", "HEAD"].includes(options.method) && path !== "/api/attachments";
  if (writing) writeRequests++;
  else cancellableRequests.add(controller);
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs || (options.method && options.method !== "GET" ? 90000 : 25000));
  let res;
  try {
    res = await fetch(path, {
      ...options,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      signal: controller.signal,
      cache: "no-store",
    });
    // Read the body within the deadline, not only the response headers.
    const text = await res.text();
    try { res.bodyData = text ? JSON.parse(text) : {}; }
    catch (error) {
      if (res.ok) throw error;
      res.bodyData = {};
    }
  } catch (err) {
    if (controller.signal.aborted) throw new Error(t("net.timeout"));
    throw err;
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener("abort", abortFromCaller);
    if (writing) writeRequests--;
    cancellableRequests.delete(controller);
  }
  if (generation !== boardGeneration) throw new Error("Board changed");
  const data = res.bodyData;
  if (res.status === 401) {
    stopLivePoll();
    showLogin(data.error || "unauthorized");
    const err = new Error("unauthorized");
    err.unauthorized = true;
    throw err;
  }
  if (!res.ok) {
    const err = new Error(data.error || `HTTP ${res.status}`);
    err.status = res.status;
    err.code = data.code || "";
    throw err;
  }
  return data;
}

function showLogin(message) {
  if (state.demo) return;
  if (!state.authRequired) {
    boardGeneration++;
    for (const controller of cancellableRequests) controller.abort();
    stopLivePoll();
    overviewRequest = null;
    headerReports = null;
    headerReportsRequest = false;
    state.overview = state.detail = state.io = state.receivedAt = null;
    if (state.workspaceOpen) exitWorkspace();
    closeModal();
    for (const id of ["now-root","counts","connection-tools","header-reports","bench-root","settings-root","io-root","event-ticker","workspace-ticker","workspace-cast"]) $(id)?.replaceChildren();
    state.liveSeen.clear();
    state.liveReady = false;
    selectPanel("now");
  }
  state.authRequired = true;
  invalidateFlow();
  $("loading-shell")?.classList.add("hidden");
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
  if (message) {
    $("login-error").textContent = message;
    $("login-error").classList.remove("hidden");
  }
}

function showApp() {
  state.authRequired = false;
  $("loading-shell")?.classList.add("hidden");
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
}

function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 2800);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
}

function statusBadge(card) {
  const kind = state.disconnected || card.clientUnconfirmed ? "stale" : (card.statusKind || "unknown");
  const label = state.disconnected || card.clientUnconfirmed ? t("ui.lastStatus", { status: statusText(card.statusKind, card.statusLabel) }) : statusText(kind, card.statusLabel);
  return `<span class="badge status-${escapeHtml(kind)}" aria-label="${escapeHtml(label)}">${escapeHtml(label)}</span>`;
}

function harnessBadge(card) {
  if (!card.harness) return "";
  return `<span class="badge harness">${escapeHtml(t("harness"))} · ${escapeHtml(card.harness.title)}</span>`;
}
function grokbotBadge(card) {
  if (!card.grokbot && card.org?.kind !== "grokbot") return "";
  return `<span class="badge grokbot">${escapeHtml(card.grokbotBadge || "Grok Bot")}</span>`;
}

function orgBadge(card) {
  if (!card.org) return "";
  const role = roleText(card.org.role, card.org.roleLabel);
  return `<span class="badge">${escapeHtml(role)} · ${escapeHtml(card.org.title)}</span>`;
}

function avatarHtml(card) {
  const running = card.statusKind === "running";
  const inner = card.avatarUrl
    ? `<img class="avatar" src="${escapeHtml(card.avatarUrl)}" alt="">`
    : `<div class="avatar-fallback" aria-hidden="true">${escapeHtml(card.initial || "?")}</div>`;
  return `<div class="avatar-wrap${running ? " is-running" : ""}" data-avatar-for="${escapeHtml(card.id || "")}">${inner}</div>`;
}

function detailCardHtml(card, { compact } = {}) {
  const disabled = state.disconnected || card.actionsDisabled || card.placeholder;
  const place = card.workspaceName || card.cwd || "";
  const provider = [card.provider, card.model].filter(Boolean).join(" / ");
  const hintText = card.hint || (card.placeholder ? t("placeholderHint") : "");
  return `
    <article class="card${card.placeholder ? " placeholder" : ""}" data-id="${escapeHtml(card.id)}">
      <div class="card-row">
        ${avatarHtml(card)}
        <div class="card-body">
          <div class="card-top">
            <div class="name">${escapeHtml(card.name)}</div>
            <div class="badges">${orgBadge(card)}${grokbotBadge(card)}${harnessBadge(card)}${statusBadge(card)}</div>
          </div>
          ${card.modelLabel ? `<div class="model">(${escapeHtml(card.modelLabel)})</div>` : ""}
          <div class="meta">
            ${escapeHtml(provider || t("providerUnknown"))}
            ${place ? " · " + escapeHtml(place) : ""}
            ${card.updatedRelative ? " · " + escapeHtml(card.updatedRelative) : ""}
            ${card.shortId ? " · " + escapeHtml(card.shortId) : ""}
          </div>
          ${hintText ? `<div class="meta">${escapeHtml(hintText)}</div>` : ""}
        </div>
      </div>
      <div class="actions">
        <button type="button" data-act="detail">${escapeHtml(t("detail"))}</button>
        <button type="button" class="primary" data-act="handoff" ${disabled ? "disabled" : ""}>${escapeHtml(t("handoff"))}</button>
        <button type="button" data-act="send" ${!canSendCard(card) ? "disabled" : ""}>${escapeHtml(t("send"))}</button>
        <button type="button" class="danger" data-act="stop" ${disabled ? "disabled" : ""}>${escapeHtml(t("stop"))}</button>
      </div>
    </article>`;
}

function rosterCards() {
  const r = state.overview?.roster || {}; const map = new Map();
  [...(r.harness || []), ...(r.agents || [])].forEach(c => {if(!c)return;if(!map.has(c.id)){map.set(c.id,c);return;}const merged={...c,...map.get(c.id)};["named","canArchive","parentOrgId","sendBehaviors","delivery","inboxTo","namedSeatCount","seatCount","isCurrent"].forEach(key=>{if(c[key]!==undefined)merged[key]=c[key];});map.set(c.id,merged);});
  if (!flowPeople.size) return [...map.values()];
  const represented = new Set();
  const cards = [...map.values()].map(card => {
    const key = card.orgId || card.org?.id || card.id;
    represented.add(key);
    const person = flowPeople.get(key);
    if (!person) return card;
    return {...card, flowDuty: person.role, flowActivity: person.activity,
      avatarUrl: card.avatarUrl || person.avatarUrl, initial: card.initial || person.initial};
  });
  // A configured person can have no active seat. Show their role, but never manufacture an action target.
  const nodes = new Map((state.overview?.orgChart?.nodes || []).map(person => [person.id, person]));
  for (const [id, person] of flowPeople) {
    if (represented.has(id)) continue;
    const org = nodes.get(id) || {id, title: person.name, kind: "agent"};
    cards.push({id: "org:" + id, orgId: id, org, name: person.name, named: true, placeholder: true,
      actionsDisabled: true, sendBehaviors: [], statusKind: person.status, statusLabel: person.statusLabel,
      avatarUrl: person.avatarUrl, initial: person.initial, flowDuty: person.role, flowActivity: person.activity});
  }
  return cards;
}
function namedCard(c) { if(typeof c.named === "boolean") return c.named; return !!(c.org?.id && ["agent","grokbot","harness"].includes(c.org.kind || "agent")); }
function canArchiveCard(c) { return !!c && !state.disconnected && !namedCard(c) && c.canArchive === true && !c.archiveBlocked && c.statusKind!=="running" && !c.placeholder && !c.actionsDisabled; }
function sendModes(card) {
  const modes = Array.isArray(card?.sendBehaviors) ? card.sendBehaviors : ["steer"];
  return modes.filter(mode => mode === "steer" || (mode === "interrupt" && card?.delivery !== "inbox"));
}
function canSendCard(c){return !!c&&!state.disconnected&&!c.actionsDisabled&&!c.placeholder&&sendModes(c).length>0;}
let favoriteDelivery = null;

function favoriteTargets(model = teamModel()) {
  // Named agents may have multiple seats. Use the same current seat as their card.
  return [...model.named.map(group => group.card), ...model.cards.filter(card => !namedCard(card))].filter(isPinned);
}

function canBroadcastTo(card) {
  return canSendCard(card) && !card.clientUnconfirmed && sendModes(card).includes("steer");
}

function inboxRoute(card) {
  return card.inboxTo && card.inboxTo !== cardTitle(card) ? t("send.inboxTo", {name: card.inboxTo}) : t("send.inbox");
}

function activityText(c) { const a=c.activity; return state.redactPreviews ? t("ui.previewHidden") : (c.flowActivity || (typeof a === "string" ? a : a?.preview || a?.text || a?.summary || a?.lastMessage || "")); }
function idleText(c) { if(c.statusKind !== "resting") return ""; const ms=Date.parse(c.updatedAt || ""); if(!Number.isFinite(ms)) return ""; const minutes=Math.max(0,Math.floor((Date.now()-ms)/60000)); return minutes>=60?t("ui.idleHours",{n:Math.floor(minutes/60)}):t("ui.idleMinutes",{n:minutes}); }
function teamModel() {
  const cards=rosterCards(), groups=new Map(), loose=[];
  cards.forEach(c=>{if(namedCard(c)){const key=c.orgId || c.org?.id || c.personId || c.id;if(!groups.has(key))groups.set(key,{key,seats:[],children:[]});groups.get(key).seats.push(c);}else loose.push(c);});
  const nodes=state.overview?.orgChart?.nodes || [];
  const named=[...groups.values()].map(g=>{g.seats.sort((a,b)=>Number(!!b.isCurrent)-Number(!!a.isCurrent)||Number(b.statusKind==="running")-Number(a.statusKind==="running")||(Date.parse(b.updatedAt)||0)-(Date.parse(a.updatedAt)||0));g.card=g.seats[0];g.count=Number.isInteger(state.overview?.seats?.[g.key]?.count)?state.overview.seats[g.key].count:Math.max(g.seats.filter(c=>!c.placeholder).length,Number(g.card.namedSeatCount||g.card.seatCount||0));return g;});
  const unknown=[];loose.forEach(c=>{const parent=c.parentOrgId || c.org?.parentOrgId;const g=named.find(g=>g.key===parent || g.seats.some(p=>p.id===(c.parentAgentId || c.parentId)));if(g)g.children.push(c);else unknown.push(c);});
  named.sort((a,b)=>(a.card.org?.level ?? nodes.find(n=>n.id===a.key)?.level ?? 99)-(b.card.org?.level ?? nodes.find(n=>n.id===b.key)?.level ?? 99)||((nodes.findIndex(n=>n.id===a.key)+1)||999)-((nodes.findIndex(n=>n.id===b.key)+1)||999)||a.key.localeCompare(b.key));
  const ordered=[],visited=new Set();const visit=g=>{if(visited.has(g.key))return;visited.add(g.key);ordered.push(g);named.filter(child=>child.card.org?.reportsTo===g.key).forEach(visit);};named.filter(g=>!groups.has(g.card.org?.reportsTo)).forEach(visit);named.forEach(visit);
  return {named:ordered,unknown,cards};
}
function parentLabel(card){const parent=(state.overview?.orgChart?.nodes||[]).find(n=>n.id===card.org?.reportsTo);return parent&&parent.level>0?t("ui.reportsTo",{name:parent.title}):roleText(card.org?.role,card.org?.roleLabel);}
function cardHtml(card, {compact=false}={}) {
  if(!compact){let html=detailCardHtml(card);if(canArchiveCard(card))html=html.replace('</article>',`<div class="actions"><button type="button" class="danger" data-act="archive">${escapeHtml(t("ui.archive"))}</button></div></article>`);return html;}
  const disabled=!canSendCard(card);
  const name=card.displayName || card.org?.title || card.name || card.id;
  const preview=activityText(card);const proof=card.presence?.detail || card.presence?.source || "";
  return `<article class="card agent-card ${namedCard(card)?"named-card":"worker-card"} ${card.placeholder?"placeholder":""}" data-status="${escapeHtml(card.statusKind||"unknown")}" data-id="${escapeHtml(card.id)}">
    <div class="agent-line"><button type="button" class="agent-open" data-act="detail" aria-label="${escapeHtml(t("ui.openAgent",{name}))}">${avatarHtml(card)}<span class="agent-copy"><span class="agent-title">${escapeHtml(name)}</span><span class="agent-sub">${escapeHtml([...new Set([card.flowDuty || parentLabel(card),card.modelLabel || card.org?.vessel || card.provider].filter(Boolean))].join(" · "))}${card.updatedRelative?" · "+escapeHtml(card.updatedRelative):""}</span></span>${statusBadge(card)}<span class="chevron" aria-hidden="true">›</span></button>
    <button type="button" class="pin-agent" data-act="pin" aria-pressed="${isPinned(card)}" aria-label="${escapeHtml(t(isPinned(card)?"net.unpin":"net.pin",{name}))}">${isPinned(card)?"★":"☆"}</button>
    ${canArchiveCard(card)?`<label class="worker-select" title="${escapeHtml(t("ui.select"))}"><input type="checkbox" data-select-worker="${escapeHtml(card.id)}" aria-label="${escapeHtml(t("ui.selectAgent",{name}))}" ${state.selectedWorkers.has(card.id)?"checked":""}></label>`:""}
    ${(!namedCard(card)&&canArchiveCard(card))?"":`<button class="quick-send" type="button" data-act="send" aria-label="${escapeHtml(t("ui.sendAgent",{name}))}" ${disabled?"disabled":""}>↗</button>`}</div>
    ${preview&&(state.demo || card.flowActivity || !namedCard(card)||["permission","error"].includes(card.statusKind))?`<p class="activity-preview">${escapeHtml(clipPreview(preview,140))}</p>`:""}
    ${(proof||(!namedCard(card)&&idleText(card)))?`<div class="agent-evidence">${proof?`<span>${escapeHtml(t("ui.proof",{text:proof}))}</span>`:""}${!namedCard(card)&&idleText(card)?`<span>${escapeHtml(idleText(card))}</span>`:""}</div>`:""}
    </article>`;
}
function matchAgent(c) { const query=state.query.toLocaleLowerCase(); const text=[c.name,c.org?.title,c.modelLabel,activityText(c)].join(" ").toLocaleLowerCase(); if(query && !text.includes(query)) return false;if(state.filter==="pinned")return isPinned(c);if(state.filter==="running")return c.statusKind==="running";if(state.filter==="attention")return ["permission","error","missing"].includes(c.statusKind);return true; }
function bindCardActions(root) {
  const cardsById = new Map(rosterCards().map(card => [card.id, card]));
  root.querySelectorAll(".card").forEach((el) => {
    const id = el.getAttribute("data-id");
    const card = cardsById.get(id);
    if (!card) return;
    el.querySelectorAll("button[data-act]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.getAttribute("data-act");
        if (act === "pin") togglePin(card);
        if (act === "detail") openDetail(id);
        if (act === "send") confirmSend(card);
        if (act === "stop") confirmStop(card);
        if (act === "handoff") openHandoff(card);
        if (act === "archive") confirmArchive([card]);
      });
    });
  });
  root.querySelectorAll("[data-select-worker]").forEach(box=>box.addEventListener("change",()=>{const id=box.dataset.selectWorker;if(box.checked)state.selectedWorkers.add(id);else state.selectedWorkers.delete(id);renderBulkBar();}));
}

function findCard(id) { return rosterCards().find(c=>c.id===id || c.shortId===id); }



function actionTitle(item) {
  const kind = item.kind || "";
  const name = item.name || item.title || item.id || "";
  if (kind === "decision") return t("action_decision", { id: item.id, title: name });
  if (kind === "permission") return t("action_permission", { name });
  if (kind === "error") return t("action_error", { name });
  if (kind === "running") return t("action_running", { name });
  if (kind === "missing") return t("action_missing", { name });
  if (kind === "inbox") return t("action_inbox", { id: item.id });
  if (kind === "stale-queue") return t("queue.alert", {name:item.name || item.title, n:item.count});
  return item.title || name;
}
function actionDetail(item) {
  if (item.kind === "stale-queue") return t("queue.oldest", {time:reportTime(item.oldestAt)});
  if (item.kind === "missing") return t("action_missingDetail");
  return item.detail || "";
}

function reportAuthor(report) {
  return report.author?.name || report.author?.title || report.name || t("rep.unknown");
}

function reportOwner(report) {
  return report.owner?.title || reportAuthor(report);
}

function reportTime(value) {
  const date = new Date(value);
  return value && Number.isFinite(date.getTime()) ? date.toLocaleString(currentLang()) : t("rep.unknown");
}

function reportOutcome(report) {
  const outcome = ["done", "error", "closed"].includes(report.outcome) ? report.outcome : "unknown";
  return escapeHtml(t("rep." + outcome));
}

function reportLead(report) {
  const task = state.redactPreviews ? t("ui.previewHidden") : report.task || t("rep.unknown");
  return `<b>${escapeHtml(reportOwner(report))}</b><span class="report-task">${escapeHtml(task)}</span>
    <small>${escapeHtml(t("rep.by"))} ${escapeHtml(reportAuthor(report))} · ${escapeHtml(reportTime(report.finishedAt))}</small>`;
}

function reportsEntry(summary) {
  if (!summary || state.demo) return "";
  const latest = Array.isArray(summary.latest) ? summary.latest : [];
  return `<section class="report-entry"><button type="button" data-report-open>
    <strong>${t("rep.title")}</strong><span>${t("rep.unread", {n: summary.unread})} ›</span></button>
    ${latest.map(r => `<button type="button" data-report-open="${escapeHtml(r.id)}" class="report-peek">${reportLead(r)}</button>`).join("")}</section>`;
}

// The menu and the inbox share report IDs and server-confirmed read state.
let headerReports = null;
let headerReportsError = false;
let headerReportsRequest = false;
function renderHeaderReports() {
  const host = $("header-reports"), badge = $("header-unread");
  if (!host || !badge) return;
  const unread = Math.max(0, Number(state.overview?.reports?.unread) || 0);
  badge.textContent = unread > 99 ? "99+" : String(unread);
  badge.classList.toggle("hidden", !unread);
  document.querySelector(".header-menu>summary")?.setAttribute("aria-label", unread ? `${t("ui.menu")} · ${t("rep.unread", {n:unread})}` : t("ui.menu"));
  if (state.demo) { host.replaceChildren(); return; }
  const rows = headerReports || state.overview?.reports?.latest || [];
  host.innerHTML = `<div class="header-reports-title"><strong>${t("rep.title")}</strong><span>${t("rep.unread",{n:unread})}</span></div>
    ${headerReportsError ? `<p role="alert">${t("rep.loadFail")}</p>` : ""}
    <div class="header-report-rows">${rows.slice(0,5).map(r => `<button type="button" class="header-report-row" data-menu-report="${escapeHtml(r.id)}">${reportLead(r)}<span class="report-read-state ${r.read ? "" : "is-unread"}">${reportOutcome(r)} · ${t(r.read ? "rep.read" : "rep.new")}</span></button>`).join("") || `<p class="meta">${t(headerReports === null ? "loading" : "rep.empty")}</p>`}</div>
    <button type="button" class="btn" data-menu-all>${t("rep.viewAll")}</button>`;
  host.querySelectorAll("[data-menu-report],[data-menu-all]").forEach(button => button.onclick = () => {
    document.querySelector(".header-menu").open = false;
    void openReports(button.dataset.menuReport || "");
  });
}
async function loadHeaderReports() {
  if (state.demo || headerReportsRequest) return;
  const generation = boardGeneration;
  headerReportsRequest = true;
  try {
    const data = await api("/api/reports?limit=300");
    headerReports = data.items;
    headerReportsError = false;
    if (state.overview?.reports) state.overview.reports.unread = data.unread;
  } catch (err) {
    if (!err.unauthorized && generation === boardGeneration) headerReportsError = true;
  } finally {
    if (generation === boardGeneration) {
      headerReportsRequest = false;
      renderHeaderReports();
    }
  }
}

async function openReports(targetId = "") {
  if (state.demo) return;
  openModal(`<h3>${t("rep.title")}</h3><div id="reports-list" aria-live="polite">${t("loading")}</div>
    <button type="button" class="btn" data-cancel>${t("back")}</button>`);
  const list = $("reports-list");
  function errorLine(message) {
    const feedback = list.querySelector("[role=alert]");
    if (feedback) feedback.textContent = message;
  }
  async function markRead(button) {
    const all = button.hasAttribute("data-read-all");
    const id = button.dataset.readReport;
    button.disabled = true;
    try {
      const path = all ? "/api/reports/read-all" : `/api/reports/${encodeURIComponent(id)}/read`;
      const reply = await api(path, { method: "POST", body: "{}" });
      if (headerReports) headerReports.forEach(row => { if (all || row.id === id) row.read = true; });
      const summary = state.overview?.reports;
      if (summary) {
        summary.unread = reply.unread;
        summary.latest = all ? [] : summary.latest.filter(row => row.id !== id);
        if (!state.detail) renderNow();
        renderCounts();
      }
      if (list.isConnected) await load();
    } catch (err) {
      if (err.unauthorized) { closeModal(); return; }
      errorLine(t("rep.readFail"));
      button.disabled = false;
    }
  }
  async function load() {
    try {
      const data = await api("/api/reports?limit=300");
      if (!list.isConnected) return;
      headerReports = data.items;
      headerReportsError = false;
      if (state.overview?.reports) state.overview.reports.unread = data.unread;
      renderHeaderReports();
      const rows = data.items.map(report => {
        const text = state.redactPreviews ? t("ui.previewHidden") : report.text || report.preview || t("rep.unknown");
        return `<details data-report-id="${escapeHtml(report.id)}" ${targetId === report.id ? "open" : ""}>
          <summary>${reportLead(report)}<span>${reportOutcome(report)} · ${t(report.read ? "rep.read" : "rep.new")}</span></summary>
          <p class="report-body">${escapeHtml(text)}</p>
          ${report.read ? "" : `<button class="btn" type="button" data-read-report="${escapeHtml(report.id)}">${t("rep.mark")}</button>`}</details>`;
      });
      list.innerHTML = `<p role="alert"></p><div class="report-toolbar"><strong>${t("rep.unread", {n:data.unread})}</strong>
        <button type="button" class="btn" data-read-all ${data.unread ? "" : "disabled"}>${t("rep.markAll")}</button></div>
        ${rows.join("") || `<p>${t("rep.empty")}</p>`}`;
      list.querySelectorAll("[data-read-all],[data-read-report]").forEach(b => b.onclick = () => markRead(b));
    } catch (err) {
      if (err.unauthorized) { closeModal(); return; }
      if (!list.isConnected) return;
      list.innerHTML = `<p role="alert">${t("rep.loadFail")}</p><button type="button" class="btn">${t("refresh")}</button>`;
      list.querySelector("button").onclick = load;
    }
  }
  await load();
}

function terminalHtml(log) {
  if (!log || !Array.isArray(log.lines)) return "";
  const body = state.redactPreviews ? t("ui.previewHidden") : log.lines.join("\n");
  const heading = log.source === "inbox" ? "send.inboxTitle" : log.source === "files" ? "rep.workbenchFiles" : "rep.terminal";
  return `<section class="card terminal-card"><h2>${t(heading)}</h2><p class="meta">${escapeHtml(log.name || "")}
    · ${escapeHtml(reportTime(log.changedAt))}</p><pre class="terminal-log">${escapeHtml(body || t("noLogs"))}</pre></section>`;
}

function queueStats(q) {
  if (q.reachable !== true || state.disconnected) return `<p class="queue-unavailable">${t("queue.unavailable")}</p>`;
  return `<p>${t("queue.waiting",{n:q.waiting})} · ${t("queue.stale",{n:q.stale})}</p><small>${escapeHtml(t("queue.oldest",{time:q.oldestAt ? reportTime(q.oldestAt) : t("dash")}))}</small>`;
}
function queuesHtml(queues) {
  if (!Array.isArray(queues) || !queues.length) return "";
  const waiting = queues.filter(q=>q.reachable === true).reduce((n,q)=>n+(Number(q.waiting)||0),0);
  const unknown = state.disconnected || queues.some(q=>q.reachable !== true);
  return `<details class="queue-panel"><summary><strong>${t("queue.title")}</strong><span>${unknown ? t("queue.partial") : t("queue.waiting",{n:waiting})}</span></summary>
    ${queues.map(q=>`<button type="button" class="queue-row" data-queue-open="${escapeHtml(q.name)}"><strong>${escapeHtml(q.title || q.name)}</strong>${queueStats(q)}</button>`).join("")}</details>`;
}
function openQueue(name) {
  const q = (state.overview?.queues || []).find(q=>q.name === name);
  if (!q) { toast(t("queue.unavailable")); return; }
  openModal(`<h3>${escapeHtml(q.title || q.name)}</h3><div class="queue-details">${queueStats(q)}</div><p class="meta">${t("queue.readOnly")}</p><button type="button" class="btn" data-cancel>${t("back")}</button>`);
}

function renderNow() {
  const wasHidden = $("flow-root")?.hidden;
  syncFlowVisibility();
  if (wasHidden && !state.detail) void refreshFlow();
  const root=$("now-root"), data=state.overview; if(state.detail)return;if(!data){root.innerHTML=`<p class="section">${t(state.disconnected ? "net.empty" : "loading")}</p>`;return;}
  const focus=document.activeElement?.id==="agent-search", caret=focus?document.activeElement.selectionStart:0;
  const queueOpen=state.attentionOpen ?? window.matchMedia("(min-width:760px)").matches;
  const model=teamModel();const actions=(data.actionNeeded || []).filter(a=>a.kind!=="running").slice();
  model.named.filter(g=>g.count>1).forEach(g=>{if(!actions.some(a=>(a.id===g.card.id||a.id===g.key||a.orgId===g.key)&&String(a.kind).includes("seat")))actions.push({kind:"seat-overlap",id:g.card.id,title:t("ui.overlap",{name:g.card.org?.title || g.card.name,n:g.count}),severity:"warning"});});
  const unread = data.reports?.unread || 0;
  const row=a=>`<div class="action-item severity-${escapeHtml(a.severity||"info")}" data-action-kind="${escapeHtml(a.kind||"")}" data-action-id="${escapeHtml(a.id||"")}"><div><strong>${escapeHtml(actionTitle(a))}</strong>${actionDetail(a)?`<p>${escapeHtml(actionDetail(a))}</p>`:""}</div><button type="button" data-action-open>${escapeHtml(t("open"))}<span aria-hidden="true"> ↗</span></button></div>`;
  const families=model.named.map(g=>{const children=g.children.filter(matchAgent);if(!matchAgent(g.card)&&!children.length)return "";const title=g.card.org?.title||g.card.name;return `<section class="person-family">${cardHtml({...g.card,displayName:title},{compact:true})}${g.count>1?`<div class="seat-notice">${escapeHtml(t("ui.seatCount",{n:g.count}))}</div>`:""}${g.children.length?`<details class="children" data-family="${escapeHtml(g.key)}" ${state.familyOpen.has(g.key)||state.query?"open":""}><summary>${escapeHtml(t("ui.children",{n:g.children.length}))}<span>⌄</span></summary><div class="children-list">${children.map(c=>cardHtml(c,{compact:true})).join("")}</div></details>`:""}</section>`;}).join("");
  const unknown=model.unknown.filter(matchAgent);
  const favorites = state.filter === "pinned" ? favoriteTargets(model) : [];
  const favoritesButton = state.filter === "pinned" ? `<button id="send-favorites" class="btn pinned-send" type="button" ${!favoriteDelivery && !favorites.some(canBroadcastTo) ? "disabled" : ""}><span aria-hidden="true">★</span> ${escapeHtml(t(favoriteDelivery ? "send.viewResults" : "send.favorites", {n: favorites.length}))}</button>` : "";
  const owner=(data.orgChart?.nodes||[]).find(n=>n.level===0);
  root.innerHTML=`<div class="command-surface">${owner?`<div class="owner-line"><span>${escapeHtml(roleText(owner.role,owner.roleLabel))}</span><strong>${escapeHtml(owner.title)}</strong><small>${escapeHtml(t("ui.ownerView"))}</small></div>`:""}<details class="attention-panel ${actions.length?"has-attention":""}" id="attention-panel" ${queueOpen?"open":""}><summary><div class="section-heading"><h2>${escapeHtml(t("flow.review"))}</h2><span class="attention-count">${actions.length + unread}</span></div><p class="attention-preview">${escapeHtml(unread ? t("rep.latest", {name: reportOwner(data.reports.latest?.[0] || {}), n:unread}) : actions.length?actionTitle(actions[0]):t("noAction"))}</p></summary><div class="attention-content">${reportsEntry(data.reports)}${actions.length?actions.map(row).join(""):unread ? "" : `<p class="quiet-state">✓ ${escapeHtml(t("noAction"))}</p>`}</div></details>
  ${queuesHtml(data.queues)}
  <div class="team-heading" id="team-heading"><div><h2>${escapeHtml(t("ui.teamTitle"))}</h2></div><span class="team-total">${escapeHtml(t("ui.people",{n:model.named.length}))}</span></div>
  <div class="team-tools ${state.searchOpen||state.query?"search-open":""}"><label class="agent-search"><span aria-hidden="true">⌕</span><input type="search" id="agent-search" value="${escapeHtml(state.query)}" placeholder="${escapeHtml(t("ui.search"))}" aria-label="${escapeHtml(t("ui.search"))}"></label><div class="filter-tabs">${["all","running","attention","pinned"].map(f=>`<button type="button" data-agent-filter="${f}" aria-pressed="${state.filter===f}">${escapeHtml(t("ui.filter_"+f))}</button>`).join("")}</div><button type="button" id="toggle-search" class="search-toggle" aria-expanded="${!!(state.searchOpen||state.query)}" aria-label="${escapeHtml(t("ui.search"))}"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg></button>${favoritesButton}</div>
  <div class="people-grid">${families || `<p class="empty-state">${escapeHtml(t("ui.noMatch"))}</p>`}</div>
  ${unknown.length?`<section class="unassigned"><div class="section-heading"><h2>${escapeHtml(t("ui.unassigned"))}</h2><span>${unknown.length}</span></div>${unknown.map(c=>cardHtml(c,{compact:true})).join("")}</section>`:""}<div id="bulk-root"></div>
  <details class="organization-fold"><summary>${escapeHtml(t("orgChart"))}</summary><div class="org-strip">${(data.orgChart?.nodes||[]).slice().sort((a,b)=>(a.level||0)-(b.level||0)).map(n=>`<div class="org-node"><span class="role">${escapeHtml(roleText(n.role,n.roleLabel))}</span><strong>${escapeHtml(n.title)}</strong></div>`).join("")}</div><p class="meta">${escapeHtml(t("orgPolicy"))}</p></details></div>`;
  root.querySelectorAll("[data-report-open]").forEach(b => b.onclick = () => openReports(b.dataset.reportOpen));
  root.querySelectorAll("[data-queue-open]").forEach(b => b.onclick = () => openQueue(b.dataset.queueOpen));
  $("send-favorites")?.addEventListener("click", openFavoriteSend);
  $("attention-panel")?.addEventListener("toggle",event=>{state.attentionOpen=event.target.open;});
  $("toggle-search").addEventListener("click",()=>{state.searchOpen=!(state.searchOpen||state.query);if(!state.searchOpen)state.query="";renderNow();if(state.searchOpen)$("agent-search").focus();});
  bindCardActions(root);renderBulkBar();root.querySelectorAll("[data-action-open]").forEach(btn=>btn.addEventListener("click",()=>{const row=btn.closest("[data-action-kind]");if(row.dataset.actionKind==="stale-queue")openQueue(row.dataset.actionId);else if(row.dataset.actionKind==="decision")openDecision(row.dataset.actionId);else if(row.dataset.actionKind==="inbox")document.querySelector('.nav [data-panel="bench"]')?.click();else {const group=teamModel().named.find(g=>g.key===row.dataset.actionId);openDetail(group?group.card.id:row.dataset.actionId);}}));
  root.querySelectorAll("[data-family]").forEach(el=>el.addEventListener("toggle",()=>{if(el.open)state.familyOpen.add(el.dataset.family);else state.familyOpen.delete(el.dataset.family);}));
  $("agent-search").addEventListener("input",ev=>{state.query=ev.target.value;renderNow();});root.querySelectorAll("[data-agent-filter]").forEach(btn=>btn.addEventListener("click",()=>{state.filter=btn.dataset.agentFilter;renderNow();}));if(focus){$("agent-search").focus({preventScroll:true});try { $("agent-search").setSelectionRange(caret,caret); } catch {}}
}
function renderBulkBar(){const root=$("bulk-root");if(!root)return;const selected=rosterCards().filter(c=>state.selectedWorkers.has(c.id)&&canArchiveCard(c));root.innerHTML=selected.length?`<div class="bulk-bar"><strong>${escapeHtml(t("ui.selected",{n:selected.length}))}</strong><button type="button" id="bulk-archive" class="danger">${escapeHtml(t("ui.archiveSelected"))}</button></div>`:"";$("bulk-archive")?.addEventListener("click",()=>confirmArchive(selected));}
function confirmArchive(cards){cards=cards.filter(canArchiveCard);if(!cards.length)return;openModal(`<h3>${escapeHtml(t("ui.archiveConfirm"))}</h3><p class="meta">${escapeHtml(t("ui.archiveHint"))}</p><ul class="confirm-names">${cards.map(c=>`<li>${escapeHtml(c.name)}</li>`).join("")}</ul><div class="row"><button type="button" data-cancel>${t("cancel")}</button><button type="button" id="do-archive" class="btn danger">${escapeHtml(t("ui.archiveCount",{n:cards.length}))}</button></div>`);$("do-archive").addEventListener("click",async()=>{$("do-archive").disabled=true;let ok=0,failed=0,dry=0;for(const c of cards){try{const result=await api(`/api/agents/${encodeURIComponent(c.id)}/archive`,{method:"POST",body:JSON.stringify({confirm:true})});if(result.dryRun)dry++;else {ok++;state.selectedWorkers.delete(c.id);}}catch(err){failed++;}}closeModal();toast(t(dry?"ui.archiveDryResult":"ui.archiveResult",{ok,failed,dry}));await refresh();});}

function openDecision(id) {
  const item = ((state.overview.decisions || {}).open || []).find((d) => d.id === id)
    || ((state.overview.decisions || {}).resolved || []).find((d) => d.id === id);
  if (!item) return;
  const canAct = item.status === "open";
  openModal(`
    <h3>${escapeHtml(item.id)} · ${escapeHtml(item.title)}</h3>
    <p class="meta">${escapeHtml(item.product || "")} ${item.asked_at_local ? "· " + escapeHtml(item.asked_at_local) : ""}</p>
    ${item.body ? `<div class="progress">${escapeHtml(item.body)}</div>` : ""}
    ${canAct ? `<div class="row" style="margin-top:12px">
      <button type="button" class="btn primary" id="m-approve">${t("approve")}</button>
      <button type="button" class="btn danger" id="m-reject">${t("reject")}</button>
    </div>` : ""}
    <div class="row" style="margin-top:8px"><button type="button" data-cancel>${t("close")}</button></div>
  `);
  $("modal-back").querySelector("#m-approve")?.addEventListener("click", () => { closeModal(); confirmDecision(id, "approve"); });
  $("modal-back").querySelector("#m-reject")?.addEventListener("click", () => { closeModal(); confirmDecision(id, "reject"); });
}

function renderCounts() {
  renderHeaderReports();
  const box=$("counts");if(!state.overview){box.innerHTML="";return;}const model=teamModel();const active=model.named.filter(g=>g.card.statusKind==="running").length;const needed=(state.overview.actionNeeded||[]).filter(a=>a.kind!=="running").length+model.named.filter(g=>g.count>1 && !(state.overview.actionNeeded || []).some(a=>a.kind==="duplicate-seat" && a.id===g.key)).length+(state.overview.reports?.unread||0);const items=[[t("ui.members"),model.named.length],[t("status_running"),active],[t("flow.review"),needed]];box.innerHTML=items.map(([label,value],i)=>`<div class="metric-chip metric-${i}"><span>${escapeHtml(label)}</span><strong>${state.disconnected?"—":value}</strong></div>`).join("");
}

function renderConnection() {
  renderConnectionTools();
  const data = state.overview;
  const dot = $("conn-dot");
  const label = $("conn-label");
  if (state.demo) { dot.className="dot"; label.textContent=t("flow.sample"); return; }
  if (!data && !state.disconnected) return;
  if(state.disconnected){dot.className="dot warn";label.textContent=t(navigator.onLine === false ? "net.offline" : "net.retrying");return;}
  if (data.ok) {
    dot.className = "dot ok";
    const mode = data.connection?.mode === "relay" ? t("connectedRelay") : t("connectedLocal");
    const time=state.receivedAt?new Intl.DateTimeFormat(currentLang()==="en"?"en-GB":"ja-JP",{hour:"2-digit",minute:"2-digit",hour12:false}).format(state.receivedAt):"";label.textContent=t("ui.connected")+(time?" · "+t("ui.receivedAt",{time}):"");
  } else {
    dot.className = "dot warn";
    label.textContent = data.error?.message || t("unreachable");
  }
}

function renderBench() {
  const data = state.overview;
  const root = $("bench-root");
  if (!data) return;
  const st = data.workbench?.status || {};
  const counts = st.counts || {};
  const jobs = data.workbench?.jobs || [];
  const inbox = st.fio_inbox || [];
  const progress = data.workbench?.progress || [];
  root.innerHTML = `
    <div class="section">
      <h2>${t("benchStatus")}</h2>
      <div class="card">
        <div class="kv">
          <dt>${t("lastHeartbeat")}</dt><dd>${escapeHtml(st.last_heartbeat_local || t("noneYet"))}</dd>
          <dt>${t("counts")}</dt><dd>${escapeHtml(Object.entries(counts).map(([k,v]) => `${k}: ${v}`).join(" / ") || t("dash"))}</dd>
        </div>
        ${data.workbench?.heartbeat_lock ? `<div class="progress">${escapeHtml(data.workbench.heartbeat_lock)}</div>` : ""}
      </div>
    </div>
    <div class="section">
      <h2>${t("fioInbox")}</h2>
      <div class="card">
        ${inbox.length ? inbox.map((item) => `<div class="job-row"><span>${escapeHtml(item.id)}</span><span class="meta">${escapeHtml(item.result_path || "")}</span></div>`).join("") : `<div class='meta'>${t("noInbox")}</div>`}
      </div>
    </div>
    <div class="section">
      <h2>${t("progress")}</h2>
      ${progress.filter((p) => (p.path || "").endsWith("PROGRESS.md") || p.name === "PROGRESS.md").map((p) => `
        <div class="card">
          <div class="name">${escapeHtml(p.path || p.name)}</div>
          <div class="progress">${escapeHtml(p.excerpt || t("empty"))}</div>
        </div>`).join("") || `<div class='section'><p class='meta'>${t("noProgress")}</p></div>`}
    </div>
    <div class="section">
      <h2>${t("jobQueue")}</h2>
      <div class="card">
        ${jobs.length ? jobs.map((j) => `<div class="job-row"><span>${escapeHtml(j.id)}</span><span class="badge">${escapeHtml(j.state)}</span></div>`).join("") : `<div class='meta'>${t("noJobs")}</div>`}
      </div>
    </div>
  `;
}

function ioWhen(sec) {
  if (!sec) return t("noneYet");
  try { return new Date(sec * 1000).toLocaleString(); } catch (e) { return String(sec); }
}

function renderIo() {
  const root = $("io-root");
  if (!root) return;
  const data = state.io;
  if (!data || !data.configured) { root.innerHTML = ""; return; }
  root.innerHTML = `
    <div class="section">
      <h2>${t("ioTitle")}</h2>
      ${(data.instances || []).map((c) => {
        const counts = c.counts || {};
        const hb = c.heartbeat || {};
        const health = ["ok", "attention", "stale", "not_found"].includes(c.health) ? c.health : "not_found";
        return `
        <div class="card io-card io-${health}">
          <div class="name">${escapeHtml(c.label || "Io")} <span class="badge">${escapeHtml(t("ioHealth_" + health))}</span></div>
          <div class="kv">
            <dt>${t("ioAttention")}</dt><dd>${escapeHtml(String(c.attention || 0))}</dd>
            <dt>${t("counts")}</dt><dd>${escapeHtml(Object.entries(counts).filter(([, v]) => v).map(([k, v]) => k + ": " + v).join(" / ") || t("dash"))}</dd>
            <dt>${t("lastHeartbeat")}</dt><dd>${escapeHtml(ioWhen(hb.last_at))}</dd>
            ${(hb.failing || []).length ? `<dt>${t("ioFailing")}</dt><dd>${escapeHtml(hb.failing.join(", "))}</dd>` : ""}
          </div>
          ${(c.recent_jobs || []).map((j) => `<div class="job-row"><span>${escapeHtml(j.id)} ${escapeHtml(j.kind)}</span><span class="badge">${escapeHtml(j.status)}</span></div>`).join("")}
        </div>`;
      }).join("")}
    </div>`;
}

function renderDecisions() {
  const data = state.overview;
  const root = $("decisions-root");
  if (!data) return;
  const open = data.decisions?.open || [];
  const done = data.decisions?.resolved || [];
  const itemHtml = (item, canAct) => `
    <div class="card" data-decision="${escapeHtml(item.id)}">
      <div class="card-top">
        <div class="name">${escapeHtml(item.id)} · ${escapeHtml(item.title)}</div>
        <span class="badge">${escapeHtml(item.status)}</span>
      </div>
      <div class="meta">${escapeHtml(item.product || "")} ${item.asked_by ? "· " + escapeHtml(item.asked_by) : ""} ${item.asked_at_local ? "· " + escapeHtml(item.asked_at_local) : ""}</div>
      ${item.section ? `<div class="meta">${t("decisionSection", { section: item.section })}</div>` : ""}
      ${item.options ? `<div class="meta">${t("options", { options: item.options })}</div>` : ""}
      ${item.body ? `<div class="progress">${escapeHtml(item.body)}</div>` : ""}
      ${item.note ? `<div class="meta">${t("note", { note: item.note })}</div>` : ""}
      ${canAct ? `<div class="actions">
        <button type="button" class="primary" data-act="approve">${t("approve")}</button>
        <button type="button" class="danger" data-act="reject">${t("reject")}</button>
      </div>` : (item.decided_by ? `<div class="meta">${escapeHtml(item.decided_by)} · ${escapeHtml(item.decided_at_local || item.decided_at || "")}</div>` : "")}
    </div>`;
  root.innerHTML = `
    <div class="section">
      <h2>${t("openDecisions")}（${open.length}）</h2>
      ${open.map((i) => itemHtml(i, true)).join("") || `<p class='meta'>${t("noAction")}</p>`}
    </div>
    <div class="section">
      <h2>${t("resolvedDecisions")}（${done.length}）</h2>
      ${done.map((i) => itemHtml(i, false)).join("") || `<p class='meta'>${t("noResolved")}</p>`}
    </div>
    ${(data.decisions?.sections || []).length ? `<div class="section">
      <h2>${t("decisionSections")}</h2>
      <p class="meta">${t("decisionSectionsHint")}</p>
      ${(data.decisions.sections).map((name) => `<div class="meta">· ${escapeHtml(name)}</div>`).join("")}
    </div>` : ""}
  `;
  root.querySelectorAll("[data-decision]").forEach((el) => {
    const id = el.getAttribute("data-decision");
    el.querySelectorAll("button[data-act]").forEach((btn) => {
      btn.addEventListener("click", () => confirmDecision(id, btn.getAttribute("data-act")));
    });
  });
}

function renderSettings() {
  const data = state.overview;
  const root = $("settings-root");
  if (!data) return;
  const agents = data.harnessConfig?.agents || [];
  root.innerHTML = `
    <div class="section">
      <h2>${t("about")}</h2>
      <div class="card">
        <p>${t("aboutBody")}</p>
        <p class="meta">${escapeHtml(t("companyLine", { brand: (state.brand && (state.brand.brand || state.brand.brandName)) || (state.overview && state.overview.brand && state.overview.brand.brand) || "SnowRabbit Works", author: (state.brand && (state.brand.author || state.brand.seller)) || (state.overview && state.overview.brand && (state.overview.brand.author || state.overview.brand.seller)) || "SnowRabbit" }))}</p>
        <p class="meta">${t("avatarsHelp")}</p>
      </div>
    </div>
    <div class="section">
      <h2>${t("orgChartFile")}</h2>
      <div class="card">
        <div class="meta">${t("orgChartPath")}</div>
        ${((data.orgChart && data.orgChart.nodes) || []).map((n) => `<div class="job-row"><span>${escapeHtml(n.title)} <span class="meta">${escapeHtml(roleText(n.role, n.roleLabel))} · ${t("level")} ${escapeHtml(n.level)}</span></span></div>`).join("")}
        <p class="meta">${t("orgChartHelp")}</p>
      </div>
    </div>
    <div class="section">
      <h2>${t("harnessFile")}</h2>
      <div class="card">
        <div class="meta">${t("harnessPath", { path: data.harnessConfig?.path || "" })}</div>
        ${agents.map((a) => `<div class="job-row"><span>${escapeHtml(a.title)} <span class="meta">(${escapeHtml(a.id)})</span></span><span class="badge harness">${t("harness")}</span></div>`).join("")}
        <p class="meta">${t("harnessHelp")}</p>
      </div>
    </div>
    <div class="section">
      <h2>${t("connection")}</h2>
      <div class="card">
        <div class="kv">
          <dt>${t("route")}</dt><dd>${escapeHtml(data.connection?.mode || "")}</dd>
          <dt>${t("workbench")}</dt><dd>${escapeHtml(data.connection?.workbench || "")}</dd>
        </div>
        ${state.demo ? "" : `<div class="actions"><button type="button" id="logout">${t("logout")}</button></div>`}
      </div>
    </div>
  `;
  $("logout")?.addEventListener("click", async () => {
    await api("/api/logout", { method: "POST", body: "{}" });
    showLogin();
  });
}

function modelSettingsHtml(card) {
  const cfg = card.modelSwitch;
  if (!cfg) return "";
  return `<section class="card engine-card"><h2>${t("engine.title")}</h2><p>${escapeHtml(cfg.model || card.model || t("dash"))} · ${escapeHtml(cfg.thinking || t("dash"))}</p>
    <button type="button" class="btn" id="engine-open" ${cfg.canChange && !state.disconnected ? "" : "disabled"}>${t("engine.change")}</button>
    ${cfg.canChange ? "" : `<p class="meta">${t("engine.unavailable")}</p>`}</section>`;
}
async function openEngineSettings(card) {
  const cfg = card.modelSwitch;
  if (!cfg?.canChange || state.disconnected) return;
  openModal(`<h3>${t("engine.title")}</h3><div id="engine-form">${t("loading")}</div><button type="button" class="btn" data-cancel>${t("cancel")}</button>`);
  const host = $("engine-form");
  async function load() {
    host.textContent = t("loading");
    try {
      const provider = String(cfg.provider || card.provider || "").split("/")[0];
      const data = await api(`/api/providers/${encodeURIComponent(provider)}/models`);
      if (!host.isConnected) return;
      const models = Array.isArray(data.models) ? data.models : [];
      if (!models.length) throw new Error("no models");
      host.innerHTML = `<p class="meta">${escapeHtml(card.name || "")} · ${escapeHtml(provider)}</p><label class="field-label" for="engine-model">${t("engine.model")}</label><select id="engine-model">${models.map(m=>`<option value="${escapeHtml(m.id)}">${escapeHtml(m.label || m.id)}</option>`).join("")}</select>
        <label class="field-label" for="engine-thinking">${t("engine.effort")}</label><select id="engine-thinking"></select><p id="engine-description" class="meta"></p><p role="alert" id="engine-error"></p><div id="engine-confirm"></div><button type="button" class="btn primary" id="engine-review">${t("engine.review")}</button>`;
      const model = $("engine-model"), thinking = $("engine-thinking");
      if (models.some(m=>m.id===cfg.model)) model.value = cfg.model;
      function update() {
        const chosen = models.find(m=>m.id===model.value);
        const ids = Array.isArray(chosen?.thinkingOptionIds) ? chosen.thinkingOptionIds : [];
        thinking.innerHTML = ids.length ? ids.map(id=>`<option value="${escapeHtml(id)}">${escapeHtml(id)}</option>`).join("") : `<option value="">${t("engine.noEffort")}</option>`;
        thinking.disabled = !ids.length;
        thinking.value = ids.includes(cfg.thinking) ? cfg.thinking : ids.includes(chosen?.defaultThinkingOptionId) ? chosen.defaultThinkingOptionId : ids[0] || "";
        $("engine-description").textContent = chosen?.description || "";
        resetConfirm();
      }
      function resetConfirm() {
        $("engine-confirm").innerHTML = "";
        $("engine-review").hidden = false;
        $("engine-error").textContent = "";
      }
      model.onchange = update; thinking.onchange = resetConfirm; update();
      $("engine-review").onclick = () => {
        const selected = models.find(m=>m.id===model.value);
        if (!selected || (!thinking.disabled && !selected.thinkingOptionIds.includes(thinking.value))) return;
        const payload = {confirm:true, model:model.value};
        if (!thinking.disabled) payload.thinking = thinking.value;
        $("engine-confirm").innerHTML = `<p class="engine-change">${escapeHtml(cfg.model || t("dash"))} → <strong>${escapeHtml(payload.model)}</strong><br>${escapeHtml(cfg.thinking || t("dash"))} → <strong>${escapeHtml(payload.thinking || t("engine.noEffort"))}</strong></p><button type="button" class="btn primary" id="engine-apply">${t("engine.apply")}</button>`;
        $("engine-review").hidden = true;
        $("engine-apply").onclick = async () => {
          const apply = $("engine-apply"); apply.disabled = true; model.disabled = true; thinking.disabled = true;
          try {
            const reply = await api(`/api/agents/${encodeURIComponent(card.id)}/settings`, {method:"POST",body:JSON.stringify(payload)});
            if (reply.ok === false) throw new Error(reply.error || "failed");
            if (!host.isConnected) return;
            host.innerHTML = `<p role="status">${t(reply.dryRun ? "engine.dry" : reply.persisted ? "engine.saved" : "engine.applied")}</p>`;
            if (!reply.dryRun) {
              cfg.model = reply.model || payload.model; cfg.thinking = reply.thinking ?? payload.thinking ?? "";
              if (state.detail?.id === card.id) void openDetail(card.id);
            }
          } catch (err) {
            if (!host.isConnected) return;
            $("engine-error").textContent = t("engine.failed");
            apply.disabled = false; model.disabled = false;
            thinking.disabled = !(models.find(m=>m.id===model.value)?.thinkingOptionIds || []).length;
          }
        };
      };
    } catch (err) {
      if (!host.isConnected) return;
      host.innerHTML = `<p role="alert">${t("engine.loadFailed")}</p><button type="button" class="btn" id="engine-retry">${t("refresh")}</button>`;
      $("engine-retry").onclick = load;
    }
  }
  await load();
}

function detailTeamHtml(card, detail) {
  const model = teamModel();
  const family = model.named.find(group => group.seats.some(seat => seat.id === card.id));
  const children = family ? family.children : model.cards.filter(child => child.parentAgentId === card.id);
  const task = detail.currentTask || detail.task;
  const lastRequest = Array.isArray(detail.logs) ? [...detail.logs].reverse().find(entry => entry.type === "user_message") : null;
  const taskText = typeof task === "string" ? task : task?.title || lastRequest?.text;
  const subject = taskText ? stripEnvelopeClient(taskText) : "";
  const job = subject ? `<div class="card"><h2>${t("rep.request")}</h2><p class="report-body">${escapeHtml(state.redactPreviews ? t("ui.previewHidden") : subject)}</p></div>` : "";
  const rows = children.map(child => cardHtml(child, {compact:true})).join("");
  const childList = rows ? `<section><h2>${t("ui.children",{n:children.length})}</h2>${rows}</section>` : "";
  const seats = family?.seats.filter(seat => !seat.placeholder) || [];
  const seatData = detail.seatHistory || state.overview?.seats?.[card.orgId || family?.key];
  const hasHistory = Number.isInteger(seatData?.total) && Number.isInteger(seatData?.rotations);
  const history = family || seatData ? `<details class="card current-seats"><summary>${t("rep.currentSeats")} (${seatData?.count ?? seats.length})</summary>
    ${seats.map(seat => `<div class="seat-row"><strong>${escapeHtml(seat.name)}</strong> · ${escapeHtml(seat.shortId || seat.id)}<small>${reportTime(seat.createdAt)}</small></div>`).join("")}
    </details><details class="card seat-history"><summary>${t("hist.title")}${hasHistory ? ` · ${t("hist.rotations",{n:seatData.rotations})}` : ""}</summary>
    ${hasHistory ? `<p class="history-total">${t("hist.total",{n:seatData.total})}</p><p class="meta">${t("hist.limit")}</p>
      ${(seatData.history || []).slice(0,20).map(seat=>`<div class="seat-row history-row"><strong>${escapeHtml(seat.name || seat.id)}</strong><code>${escapeHtml(seat.id)}</code><small>${escapeHtml([seat.status,seat.provider,seat.created].filter(Boolean).join(" · "))}</small></div>`).join("")}` : `<p class="meta">${t("rep.historyPending")}</p>`}</details>` : "";
  return job + childList + history;
}

async function openDetail(id) {
  const root = $("now-root");
  const generation=boardGeneration;
  const known=findCard(id);
  state.detail = {id};
  syncFlowVisibility();
  if (state.demo || (known?.placeholder && !known.liveLog && !known.presence?.source)) {
    state.detail=known;
    if (state.demo && known) {
      const duty = known.flowDuty || known.org?.roleLabel;
      root.innerHTML = `<section class="section"><button class="back" type="button" id="back">${t("back")}</button>
        <article class="card"><div class="card-row">${avatarHtml(known)}<div class="card-body">
        <div class="card-top"><h2 class="name">${escapeHtml(known.name)}</h2>${statusBadge(known)}</div>
        ${duty ? `<p class="meta">${escapeHtml(duty)}</p>` : ""}
        <p class="activity-preview">${escapeHtml(activityText(known))}</p></div></div></article></section>`;
    } else {
      root.innerHTML=`<div class="section"><button class="back" type="button" id="back">${t("back")}</button>${known ? cardHtml(known) : ""}<p class="meta">${escapeHtml(known?.hint || t("placeholderHint"))}</p></div>`;
      bindCardActions(root);
    }
    $("back").addEventListener("click",()=>{state.detail=null;renderNow();});
    return;
  }
  root.innerHTML = `<div class="section"><button class="back" type="button" id="back">${t("back")}</button><p>${t("loadingDetail")}</p></div>`;
  $("back")?.addEventListener("click", () => { state.detail = null; renderNow(); });
  try {
    const detail = await api(`/api/agents/${encodeURIComponent(id)}`);
    if (state.detail?.id !== id) return;
    state.detail = detail;
    const hv = detail.harnessView;
    const cap = hv?.capabilities || detail.capabilities || {};
    const modes = (hv?.availableModes || detail.availableModes || []).map((m) => m.label || m.id || m).join(" / ");
    const logs = (detail.logs || []).map((item) => {
      const typ = item.type || "event";
      const who = typ === "user_message" ? t("logUser") : typ === "assistant_message" ? t("logAssistant") : typ === "reasoning" ? t("logReasoning") : typ;
      const cls = typ === "reasoning" ? "item reasoning" : `item ${typ === "user_message" ? "user" : typ === "assistant_message" ? "assistant" : ""}`;
      return `<div class="${cls}"><div class="who">${escapeHtml(who)}</div>${escapeHtml(item.text || "")}</div>`;
    }).join("") || `<div class='meta'>${t("noLogs")}</div>`;
    root.innerHTML = `
      <div class="section">
        <button class="back" type="button" id="back">${t("back")}</button>
        ${cardHtml({...known, ...detail})}
        ${detailTeamHtml(known || detail, detail)}
        ${modelSettingsHtml({...known,...detail})}
        ${hv ? `
          <div class="card">
            <div class="name">${t("harnessLook")}</div>
            <div class="kv">
              <dt>${t("mode")}</dt><dd>${escapeHtml(hv.mode || t("dash"))}</dd>
              <dt>${t("modes")}</dt><dd>${escapeHtml(modes || t("dash"))}</dd>
              <dt>${t("provider")}</dt><dd>${escapeHtml([hv.provider, hv.model].filter(Boolean).join(" / ") || t("dash"))}</dd>
              <dt>${t("thinking")}</dt><dd>${escapeHtml(hv.thinking || t("dash"))}</dd>
              <dt>${t("staffKey")}</dt><dd>${escapeHtml(hv.staffKey || t("dash"))}</dd>
              <dt>staff</dt><dd>${escapeHtml(hv.staff || "—")}</dd>
              <dt>${t("lastUpdate")}</dt><dd>${escapeHtml(hv.updatedAtLocal || t("dash"))} ${hv.updatedRelative ? "（" + escapeHtml(hv.updatedRelative) + "）" : ""}</dd>
              <dt>${t("persistence")}</dt><dd>${cap.Persistence ? t("yes") : cap.Persistence === false ? t("no") : t("dash")}</dd>
              <dt>${t("mcp")}</dt><dd>${cap.McpServers ? t("yes") : cap.McpServers === false ? t("no") : t("dash")}</dd>
            </div>
            ${(hv.notes || []).map((n) => `<p class="meta">${escapeHtml(n)}</p>`).join("")}
          </div>` : `
          <div class="card">
            <div class="kv">
              <dt>${t("provider")}</dt><dd>${escapeHtml([detail.provider, detail.model].filter(Boolean).join(" / ") || t("dash"))}</dd>
              <dt>${t("thinking")}</dt><dd>${escapeHtml(detail.thinking || t("dash"))}</dd>
              <dt>${t("cwd")}</dt><dd>${escapeHtml(detail.cwd || t("dash"))}</dd>
              <dt>${t("lastUpdate")}</dt><dd>${escapeHtml(detail.updatedAtLocal || t("dash"))}</dd>
            </div>
          </div>`}
        <div data-terminal-host>${terminalHtml(detail.liveLog)}</div>
        <div class="card">
          <div class="card-top"><div class="name">${t("recentLogs")}</div>
            <label class="meta"><input type="checkbox" id="toggle-reason"> ${t("showReasoning")}</label>
          </div>
          <div class="log" id="log-box">${logs}</div>
        </div>
      </div>`;
    bindCardActions(root);
    $("engine-open")?.addEventListener("click",()=>openEngineSettings({...known,...detail}));
    $("back")?.addEventListener("click", () => { state.detail = null; renderNow(); });
    $("toggle-reason")?.addEventListener("change", (ev) => {
      $("log-box")?.classList.toggle("show-reason", ev.target.checked);
    });
  } catch (err) {
    if (err.unauthorized || boardGeneration !== generation || state.detail?.id !== id) return;
    root.innerHTML = `<div class="section"><button class="back" type="button" id="back">${t("back")}</button><div class="error-banner">${escapeHtml(err.message)}</div></div>`;
    $("back")?.addEventListener("click", () => { state.detail = null; renderNow(); });
  }
}

let activeUpload = null;

function openModal(html) {
  activeUpload?.abort();
  activeUpload = null;
  const back = $("modal-back");
  state.modalReturn=document.activeElement;
  back.innerHTML = `<div class="modal">${html}</div>`;
  back.classList.remove("hidden");
  back.querySelector("[data-cancel]")?.addEventListener("click", closeModal);
  back.onclick=(ev)=>{if(ev.target===back)closeModal();};
  const dialog=back.querySelector(".modal");dialog.setAttribute("role","dialog");dialog.setAttribute("aria-modal","true");dialog.setAttribute("tabindex","-1");const title=dialog.querySelector("h3");if(title){title.id="modal-title";dialog.setAttribute("aria-labelledby","modal-title");}dialog.focus({preventScroll:true});
  back.onkeydown=ev=>{if(ev.key==="Escape"){ev.preventDefault();closeModal();return;}if(ev.key!=="Tab")return;const nodes=[...dialog.querySelectorAll('button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled)')];if(!nodes.length)return;const first=nodes[0],last=nodes[nodes.length-1];if(ev.shiftKey&&document.activeElement===first){ev.preventDefault();last.focus();}else if(!ev.shiftKey&&(document.activeElement===last||document.activeElement===dialog)){ev.preventDefault();first.focus();}};
}

function closeModal() {
  activeUpload?.abort();
  activeUpload = null;
  $("modal-back").classList.add("hidden");
  $("modal-back").innerHTML = "";
}



function envelopeHtml(env, { compact } = {}) {
  if (!env) return "";
  const fields = env.fields || [
    { key: t("envelopeRecipient"), value: env.recipient },
    { key: t("envelopeRoute"), value: env.route },
    { key: t("envelopeSender"), value: env.senderName },
    { key: t("envelopeKind"), value: env.kind },
    { key: t("envelopeMaster"), value: env.fromMasterLabel },
  ];
  const rows = fields.map((f) => `<dt>${escapeHtml(f.key)}</dt><dd>${escapeHtml(f.value)}</dd>`).join("");
  if (compact) {
    return `<div class="envelope-stamp">${escapeHtml(env.text || "")}</div>`;
  }
  return `<div class="envelope">
    <div class="envelope-title">${escapeHtml(t("envelopeTitle"))}</div>
    <div class="envelope-stamp">${escapeHtml(env.text || "")}</div>
    <div class="kv">${rows}</div>
  </div>`;
}

async function openHandoff(card) {
  if (!card || state.disconnected || card.actionsDisabled) return;
  openModal(`<h3>${t("handoffTitle")}</h3><p class="meta">${t("handoffLoading", { name: card.name })}</p><button type="button" data-cancel>${t("cancel")}</button>`);
  try {
    const preview = await api(`/api/handoff/preview?from=${encodeURIComponent(card.id)}`);
    const excerpt = (preview.excerpt && preview.excerpt.text) || t("noExcerpt");
    const dests = preview.destinations || [];
    const list = dests.map((d) => {
      const c = d.card;
      const pol = d.policy || {};
      const badge = pol.auto ? t("autoForward") : (pol.requiresConfirm ? t("needsConfirm") : "");
      const env = d.envelope;
      return `<button type="button" class="dest" data-dest="${escapeHtml(c.id)}" data-need-confirm="${pol.requiresConfirm ? "1" : "0"}" data-auto="${pol.auto ? "1" : "0"}">
        <div>
          <div>${escapeHtml(c.name)}</div>
          <div class="why">${escapeHtml(policyReason(pol))}</div>
          ${env ? envelopeHtml(env, { compact: true }) : ""}
        </div>
        <span class="badge ${pol.auto ? "status-running" : "status-permission"}">${escapeHtml(badge)}</span>
      </button>`;
    }).join("") || `<p class='meta'>${t("noDest")}</p>`;
    openModal(`
      <h3>${t("handoffTitle")}</h3>
      <p class="meta">${t("handoffLead", { name: card.name })}</p>
      <div class="excerpt">${escapeHtml(excerpt)}</div>
      <div class="dest-list">${list}</div>
      <button type="button" data-cancel>${t("cancel")}</button>
    `);
    $("modal-back").querySelectorAll("[data-dest]").forEach((btn) => {
      btn.addEventListener("click", () => chooseHandoffDest(card, preview, btn.getAttribute("data-dest"), btn.getAttribute("data-need-confirm") === "1"));
    });
  } catch (err) {
    if (!err.unauthorized) {
      openModal(`<h3>${t("handoffTitle")}</h3><p>${escapeHtml(err.message)}</p><button type="button" data-cancel>${t("close")}</button>`);
    }
  }
}

async function chooseHandoffDest(source, preview, destId, needsConfirm) {
  const destWrap = (preview.destinations || []).find((d) => d.card.id === destId);
  const dest = destWrap && destWrap.card;
  const policy = destWrap && destWrap.policy;
  if (!dest) return;
  let prompt = (destWrap && preview.prompt) || "";
  try {
    const again = await api(`/api/handoff/preview?from=${encodeURIComponent(source.id)}&to=${encodeURIComponent(destId)}`);
    prompt = again.prompt || prompt;
    Object.assign(policy || {}, again.policy || {});
    if (again.envelope && destWrap) destWrap.envelope = again.envelope;
  } catch (err) {
    if (err.unauthorized) return;
  }
  const sendNow = async (confirmed) => {
    try {
      const res = await api("/api/handoff", {
        method: "POST",
        body: JSON.stringify({ from: source.id, to: destId, prompt, confirm: confirmed, note: "" }),
      });
      closeModal();
      const who = dest.name;
      if (res.dryRun) toast(t("handoffDry", { name: who }));
      else if (res.action === "handoff-human") toast(t("handoffHuman", { name: who }));
      else toast(t("handoffOk", { name: who }));
      await refresh();
    } catch (err) {
      if (!err.unauthorized) toast(err.message);
    }
  };
  if (!needsConfirm) {
    await sendNow(false);
    return;
  }
  openModal(`
    <h3>${t("handoffConfirmTitle")}</h3>
    <p class="meta">${escapeHtml(policyReason(policy) || t("reason_confirm_skip_levels"))}</p>
    ${envelopeHtml((destWrap && destWrap.envelope) || null)}
    <div class="excerpt">${escapeHtml(prompt)}</div>
    <div class="row">
      <button type="button" data-cancel>${t("cancel")}</button>
      <button type="button" class="btn primary" id="do-handoff">${t("handoffConfirm")}</button>
    </div>
  `);
  $("modal-back").querySelector("#do-handoff").addEventListener("click", () => sendNow(true));
}

function openSendSheet({title, lead, options = "", confirmLabel, submit}) {
  if (state.demo) return;
  openModal(`
    <h3>${escapeHtml(title)}</h3>${lead}
    <textarea id="prompt" aria-label="${escapeHtml(t("send.message"))}" placeholder="${escapeHtml(t("sendPlaceholder"))}"></textarea>
    <div class="send-attachments">
      <div class="file-picker">
        <span aria-hidden="true">＋</span><span>${escapeHtml(t("attach.choose"))}</span>
        <input id="send-files" type="file" multiple aria-label="${escapeHtml(t("attach.choose"))}" aria-describedby="attachment-limits">
      </div>
      <small id="attachment-limits">${escapeHtml(t("attach.limits"))}</small>
      <ul id="selected-files"></ul>
      <p id="attachment-feedback" role="status" aria-live="polite"></p>
    </div>
    ${options}
    <div class="row">
      <button type="button" class="btn" data-cancel>${t("cancel")}</button>
      <button type="button" class="btn primary" id="do-send">${escapeHtml(confirmLabel)}</button>
    </div>
  `);
  const button = $("do-send"), input = $("prompt");
  const picker = $("send-files"), list = $("selected-files"), feedback = $("attachment-feedback");
  const entries = [];
  const maxFileBytes = 20 * 1024 * 1024;
  const maxTotalBytes = 40 * 1024 * 1024;
  const maxFiles = 4;
  const sizeLabel = bytes => {
    const unit = bytes >= 1024 * 1024 ? "MiB" : bytes >= 1024 ? "KiB" : "B";
    const divisor = unit === "MiB" ? 1024 * 1024 : unit === "KiB" ? 1024 : 1;
    return new Intl.NumberFormat(currentLang(), {maximumFractionDigits: 1}).format(bytes / divisor) + " " + unit;
  };
  function renderFiles() {
    list.replaceChildren(...entries.map((entry, index) => {
      const row = document.createElement("li");
      const name = document.createElement("bdi");
      name.textContent = entry.file.name;
      const size = document.createElement("small");
      size.textContent = sizeLabel(entry.file.size);
      const remove = document.createElement("button");
      remove.type = "button"; remove.dataset.removeAttachment = String(index);
      remove.disabled = picker.disabled;
      remove.textContent = "×";
      remove.setAttribute("aria-label", t("attach.remove", {name: entry.file.name}));
      remove.onclick = () => {
        entries.splice(index, 1);
        feedback.textContent = "";
        renderFiles();
        (list.querySelector("button") || picker).focus();
      };
      row.append(name,size,remove);
      return row;
    }));
  }
  picker.onchange = () => {
    const additions = Array.from(picker.files);
    picker.value = "";
    const total = [...entries.map(entry => entry.file), ...additions].reduce((sum,file) => sum + file.size, 0);
    const tooLarge = additions.find(file => file.size > maxFileBytes);
    if (tooLarge) feedback.textContent = t("attach.tooLarge", {name: tooLarge.name});
    else if (entries.length + additions.length > maxFiles || total > maxTotalBytes) feedback.textContent = t("attach.selectionLimit");
    else {
      entries.push(...additions.map(file => ({file, id: null})));
      feedback.textContent = "";
      renderFiles();
    }
  };
  button.onclick = async () => {
    if (button.disabled) return;
    const prompt = input.value.trim();
    if (!prompt && !entries.length) { input.focus(); feedback.textContent = t("attach.empty"); return; }
    if (state.demo || state.authRequired || state.disconnected || !navigator.onLine) { feedback.textContent=t("net.retained"); return; }
    const generation = boardGeneration;
    const session = new AbortController();
    activeUpload = session;
    let dispatching = false, unknown = false;
    button.disabled = true;
    input.readOnly = true;
    picker.disabled = true;
    renderFiles();
    feedback.textContent = "";
    try {
      for (const [index,entry] of entries.entries()) {
        if (entry.id) continue;
        feedback.textContent = t("attach.uploading", {n:index + 1,total:entries.length,name:entry.file.name});
        const result = await api("/api/attachments", {
          method: "POST", body: entry.file, timeoutMs: 120000, signal: session.signal,
          headers: {"Content-Type":"application/octet-stream", "X-Attachment-Name":encodeURIComponent(entry.file.name)}
        });
        if (result.ok !== true || typeof result.attachment?.id !== "string" || !result.attachment.id ||
            result.attachment.size !== entry.file.size) throw new Error(t("attach.unconfirmed"));
        entry.id = result.attachment.id;
      }
      if (session.signal.aborted || !button.isConnected || generation !== boardGeneration || state.demo) return;
      if (state.authRequired || state.disconnected || !navigator.onLine) { feedback.textContent=t("net.retained"); return; }
      feedback.textContent = "";
      activeUpload = null;
      dispatching = true;
      await submit(prompt, button, entries.map(entry => entry.id));
    } catch (err) {
      if (session.signal.aborted || !button.isConnected || err.unauthorized) return;
      if (dispatching && (!err.status || err.status >= 500)) {
        unknown = true;
        feedback.textContent = t("send.unknown");
      } else if (!dispatching) {
        const unsupported = [404,405,501].includes(err.status);
        feedback.textContent = t(unsupported ? "attach.unsupported" :
          err.message === "bad-attachment-name" ? "attach.badName" : "attach.failed");
      } else if (err.message === "unknown-attachment") {
        for (const entry of entries) entry.id = null;
        feedback.textContent = t("attach.expired");
      } else {
        feedback.textContent = err.message;
      }
    } finally {
      if (activeUpload === session) activeUpload = null;
      button.disabled = unknown;
      picker.disabled = unknown;
      input.readOnly = unknown;
      if (button.isConnected) renderFiles();
    }
  };
}

function confirmSend(card) {
  if (!canSendCard(card)) return;
  const modes = sendModes(card);
  const inbox = card.delivery === "inbox";
  const route = inbox ? `<p class="send-route">${escapeHtml(inboxRoute(card))} · ${escapeHtml(t("send.inboxHint"))}</p>` : "";
  const select = modes.length > 1 ? `<label class="field-label" for="send-behavior">${t("ui.deliveryMode")}</label>
    <select id="send-behavior">${modes.map(mode => `<option value="${mode}">${escapeHtml(t("ui." + mode))}</option>`).join("")}</select>`
    : modes[0] === "interrupt" ? `<p class="meta">${t("ui.interrupt")}</p>` : "";
  openSendSheet({
    title: t("sendTitle"),
    lead: `<p class="meta">${escapeHtml(t("sendLead", {name: card.name, id: card.shortId || ""}))}</p>${route}`,
    options: select, confirmLabel: t("sendConfirm"),
    async submit(prompt, button, ids) {
      const current = findCard(card.id);
      if (!canSendCard(current)) { toast(t("send.unavailable")); return; }
      const behavior = $("send-behavior")?.value || modes[0];
      if (!sendModes(current).includes(behavior)) { toast(t("send.unavailable")); return; }
      const res = await api(`/api/agents/${encodeURIComponent(card.id)}/send`, {
        method: "POST", body: JSON.stringify({confirm: true, prompt, behavior, ...(ids.length ? {attachmentIds:ids} : {})}),
      });
      if (res.ok !== true) throw new Error(t("send.unknown"));
      if (button.isConnected) closeModal();
      toast(t(res.dryRun ? "sentDry" : res.delivery === "inbox" ? "send.inboxDelivered" : "sentOk"));
    },
  });
}

function openFavoriteSend() {
  if (favoriteDelivery) { showFavoriteReport(favoriteDelivery); renderNow(); return; }
  const cards = favoriteTargets();
  const eligible = new Set(cards.filter(canBroadcastTo).map(card => card.id));
  if (!eligible.size) return;
  const recipients = cards.map(card => {
    const route = !canBroadcastTo(card) ? t("send.unavailable") : card.delivery === "inbox" ? inboxRoute(card) : "";
    return `<li><span>${escapeHtml(cardTitle(card))}</span><small>${escapeHtml(route)}</small></li>`;
  }).join("");
  openSendSheet({
    title: t("send.favorites", {n: cards.length}),
    lead: `<ul class="send-recipients">${recipients}</ul>${cards.some(card => card.delivery === "inbox") ? `<p class="send-route">${escapeHtml(t("send.inboxHint"))}</p>` : ""}`,
    confirmLabel: t("send.confirmCount", {n: eligible.size}),
    submit: (prompt, button, ids) => sendFavorites(cards, eligible, prompt, ids),
  });
}

function showFavoriteReport(job) {
  openModal(`<h3>${t("send.results")}</h3>
    <p class="meta" id="send-summary" role="status"></p>
    <ul class="send-recipients" id="send-results"></ul>
    <div class="row"><button class="btn" type="button" data-cancel>${t("send.close")}</button></div>`);
  paintFavoriteReport(job);
}

function paintFavoriteReport(job) {
  const list = $("send-results");
  if (!list || favoriteDelivery !== job) return;
  const summary = job.done ? t("send.finished", {
    sent: job.rows.filter(row => row.state === "sent").length, n: job.rows.length,
  }) : t("send.progress", {n: job.rows.length});
  $("send-summary").textContent = summary;
  list.innerHTML = job.rows.map(row => `<li data-result="${row.state}"><span>${escapeHtml(cardTitle(row.card))}</span>
    <small>${escapeHtml(row.message)}</small></li>`).join("");
  if (job.done) favoriteDelivery = null;
}

function broadcastFailure(code) {
  const reasons = {
    "not-found": "send.seatMissing", "forbidden": "send.unavailable",
    "placeholder cards cannot be operated": "send.unavailable", "this agent cannot be operated": "send.unavailable",
    "behavior-not-offered": "send.unavailable", "not-connected": "send.notConnected",
    "TIMEOUT": "send.unknown", "paseo-error": "send.failed",
  };
  return Object.hasOwn(reasons, code) ? t(reasons[code]) : [t("send.failed"), code].filter(Boolean).join(" · ");
}

async function sendFavorites(cards, eligible, prompt, ids = []) {
  if (favoriteDelivery) return;
  const job = {done: false, rows: cards.map(card => ({card, state: "pending", message: t("send.waiting")}))};
  favoriteDelivery = job;
  showFavoriteReport(job);
  renderNow();
  // The API accepts 1–40 actual seat IDs per request. Never retry an ambiguous POST.
  const batchSize = 40;
  for (let start = 0; start < job.rows.length; start += batchSize) {
    const current = new Map(favoriteTargets().map(card => [card.id, card]));
    const batch = job.rows.slice(start, start + batchSize).filter(row => {
      if (eligible.has(row.card.id) && !state.authRequired && navigator.onLine && canBroadcastTo(current.get(row.card.id))) return true;
      row.state = "skipped";
      row.message = t("send.skipped");
      return false;
    });
    if (!batch.length) continue;
    try {
      const res = await api("/api/agents/broadcast", {method: "POST", timeoutMs: 90000 * batch.length,
        body: JSON.stringify({agentIds: batch.map(row => row.card.id), prompt, confirm: true, ...(ids.length ? {attachmentIds:ids} : {})}),
      });
      if (res.ok !== true || !Array.isArray(res.results)) throw new Error(t("send.unknown"));
      const results = new Map(res.results.map(item => [item.agentId, item]));
      for (const row of batch) {
        const item = results.get(row.card.id);
        if (!item || typeof item.ok !== "boolean") {
          row.state = "unknown"; row.message = t("send.unknown");
        } else if (!item.ok && item.error === "TIMEOUT") {
          row.state = "unknown"; row.message = t("send.unknown");
        } else if (!item.ok) {
          row.state = "failed"; row.message = `✗ ${broadcastFailure(item.error)}`;
        } else if (item.dryRun) {
          row.state = "dry"; row.message = t("send.dry");
        } else {
          row.state = "sent";
          row.message = `✓ ${t(item.delivery === "inbox" ? "send.inboxDelivered" : "send.delivered")}`;
        }
      }
    } catch (err) {
      const refused = err.status >= 400 && err.status < 500 || err.unauthorized;
      for (const row of batch) {
        row.state = refused ? "failed" : "unknown";
        row.message = refused ? `✗ ${broadcastFailure(err.message)}` : t("send.unknown");
      }
      break;
    }
    paintFavoriteReport(job);
  }
  for (const row of job.rows.filter(row => row.state === "pending")) {
    row.state = "skipped"; row.message = t("send.notAttempted");
  }
  job.done = true;
  paintFavoriteReport(job);
  renderNow();
}

function confirmStop(card) {
  if (!card || state.disconnected || card.actionsDisabled) return;
  openModal(`
    <h3>${t("stopTitle")}</h3>
    <p class="meta">${t("stopLead", { name: card.name })}</p>
    <div class="row">
      <button type="button" data-cancel>${t("cancel")}</button>
      <button type="button" class="btn danger" id="do-stop">${t("stopConfirm")}</button>
    </div>
  `);
  $("modal-back").querySelector("#do-stop").addEventListener("click", async () => {
    try {
      const res = await api(`/api/agents/${encodeURIComponent(card.id)}/stop`, {
        method: "POST",
        body: JSON.stringify({ confirm: true }),
      });
      closeModal();
      toast(res.dryRun ? t("stopDry") : t("stopOk"));
    } catch (err) {
      if (!err.unauthorized) toast(err.message);
    }
  });
}

function confirmDecision(id, act) {
  const verb = act === "approve" ? t("approve") : t("reject");
  const path = act === "approve" ? "approve" : "reject";
  openModal(`
    <h3>${t("decideTitle", { verb })}</h3>
    <p class="meta">${t("decideLead", { id })}</p>
    <textarea id="note" placeholder="${t("notePlaceholder")}"></textarea>
    <div class="row">
      <button type="button" data-cancel>${t("cancel")}</button>
      <button type="button" class="btn primary" id="do-decide">${verb}</button>
    </div>
  `);
  $("modal-back").querySelector("#do-decide").addEventListener("click", async () => {
    const note = $("modal-back").querySelector("#note").value.trim();
    try {
      const res = await api(`/api/decisions/${encodeURIComponent(id)}/${path}`, {
        method: "POST",
        body: JSON.stringify({ confirm: true, note }),
      });
      closeModal();
      toast(res.dryRun ? t("decideDry") : t("decideOk", { verb }));
      await refresh();
    } catch (err) {
      if (err.code === "decisions_conflict") {
        closeModal();
        toast(t("decideConflict"));
        await refresh();
        return;
      }
      if (!err.unauthorized) toast(err.message);
    }
  });
}


const REDACT_KEY = "orgboard.redactPreviews";
const BUBBLE_MS = 4500;
const LIVE_MS = 3000;
const LIVE_MS_WORKSPACE = 2000;
const TICKER_LIMIT = 12;

function prefersReducedMotion() {
  return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

function loadRedactPref() {
  try { state.redactPreviews = localStorage.getItem(REDACT_KEY) === "1"; } catch (_) { state.redactPreviews = false; }
  document.body.classList.toggle("redact-previews", state.redactPreviews);
}

function setRedactPreviews(on) {
  state.redactPreviews = !!on;
  if (!state.demo) {
    try { localStorage.setItem(REDACT_KEY, state.redactPreviews ? "1" : "0"); } catch (_) {}
    invalidateFlow();
    void refreshFlow();
  }
  document.body.classList.toggle("redact-previews", state.redactPreviews);
  applyChrome();
  if (state.detail) openDetail(state.detail.id); else if (state.overview) renderNow();
}

function stripEnvelopeClient(text) {
  return String(text || "")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !/^(〔|［|\[)?(ダイレクトボックス|バイパスボックス|出どころ)/.test(line) && !/ご主人様の言葉\s*=/.test(line))
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
}

function clipPreview(text, limit) {
  const clean = stripEnvelopeClient(text);
  if (clean.length <= limit) return clean;
  return clean.slice(0, limit) + "…";
}

function allOverviewCards(overview) {
  const roster = (overview && overview.roster) || {};
  const seen = new Set();
  const cards = [];
  for (const c of [...(roster.harness || []), ...(roster.agents || [])]) {
    if (!c || !c.id || seen.has(c.id)) continue;
    seen.add(c.id);
    cards.push(c);
  }
  return cards;
}

function indexOverviewCards(overview) {
  const map = {};
  for (const c of allOverviewCards(overview)) map[c.id] = c;
  return map;
}

function cardTitle(card) {
  return (card && card.org && card.org.title) || (card && card.name) || (card && card.id) || "";
}

function resolveSenderId(cards, senderName, senderId) {
  if (senderId && cards[senderId]) return senderId;
  if (!senderName) return null;
  const key = String(senderName).split("（")[0].trim();
  for (const id of Object.keys(cards)) {
    const card = cards[id];
    const title = (card.org && card.org.title) || "";
    const name = card.name || "";
    if (title === key || title === senderName || name === senderName || name.startsWith(key)) return id;
  }
  return null;
}

function diffOverview(prev, curr) {
  if (!prev || !curr) return [];
  const prevIdx = indexOverviewCards(prev);
  const currIdx = indexOverviewCards(curr);
  const events = [];
  for (const id of Object.keys(currIdx)) {
    const card = currIdx[id];
    const old = prevIdx[id];
    if (!old) continue;
    if (old.statusKind !== card.statusKind) {
      if (card.statusKind === "running") {
        events.push({ type: "started", agentId: id, name: cardTitle(card) });
      }

    }
    const oldAct = old.activity || {};
    const newAct = card.activity || {};
    if (newAct.id && newAct.id !== oldAct.id) {
      const preview = clipPreview(newAct.preview || "", 40);
      events.push({
        type: "message",
        id: String(newAct.id),
        agentId: id,
        name: cardTitle(card),
        preview,
        role: newAct.role || "said",
        senderName: newAct.senderName,
      });
      if ((newAct.role || "said") === "received") {
        const fromId = resolveSenderId(currIdx, newAct.senderName, newAct.senderId);
        if (fromId && fromId !== id) {
          events.push({
            type: "packet",
            id: `packet:${fromId}:${id}:${newAct.id}`,
            fromId,
            toId: id,
            fromName: cardTitle(currIdx[fromId]),
            toName: cardTitle(card),
            preview,
          });
        }
      }
    }
  }
  const previousReports = new Set((prev.reports?.latest || []).map(r => r.id));
  for (const report of curr.reports?.latest || []) {
    if (report.outcome === "done" && !previousReports.has(report.id)) {
      events.push({type:"completed", id:"report:"+report.id, agentId:report.agentId, name:reportAuthor(report)});
    }
  }
  return events;
}

function workspaceCastCards() {
  const all = allOverviewCards(state.overview).filter((c) => c.org);
  const best = new Map();
  for (const c of all) {
    const key = c.org.id;
    const prev = best.get(key);
    const rank = (x) => (x.statusKind === "running" ? 3 : 0) + (x.placeholder ? 0 : 2);
    if (!prev || rank(c) > rank(prev)) best.set(key, c);
  }
  return [...best.values()].sort((a, b) => {
    const lv = ((a.org && a.org.level) || 99) - ((b.org && b.org.level) || 99);
    if (lv) return lv;
    const an = (a.org && a.org.title) || a.name || "";
    const bn = (b.org && b.org.title) || b.name || "";
    return an.localeCompare(bn, "ja");
  });
}

function renderWorkspaceCast() {
  const root = $("workspace-cast");
  if (!root) return;
  const cards = workspaceCastCards();
  root.innerHTML = cards.map((c) => `
    <div class="cast" data-id="${escapeHtml(c.id)}">
      ${avatarHtml(c)}
      <div class="cast-name">${escapeHtml((c.org && c.org.title) || c.name || "")}</div>
      <div class="cast-meta">${escapeHtml(statusText(c.statusKind, c.statusLabel))}${c.modelLabel ? " · " + escapeHtml(c.modelLabel) : ""}</div>
    </div>`).join("") || `<p class="meta">${escapeHtml(t("noAgents"))}</p>`;
}

function syncWorkspaceStatus() {
  if (!state.workspaceOpen) return;
  const root = $("workspace-cast");
  if (!root) return;
  const cards = workspaceCastCards();
  const existing = [...root.querySelectorAll(".cast")].map((el) => el.getAttribute("data-id"));
  const ids = cards.map((c) => c.id);
  if (existing.join() !== ids.join()) {
    renderWorkspaceCast();
    return;
  }
  for (const c of cards) {
    const meta = root.querySelector(`.cast[data-id="${CSS.escape(c.id)}"] .cast-meta`);
    if (meta) meta.textContent = `${statusText(c.statusKind, c.statusLabel)}${c.modelLabel ? " · " + c.modelLabel : ""}`;
    const wrap = root.querySelector(`[data-avatar-for="${CSS.escape(c.id)}"]`);
    if (wrap) wrap.classList.toggle("is-running", c.statusKind === "running");
  }
}

function enterWorkspace() {
  state.workspaceOpen = true;
  const el = $("workspace");
  el.classList.remove("hidden");
  el.hidden = false;
  document.body.classList.add("workspace-open");
  renderWorkspaceCast();
  startLivePoll();
  const frame = el.querySelector(".workspace-frame");
  if (frame && frame.requestFullscreen) {
    frame.requestFullscreen().catch(() => {});
  }
}

function exitWorkspace() {
  state.workspaceOpen = false;
  const el = $("workspace");
  el.classList.add("hidden");
  el.hidden = true;
  document.body.classList.remove("workspace-open");
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  }
}

function avatarAnchor(agentId) {
  if (state.workspaceOpen) {
    const el = document.querySelector(`#workspace-cast [data-avatar-for="${CSS.escape(agentId)}"] .avatar, #workspace-cast [data-avatar-for="${CSS.escape(agentId)}"] .avatar-fallback, #workspace-cast .cast[data-id="${CSS.escape(agentId)}"] .avatar, #workspace-cast .cast[data-id="${CSS.escape(agentId)}"] .avatar-fallback`);
    if (el) return el;
  }
  return document.querySelector(`[data-avatar-for="${CSS.escape(agentId)}"] .avatar, [data-avatar-for="${CSS.escape(agentId)}"] .avatar-fallback, article.card[data-id="${CSS.escape(agentId)}"] .avatar, article.card[data-id="${CSS.escape(agentId)}"] .avatar-fallback`);
}

function showSpeechBubble(anchorId, event, side) {
  const preview = clipPreview(event.preview || "", 40);
  if (!preview) return;
  const anchor = avatarAnchor(anchorId);
  if (!anchor) return;
  const rect = anchor.getBoundingClientRect();
  const bubble = document.createElement("div");
  bubble.className = "speech-bubble" + (side === "received" ? " received" : "");
  bubble.setAttribute("data-event-id", event.id || "");
  const who = event.role === "said" ? (event.name || "") : (event.senderName || event.name || "");
  bubble.innerHTML = `${who ? `<div class="speech-who">${escapeHtml(who)}</div>` : ""}<div class="speech-text">${escapeHtml(preview)}</div>`;
  document.body.appendChild(bubble);
  const bw = bubble.offsetWidth;
  const left = side === "received"
    ? Math.max(8, rect.left - bw - 8)
    : Math.min(window.innerWidth - bw - 8, rect.right + 8);
  const top = Math.max(8, rect.top - 8);
  bubble.style.left = `${left}px`;
  bubble.style.top = `${top}px`;
  const life = prefersReducedMotion() ? 1800 : BUBBLE_MS;
  setTimeout(() => {
    bubble.classList.add("leaving");
    setTimeout(() => bubble.remove(), prefersReducedMotion() ? 0 : 280);
  }, life);
}

function showSpeechForEvent(event) {
  const preview = clipPreview(event.preview || "", 40);
  if (!preview) return;
  const eventWithPreview = { ...event, preview };
  if (event.role === "said") {
    showSpeechBubble(event.agentId, eventWithPreview, "said");
    return;
  }
  showSpeechBubble(event.agentId, eventWithPreview, "received");
  if (event.senderName) {
    const cards = indexOverviewCards(state.overview);
    const senderId = resolveSenderId(cards, event.senderName, event.senderId);
    if (senderId && senderId !== event.agentId) {
      showSpeechBubble(senderId, eventWithPreview, "said");
    }
  }
}

function flyPacket(fromId, toId) {
  const from = avatarAnchor(fromId);
  const to = avatarAnchor(toId);
  if (!from || !to) return;
  if (prefersReducedMotion()) {
    from.classList.add("done-pulse");
    to.classList.add("done-pulse");
    setTimeout(() => { from.classList.remove("done-pulse"); to.classList.remove("done-pulse"); }, 400);
    return;
  }
  const a = from.getBoundingClientRect();
  const b = to.getBoundingClientRect();
  const packet = document.createElement("div");
  packet.className = "packet";
  packet.style.left = `${a.left + a.width / 2}px`;
  packet.style.top = `${a.top + a.height / 2}px`;
  packet.style.transition = "left .7s ease-in-out, top .7s ease-in-out, opacity .7s ease-in";
  document.body.appendChild(packet);
  requestAnimationFrame(() => requestAnimationFrame(() => {
    packet.style.left = `${b.left + b.width / 2}px`;
    packet.style.top = `${b.top + b.height / 2}px`;
    packet.style.opacity = "0.2";
  }));
  setTimeout(() => packet.remove(), 800);
}

function pulseCompleted(agentId) {
  const wrap = document.querySelector(`[data-avatar-for="${CSS.escape(agentId)}"]`);
  if (!wrap) return;
  wrap.classList.remove("is-running");
  wrap.classList.remove("done-pulse");
  void wrap.offsetWidth;
  wrap.classList.add("done-pulse");
  setTimeout(() => wrap.classList.remove("done-pulse"), prefersReducedMotion() ? 200 : 1000);
}

function syncRunningRings() {
  const cards = indexOverviewCards(state.overview);
  document.querySelectorAll("[data-avatar-for]").forEach((el) => {
    const id = el.getAttribute("data-avatar-for");
    const card = cards[id];
    el.classList.toggle("is-running", !!(card && card.statusKind === "running"));
  });
}

function tickerText(event) {
  if (event.type === "started") return t("tickerStarted", { name: event.name || "" });
  if (event.type === "completed") return t("tickerCompleted", { name: event.name || "" });
  if (event.type === "packet") return t("tickerPacket", { from: event.fromName || "", to: event.toName || "" });
  if (event.type === "message") {
    const preview = clipPreview(event.preview || "", 40);
    return `<span>${escapeHtml(t("tickerMessage", { name: event.name || "", preview: "" }).replace(/:\s*$/, ": "))}</span><span class="tick-preview">${escapeHtml(preview)}</span>`;
  }
  return "";
}

function pushTicker(event) {
  const html = tickerText(event);
  if (!html) return;
  for (const id of ["event-ticker", "workspace-ticker"]) {
    const el = $(id);
    if (!el) continue;
    el.hidden = false;
    const row = document.createElement("div");
    row.className = "tick";
    row.innerHTML = html;
    el.prepend(row);
    while (el.children.length > TICKER_LIMIT) el.removeChild(el.lastChild);
  }
}

function applyDerivedEvents(events) {
  for (const event of events || []) {
    const eid = event.id || `${event.type}:${event.agentId}:${event.fromId || ""}:${event.toId || ""}`;
    if (state.liveSeen.has(eid)) continue;
    state.liveSeen.add(eid);
    if (event.type === "message") showSpeechForEvent(event);
    if (event.type === "packet") flyPacket(event.fromId, event.toId);
    if (event.type === "completed") pulseCompleted(event.agentId);
    if (event.type === "started") syncRunningRings();
    pushTicker(event);
  }
}

function updateDetailStatus(){if(!state.detail)return;const root=$("now-root");root.querySelectorAll(".card[data-id]").forEach(el=>{const c=findCard(el.dataset.id)||{...state.detail,clientUnconfirmed:true,actionsDisabled:true};const badge=el.querySelector('.badge[class*="status-"]');if(badge)badge.outerHTML=statusBadge(c);el.querySelectorAll("button[data-act]").forEach(btn=>{if(btn.dataset.act!=="detail")btn.disabled=state.disconnected||c.actionsDisabled||c.placeholder;if(btn.dataset.act==="archive"&&!canArchiveCard(c))btn.remove();});});}
let terminalRequestActive = false;
async function refreshTerminal() {
  const detail = state.detail;
  const host = $("now-root").querySelector("[data-terminal-host]");
  if (!host || !detail?.liveLog || terminalRequestActive || state.disconnected || state.panel !== "now") return;
  terminalRequestActive = true;
  try {
    const latest = await api(`/api/agents/${encodeURIComponent(detail.id)}`);
    if (state.detail !== detail || !host.isConnected) return;
    const previous = host.querySelector("pre");
    const pinned = !previous || previous.scrollHeight - previous.clientHeight - previous.scrollTop < 5;
    const offset = previous?.scrollTop || 0;
    const html = terminalHtml(latest.liveLog);
    if (host.innerHTML !== html) {
      host.innerHTML = html;
      const next = host.querySelector("pre");
      if (next) next.scrollTop = pinned ? next.scrollHeight : offset;
    }
    detail.liveLog = latest.liveLog;
  } catch (err) {
    if (!err.unauthorized && state.detail === detail && host.isConnected) host.textContent = t(detail.liveLog?.source === "inbox" ? "send.inboxUnavailable" : detail.liveLog?.source === "files" ? "rep.filesUnavailable" : "rep.terminalUnavailable");
  } finally {
    terminalRequestActive = false;
  }
}

// One request and one timer: slow responses cannot overtake newer snapshots.
let overviewRequest = null;
let liveEnabled = false;
let connectionFailures = 0;
let lastRoundTrip = null;
async function pollOverview() {
  if (state.demo) return;
  if (overviewRequest) return overviewRequest;
  const generation = boardGeneration;
  const started = performance.now();
  overviewRequest = (async () => {
    try {
      const prev = state.overview;
      const curr = await api("/api/overview");
      if (generation !== boardGeneration) return;
      lastRoundTrip = Math.round(performance.now() - started);
      if (curr.brand) state.brand = curr.brand;
      // A daemon failure must not replace the last usable roster with placeholders.
      if (curr.ok === false && prev?.ok) throw new Error(t("net.upstream"));
      state.overview = curr; state.receivedAt = new Date();
      state.disconnected = curr.ok === false;
      connectionFailures = state.disconnected ? connectionFailures + 1 : 0;
      document.body.classList.toggle("is-stale", state.disconnected);
      $("error").classList.toggle("hidden", !state.disconnected);
      if (state.disconnected) $("error").textContent = t("net.upstream");
      showApp(); applyChrome();
      if (!state.detail) renderNow(); else updateDetailStatus();
      if (state.detail) void refreshTerminal();
      if (prev) applyDerivedEvents(diffOverview(prev, curr));
      syncRunningRings();
      if (state.workspaceOpen) syncWorkspaceStatus();
      renderCounts(); renderConnection();
      if (state.disconnected) { invalidateFlow(); displayFlow(null); }
      else void refreshFlow();
      if (document.querySelector(".header-menu")?.open) void loadHeaderReports();
      if (!prev) { renderBench(); renderSettings(); }
    } catch (err) {
      if (err.unauthorized || generation !== boardGeneration) return;
      connectionFailures++;
      state.disconnected = true;
      document.body.classList.add("is-stale");
      $("loading-shell")?.classList.add("hidden");
      if (!state.authRequired) showApp();
      $("error").textContent = t("net.retained");
      $("error").classList.remove("hidden");
      if (!state.detail) renderNow(); else updateDetailStatus();
      renderConnection(); renderCounts();
      invalidateFlow();
      displayFlow(null);
    } finally {
      if (generation === boardGeneration) {
        overviewRequest = null;
        if (liveEnabled && !document.hidden && !state.authRequired) scheduleLivePoll();
      }
    }
  })();
  return overviewRequest;
}
function stopLivePoll() {
  liveEnabled = false;
  clearTimeout(state.liveTimer); state.liveTimer = null;
}
function retryDelay() {
  return Math.min(30000, (state.workspaceOpen ? LIVE_MS_WORKSPACE : LIVE_MS) * Math.pow(2, Math.min(connectionFailures, 3)));
}
function scheduleLivePoll() {
  clearTimeout(state.liveTimer);
  state.nextPollAt = Date.now() + retryDelay();
  state.liveTimer = setTimeout(pollOverview, retryDelay());
}
function startLivePoll() {
  if (state.demo) return;
  liveEnabled = true;
  if (!document.hidden && !state.authRequired) scheduleLivePoll();
}
function reconnectNow() {
  if (state.demo) return;
  clearTimeout(state.liveTimer);
  startLivePoll();
  return pollOverview();
}

function setupWorkspace() {
  loadRedactPref();
  document.querySelector(".header-menu")?.addEventListener("toggle", event => { if (event.target.open) void loadHeaderReports(); });
  $("btn-workspace")?.addEventListener("click", enterWorkspace);
  $("btn-redact")?.addEventListener("click", () => setRedactPreviews(!state.redactPreviews));
  $("workspace-exit")?.addEventListener("click", exitWorkspace);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && state.workspaceOpen) exitWorkspace();
  });
}

function renderAll() {
  renderConnection();
  renderCounts();
  if (!state.detail) renderNow();
  renderBench();
  renderIo();
  renderSettings();
}

async function refresh() {
  if (state.demo) { renderSampleBoard(); return; }
  const generation = boardGeneration;
  flowUpdatedAt = 0;
  startLivePoll();
  await pollOverview();
  if (generation === boardGeneration && !state.disconnected && !state.authRequired) {
    try { state.io = await api("/api/io"); renderIo(); }
    catch (err) { if (generation === boardGeneration && !err.unauthorized) state.io = null; }
  }
}

function selectPanel(panel) {
  state.panel = panel;
  if (panel !== "now") state.detail = null;
  document.querySelectorAll(".nav button[data-panel]").forEach(button => {
    const active = button.dataset.panel === panel;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  document.querySelectorAll("#app > .panel").forEach(section => section.classList.toggle("active", section.id === `panel-${panel}`));
  syncFlowVisibility();
  if (panel === "now") { renderNow(); void refreshFlow(); }
}

function setupNav() {
  document.querySelectorAll(".nav button[data-panel]").forEach(btn => {
    btn.addEventListener("click", () => selectPanel(btn.dataset.panel));
  });
  $("refresh").addEventListener("click", refresh);
  $("mode-switch")?.addEventListener("click", event => { event.preventDefault(); setBoardDemo(!state.demo); });
  $("flow-preview")?.addEventListener("click", event => { event.preventDefault(); setBoardDemo(true); });
}

function renderSampleBoard() {
  const lang = currentLang();
  const snapshot = FlowData.sample(lang);
  state.overview = FlowData.sampleOverview(snapshot, lang);
  state.brand = state.overview.brand;
  state.receivedAt = new Date(snapshot.at);
  state.disconnected = false;
  showApp();
  applyChrome();
  displayFlow(snapshot);
  renderAll();
  if (state.workspaceOpen) renderWorkspaceCast();
  if (state.detail) void openDetail(state.detail.id);
}

function setBoardDemo(enabled) {
  if (state.demo === enabled) return;
  if (writeRequests || (favoriteDelivery && !favoriteDelivery.done)) { toast(t("flow.pendingAction")); return; }
  boardGeneration++;
  state.demo = enabled;
  document.documentElement.dataset.mode = enabled ? "sample" : "live";
  for (const controller of cancellableRequests) controller.abort();
  stopLivePoll();
  invalidateFlow();
  overviewRequest = null;
  headerReportsRequest = false;
  headerReports = null;
  headerReportsError = false;
  favoriteDelivery = null;
  connectionFailures = 0;
  lastRoundTrip = null;
  if (state.workspaceOpen) exitWorkspace();
  closeModal();
  state.detail = state.overview = state.receivedAt = state.brand = state.io = null;
  state.authRequired = state.disconnected = state.searchOpen = false;
  state.filter = "all";
  state.query = "";
  state.familyOpen.clear();
  state.selectedWorkers.clear();
  state.liveSeen.clear();
  state.liveReady = false;
  state.attentionOpen = undefined;
  state.connectionOpen = false;
  if (enabled) state.redactPreviews = false;
  else loadRedactPref();
  document.body.classList.toggle("redact-previews", state.redactPreviews);
  document.body.classList.remove("is-stale");
  for (const id of ["event-ticker","workspace-ticker","workspace-cast","header-reports","bench-root","settings-root","io-root"]) $(id)?.replaceChildren();
  for (const id of ["event-ticker","workspace-ticker"]) if ($(id)) $(id).hidden = true;
  $("toast").classList.add("hidden");
  $("error").classList.add("hidden");
  $("login-error").classList.add("hidden");
  samplePins.clear();
  const url = new URL(location.href);
  if (enabled) url.searchParams.set("demo", "1");
  else url.searchParams.delete("demo");
  history.replaceState(history.state, "", url);
  selectPanel("now");
  if (enabled) {
    renderSampleBoard();
  } else {
    $("app").classList.add("hidden");
    $("loading-shell")?.classList.remove("hidden");
    applyChrome();
    void loadBrand();
    void refresh();
  }
}

async function login() {
  if (state.demo) return;
  const generation = boardGeneration;
  const username = $("username") ? $("username").value : "";
  const password = $("password").value;
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 25000);
  try {
    const res = await fetch("/api/login", {
      signal: controller.signal,
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const data = await res.json().catch(() => ({}));
    if (generation !== boardGeneration) return;
    if (!res.ok) {
      showLogin(data.error || t("loginFailed"));
      return;
    }
    $("password").value = "";
    showApp();
    await refresh();
  } catch (err) {
    if (generation === boardGeneration) showLogin(controller.signal.aborted ? t("net.timeout") : err.message);
  } finally { clearTimeout(deadline); }
}

function init() {
  setupNav();
  setupWorkspace();
  setupConnectionTools();
  document.querySelectorAll("[data-lang]").forEach((btn) => {
    btn.addEventListener("click", () => changeLang(btn.getAttribute("data-lang")));
  });
  const loginForm=$("login-form");if(loginForm)loginForm.addEventListener("submit",event=>{event.preventDefault();login();});else $("login-btn").addEventListener("click",login);
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js").catch(() => {});
  }
  const options = new URLSearchParams(location.search);
  if (["ja","en"].includes(options.get("lang"))) setLang(options.get("lang"));
  if (options.get("demo") === "1") { setBoardDemo(true); return; }
  document.documentElement.dataset.mode = "live";
  applyChrome();
  const generation = boardGeneration;
  Promise.allSettled([loadBrand(),refresh()]).then(() => {
    if (generation !== boardGeneration) return;
    applyChrome();
    if ($("app").classList.contains("hidden") && $("login").classList.contains("hidden")) {
      showApp(); startLivePoll();
    }
  });
}

init();
