(() => {
  "use strict";

  const messages = {
    en: {
      darkTheme: "Dark theme", largeText: "Large text",
      resetAppearance: "Reset appearance", showMore: "Show {n} more", showLess: "Show fewer",
      sample: "Sample data", live: "Live data", unavailable: "Unavailable",
      mixed: "Live + sample", partial: "Partial data", loading: "Loading…",
      updated: "Updated", snapshot: "Sample snapshot", undated: "Time unavailable",
      preview: "View sample", openLive: "Open live board", signIn: "Sign in",
      attention: "Needs a decision",
      urgent: "Notify now", digest: "Next digest", silent: "Team only",
      routeLink: "View first item: ",
      noHandoff: "No handoffs recorded.", noRouting: "No routing decisions recorded.",
      noUrgent: "Nothing needs an immediate decision",
      noUrgentReason: "No item in this snapshot was routed for immediate review.",
      pendingUrgent: "Items are waiting for immediate review",
      noUrgentDetails: "No immediate-review details in this snapshot",
      pageDetails: "Item details are not included in this snapshot.",
      noVisibleRouting: "No items for immediate review or the next digest are shown.",
      noEvidence: "The routing source is unavailable.",
      noRoutingSource: "This connection does not provide routing decisions.",
      noHandoffsSource: "This connection does not provide handoff records.",
      missingSource: "No source connected", sampleHint: "Select “View sample” to explore the routing rules.",
      retry: "Could not load this source. Refresh to try again.",
      auth: "Sign in to view this board.", unknown: "Unknown",
      noSubject: "Untitled item", noReason: "No reason supplied",
      noEndpoint: "Unspecified",
    },
    ja: {
      darkTheme: "ダークテーマ", largeText: "文字を大きく",
      resetAppearance: "標準の表示に戻す", showMore: "残り{n}件を見る", showLess: "表示をたたむ",
      sample: "見本データ", live: "実データ", unavailable: "取得できません",
      mixed: "実データ＋見本", partial: "一部を表示", loading: "読み込み中…",
      updated: "更新", snapshot: "見本の時刻", undated: "時刻不明",
      preview: "見本を見る", openLive: "実データを見る", signIn: "ログイン",
      attention: "判断が必要",
      urgent: "すぐに知らせる", digest: "定時報告にまとめる", silent: "チーム内に残す",
      routeLink: "最初の該当項目へ：",
      noHandoff: "受け渡しの記録はまだありません。", noRouting: "通知の分類記録はまだありません。",
      noUrgent: "いますぐ判断が必要な項目はありません",
      noUrgentReason: "この記録には、即時の確認に回った項目はありません。",
      pendingUrgent: "すぐに確認が必要な項目があります",
      noUrgentDetails: "すぐに確認する項目の詳細は未取得です",
      pageDetails: "今回の取得範囲に明細は含まれていません。",
      noVisibleRouting: "すぐに確認する項目と定時報告の明細は、今回の取得範囲にはありません。",
      noEvidence: "通知の分類記録を取得できません。",
      noRoutingSource: "この接続では、通知の振り分け記録を提供していません。",
      noHandoffsSource: "この接続では、席の受け渡し履歴を提供していません。",
      missingSource: "取得元未接続", sampleHint: "「見本を見る」で、どの判断が人に届くか確認できます。",
      retry: "記録を取得できませんでした。更新して再試行できます。",
      auth: "ログインして実データを表示してください。", unknown: "不明",
      noSubject: "件名なし", noReason: "理由の記録なし",
      noEndpoint: "指定なし",
    },
  };
  const routes = ["urgent", "digest", "silent"];
  const sections = ["agents", "handoffs", "routing"];
  let lang = "ja";
  let demo = false;
  let currentSnapshot = null;
  let displayBrand = null;
  let authRequired = false;
  let lastView = "";
  const expanded = new Set();
  const previewLimit = 3;

  const byId = id => document.getElementById(id);
  const copy = key => messages[lang][key];
  const words = value => typeof value === "string" ? value.trim() : "";
  const flowConfig = () => window.FlowConfig || {};
  const preferenceKeys = {theme: "snowrabbit.flow.theme", text: "snowrabbit.flow.text"};
  const preferenceValues = {theme: ["light", "dark"], text: ["normal", "large"]};
  const overrides = {};
  for (const key of Object.keys(preferenceKeys)) {
    try {
      const saved = localStorage.getItem(preferenceKeys[key]);
      if (preferenceValues[key].includes(saved)) overrides[key] = saved;
    } catch { /* private browsing may disallow storage */ }
  }
  const appearance = key => overrides[key] ||
    (preferenceValues[key].includes(flowConfig()[key]) ? flowConfig()[key] : preferenceValues[key][0]);
  function setAppearance(key, value) {
    if (value) overrides[key] = value;
    else delete overrides[key];
    try {
      if (value) localStorage.setItem(preferenceKeys[key], value);
      else localStorage.removeItem(preferenceKeys[key]);
    } catch { /* keep the control effective for this page */ }
  }
  function localImage(value) {
    if (!words(value)) return "";
    try {
      const url = new URL(value, document.baseURI);
      if (url.origin !== location.origin || !["http:", "https:"].includes(url.protocol)) return "";
      return url.href;
    } catch { return ""; }
  }
  function updateAppearance() {
    const doc = document.documentElement;
    const theme = appearance("theme");
    const size = appearance("text");
    doc.dataset.theme = theme;
    doc.dataset.text = size;
    const config = flowConfig();
    const brand = displayBrand || {};
    const accent = [brand.accent?.[theme], brand.accentColor, config.accent?.[theme]]
      .find(color => words(color) && CSS.supports("color", color));
    if (accent) doc.style.setProperty("--flow-accent", accent);
    else doc.style.removeProperty("--flow-accent");
    const icon = localImage(brand.icon) || localImage(config.icon) || localImage("icon.svg");
    const brandImage = byId("flow-brand-icon");
    if (brandImage && brandImage.src !== icon) brandImage.src = icon;
    const favicon = document.querySelector('link[rel~="icon"]');
    if (favicon && favicon.href !== icon) favicon.href = icon;
    const themeButton = document.querySelector("[data-theme-toggle]");
    if (themeButton) {
      themeButton.textContent = copy("darkTheme");
      themeButton.setAttribute("aria-pressed", String(theme === "dark"));
    }
    const sizeButton = document.querySelector("[data-text-toggle]");
    if (sizeButton) {
      sizeButton.textContent = copy("largeText");
      sizeButton.setAttribute("aria-pressed", String(size === "large"));
    }
    const reset = document.querySelector("[data-reset-appearance]");
    if (reset) {
      reset.textContent = copy("resetAppearance");
      reset.disabled = Object.keys(overrides).length === 0;
    }
  }
  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }
  function label(id, value) {
    byId(id).textContent = value;
  }
  function formatTime(value, withDate = false) {
    const wallTime = /^(\d{4}-\d\d-\d\d) (\d\d:\d\d):\d\d$/.exec(words(value));
    if (wallTime) return withDate ? value : wallTime[2];
    const date = words(value) ? new Date(value) : null;
    if (!date || !Number.isFinite(date.getTime())) return "";
    const options = {hour: "2-digit", minute: "2-digit", hourCycle: "h23"};
    if (withDate) Object.assign(options, {month: "short", day: "numeric", timeZoneName: "short"});
    return new Intl.DateTimeFormat(lang, options).format(date);
  }
  function sourceFor(key) {
    const source = currentSnapshot?.sources?.[key];
    return source === "live" || source === "sample" ? source : "unavailable";
  }
  function rowsFor(key) {
    if (sourceFor(key) === "unavailable") return [];
    const items = currentSnapshot?.[key];
    return Array.isArray(items) ? items.filter(item => item && typeof item === "object") : [];
  }
  function unsupportedSource(key) {
    return key !== "agents" && sourceFor("agents") === "live" && sourceFor(key) === "unavailable"
      && !currentSnapshot?.sourceErrors?.[key];
  }
  function unavailableMessage(key) {
    if (authRequired || currentSnapshot?.sourceErrors?.[key] === "unauthorized") return "auth";
    if (!unsupportedSource(key)) return "retry";
    return key === "handoffs" ? "noHandoffsSource" : "noRoutingSource";
  }
  function showSource(id, key) {
    const target = byId(id);
    if (!target) return;
    const source = sourceFor(key);
    target.textContent = copy(unsupportedSource(key) ? "missingSource" : source);
    target.dataset.source = source;
  }
  function emptyList(key, emptyKey) {
    const unavailable = sourceFor(key) === "unavailable";
    const messageKey = unavailable ? unavailableMessage(key) : emptyKey;
    const message = node("p", "empty-message", copy(messageKey));
    if (messageKey === "auth") {
      const signIn = node("a", "signin-link", copy("signIn"));
      signIn.href = "./";
      message.append(" ", signIn);
    }
    return message;
  }
  function portrait(url, className, failed) {
    const src = localImage(url);
    if (!src) return null;
    const image = node("img", className);
    image.alt = "";
    image.loading = "lazy";
    image.decoding = "async";
    image.addEventListener("error", () => failed(image), {once: true});
    image.src = src;
    return image;
  }
  function handoffEndpoint(side, name, actor) {
    const endpoint = node("span", side);
    const image = portrait(actor?.avatarUrl, "handoff-portrait", img => img.remove());
    if (image) endpoint.append(image);
    endpoint.append(node("span", "endpoint-name", words(name) || words(actor?.name) || copy("noEndpoint")));
    return endpoint;
  }
  function handoffRow(event, actors) {
    const row = node("div", "handoff-row");
    row.setAttribute("role", "listitem");
    const dot = node("i", "handoff-dot");
    dot.setAttribute("aria-hidden", "true");
    const main = node("div", "row-main");
    const path = node("div", "transfer-line");
    path.append(handoffEndpoint("from", event.from, actors.get(event.fromId)),
      node("span", "transfer-arrow", "→"), handoffEndpoint("to", event.to, actors.get(event.toId)));
    main.append(path, node("span", "row-meta", words(event.subject) || copy("noSubject")));
    if (words(event.reason)) main.append(node("span", "row-detail", event.reason));
    const extra = node("div", "handoff-extra");
    const clock = formatTime(event.time);
    if (clock) {
      const time = node("time", "row-time", clock);
      time.dateTime = event.time;
      time.title = formatTime(event.time, true);
      extra.append(time);
    }
    if (words(event.state)) extra.append(node("span", "row-state", event.state));
    row.append(dot, main, extra);
    return row;
  }
  function routingRow(item) {
    const kind = routes.includes(item.route) ? item.route : "unknown";
    const row = node("div", "route-row");
    row.setAttribute("role", "listitem");
    row.tabIndex = -1;
    row.dataset.route = kind;
    const glyphs = {urgent: "↗", digest: "≋", silent: "·", unknown: "?"};
    const glyph = node("span", "route-symbol", glyphs[kind]);
    glyph.setAttribute("aria-hidden", "true");
    const main = node("div", "row-main");
    main.append(node("strong", "row-title", words(item.subject) || copy("noSubject")),
      node("span", "row-meta", words(item.reason) || copy("noReason")));
    row.append(glyph, main, node("span", "route-kind", copy(kind)));
    return row;
  }
  function appendRows(root, rows, key) {
    if (demo || rows.length <= previewLimit) {
      root.setAttribute("role", "list");
      root.replaceChildren(...rows);
      return;
    }
    root.removeAttribute("role");
    const list = node("div", "flow-event-list");
    list.id = "flow-items-" + key;
    list.setAttribute("role", "list");
    list.append(...rows);
    const button = node("button", "flow-more");
    button.type = "button";
    button.dataset.flowList = key;
    button.setAttribute("aria-controls", list.id);
    function setOpen(open) {
      for (const row of rows.slice(previewLimit)) row.hidden = !open;
      button.setAttribute("aria-expanded", String(open));
      button.textContent = open ? copy("showLess") : copy("showMore").replace("{n}", String(rows.length - previewLimit));
    }
    setOpen(expanded.has(key));
    button.addEventListener("click", () => {
      if (expanded.has(key)) expanded.delete(key);
      else expanded.add(key);
      setOpen(expanded.has(key));
    });
    root.replaceChildren(list, button);
  }
  function drawHandoffs(actors) {
    const root = byId("handoff-list");
    const handoffs = rowsFor("handoffs");
    if (handoffs.length) appendRows(root, handoffs.map(event => handoffRow(event, actors)), "handoffs");
    else {
      root.removeAttribute("role");
      root.replaceChildren(emptyList("handoffs", "noHandoff"));
    }
    label("handoff-count", sourceFor("handoffs") === "unavailable" ? "—" : String(handoffs.length));
    showSource("handoffs-source", "handoffs");
  }
  function routingCount(kind) {
    const number = currentSnapshot?.routingCounts?.[kind];
    return sourceFor("routing") !== "unavailable" && Number.isSafeInteger(number) && number >= 0 ? number : null;
  }
  function drawRoutingList() {
    const source = sourceFor("routing");
    const root = byId("routing-list");
    const rows = rowsFor("routing");
    const visible = source === "live" ? rows.filter(row => row.route === "urgent" || row.route === "digest") : rows;
    root.removeAttribute("role");
    if (source === "live") {
      const groups = [];
      for (const kind of ["urgent", "digest"]) {
        const items = visible.filter(row => row.route === kind);
        if (!items.length && !(routingCount(kind) > 0)) continue;
        const group = node("section", "routing-group");
        const heading = node("h3", "routing-group-title", copy(kind));
        heading.id = "routing-group-" + kind;
        group.setAttribute("aria-labelledby", heading.id);
        group.append(heading);
        if (items.length) {
          const list = node("div", "routing-group-list");
          // The feed supplies each group in newest-first order.
          appendRows(list, items.map(routingRow), kind);
          group.append(list);
        } else {
          group.append(node("p", "empty-message", copy("pageDetails")));
        }
        groups.push(group);
      }
      root.replaceChildren(...(groups.length ? groups : [node("p", "empty-message", copy("noVisibleRouting"))]));
      label("routing-count", "");
    } else {
      if (visible.length) root.setAttribute("role", "list");
      root.replaceChildren(...(visible.length ? visible.map(routingRow) : [emptyList("routing", "noRouting")]));
      const counts = routes.map(routingCount);
      const total = counts.every(n => n !== null) ? counts.reduce((sum, n) => sum + n, 0) : "—";
      label("routing-count", String(total));
    }
    showSource("routing-source", "routing");
    return visible;
  }
  function drawTrace(decisions) {
    const available = sourceFor("routing") !== "unavailable";
    const urgent = decisions.find(item => item.route === "urgent");
    const openUrgent = routingCount("urgent");
    if (urgent) {
      label("priority-title", words(urgent.subject) || copy("attention"));
      label("priority-reason", words(urgent.reason) || copy("noReason"));
    } else if (available) {
      label("priority-title", copy(openUrgent === null ? "noUrgentDetails" : openUrgent > 0 ? "pendingUrgent" : "noUrgent"));
      label("priority-reason", copy(openUrgent === 0 ? "noUrgentReason" : "pageDetails"));
    } else {
      const missing = unsupportedSource("routing");
      label("priority-title", copy(missing ? "noRoutingSource" : "noEvidence"));
      label("priority-reason", copy(missing ? "sampleHint" : unavailableMessage("routing")));
    }
    showSource("trace-source-label", "routing");
    byId("trace-list").replaceChildren(...routes.map(kind => {
      const count = routingCount(kind);
      const hasTarget = decisions.some(item => item.route === kind);
      const chip = node(hasTarget ? "button" : "div", "trace-node");
      chip.dataset.route = kind;
      chip.append(node("strong", "trace-value", count === null ? "—" : String(count)),
        node("span", "trace-label", copy(kind)));
      if (hasTarget) {
        chip.type = "button";
        chip.setAttribute("aria-label", copy("routeLink") + copy(kind) + (count === null ? "" : " (" + count + ")"));
        chip.addEventListener("click", () => {
          const target = byId("routing-list").querySelector('[data-route="' + kind + '"]');
          target?.focus({preventScroll: true});
          target?.scrollIntoView({block: "center"});
        });
      }
      return chip;
    }));
  }
  function paint() {
    const root = byId("flow-root");
    if (!root) return;
    root.dataset.mode = demo ? "sample" : "live";
    const time = formatTime(currentSnapshot?.at, true);
    label("snapshot-time", time ? copy(demo ? "snapshot" : "updated") + " · " + time : "—");
    label("mode-switch", copy(demo ? "openLive" : "preview"));
    // Polls often change just the time. Keep focus and expanded lists in place.
    const signature = JSON.stringify([lang, demo, authRequired, currentSnapshot?.sources,
      currentSnapshot?.sourceErrors, currentSnapshot?.routingCounts, currentSnapshot?.routing,
      currentSnapshot?.handoffs, rowsFor("agents").map(({id, avatarUrl, name}) => [id, avatarUrl, name])]);
    if (lastView === signature) return;
    lastView = signature;
    const sources = sections.map(sourceFor);
    const mode = demo ? "sample" : sources.every(s => s === "unavailable") ? "unavailable"
      : sources.includes("unavailable") ? "partial" : sources.includes("sample") ? "mixed" : "live";
    label("mode-label", copy(mode));
    byId("mode-label").dataset.source = mode;
    const actors = new Map();
    if (sourceFor("agents") === sourceFor("handoffs")) {
      for (const agent of rowsFor("agents")) {
        if (words(agent.id)) actors.set(agent.id, actors.has(agent.id) ? null : agent);
      }
    }
    drawHandoffs(actors);
    drawTrace(drawRoutingList());
  }
  function setLocale(value) {
    lang = value === "en" ? "en" : "ja";
  }
  function applyPreferences(language, brand) {
    setLocale(language ?? document.documentElement.lang);
    if (brand !== undefined) displayBrand = brand;
    updateAppearance();
  }
  function render(snapshot, options = {}) {
    setLocale(options.lang ?? document.documentElement.lang);
    demo = options.demo === true;
    authRequired = options.authRequired === true;
    currentSnapshot = snapshot || null;
    applyPreferences(lang, demo ? null : currentSnapshot?.brand);
    paint();
  }
  function clear(options = {}) {
    currentSnapshot = null;
    displayBrand = null;
    lastView = "";
    expanded.clear();
    setLocale(options.lang ?? document.documentElement.lang);
    const root = byId("flow-root");
    if (!root) return;
    for (const id of ["trace-list", "handoff-list", "routing-list", "priority-title", "priority-reason",
      "mode-label", "snapshot-time", "handoff-count", "routing-count", "trace-source-label", "handoffs-source", "routing-source"]) {
      byId(id)?.replaceChildren();
    }
    root.removeAttribute("data-mode");
  }
  for (const [key, selector] of Object.entries({theme: "[data-theme-toggle]", text: "[data-text-toggle]"})) {
    document.querySelector(selector)?.addEventListener("click", () => {
      const next = preferenceValues[key].find(value => value !== appearance(key));
      setAppearance(key, next);
      updateAppearance();
    });
  }
  document.querySelector("[data-reset-appearance]")?.addEventListener("click", () => {
    for (const key of Object.keys(preferenceKeys)) setAppearance(key, null);
    updateAppearance();
  });
  window.BoardFlow = {render, clear, appearance: applyPreferences};
})();
