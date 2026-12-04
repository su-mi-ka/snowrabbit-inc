// The public preview is an offline snapshot of a fictional release workflow.
// No data from a connected board is needed to render or photograph it.
window.FlowData = (() => {
  function sample(lang) {
    const label = (en, ja) => lang === "ja" ? ja : en;
    const stamp = minute => "2026-03-12T09:" + minute + ":00Z";
    const profiles = globalThis.FlowConfig.sampleAgents;
    function agent(id, status, statusLabel, activity) {
      const profile = profiles[id] || {};
      const name = typeof profile.name === "string" ? profile.name : profile.name?.[lang] || profile.name?.en;
      return {id, name: name || id, avatarUrl: profile.icon, status, statusLabel, activity};
    }
    const working = label("Working", "作業中");
    const lead = agent("coord", "running", working, label("Preparing the release for approval", "公開の承認を依頼中"));
    const build = agent("build", "resting", label("Ready", "待機中"), label("Sent the build for review", "候補版をレビューに提出済み"));
    const review = agent("review", "running", working, label("Summarizing review findings", "レビュー結果を整理中"));
    const test = agent("verify", "running", working, label("Recording the test results", "テスト結果を記録中"));
    const delivered = label("Delivered", "受渡済み");
    return {
      at: stamp("42"),
      sources: {agents: "sample", handoffs: "sample", routing: "sample"},
      routingCounts: {urgent: 1, digest: 2, silent: 1},
      agents: [lead, build, review, test],
      handoffs: [
        {id: "packet-1", fromId: build.id, toId: review.id, from: build.name, to: review.name, subject: label("Release candidate", "リリース候補版"), state: delivered, time: stamp("32")},
        {id: "packet-2", fromId: review.id, toId: test.id, from: review.name, to: test.name, subject: label("Reviewed build", "レビュー済みの候補版"), state: delivered, time: stamp("37")},
        {id: "packet-3", fromId: test.id, toId: lead.id, from: test.name, to: lead.name, subject: label("Test report", "テスト結果"), state: delivered, time: stamp("41")}
      ],
      routing: [
        {id: "release", route: "urgent", subject: label("Approve public release", "公開リリースの承認"), reason: label("Publishing requires the owner's approval.", "外部公開には代表の承認が必要です。"), time: stamp("42")},
        {id: "tests", route: "digest", subject: label("Verification passed", "検証が完了"), reason: label("Routine results go in the next digest.", "通常の検査結果は次の定時報告にまとめます。"), time: stamp("41")},
        {id: "review", route: "digest", subject: label("Review completed", "レビュー完了"), reason: label("Completed reviews are grouped with the release summary.", "完了したレビューはリリース報告にまとめます。"), time: stamp("37")},
        {id: "receipt", route: "silent", subject: label("Build receipt", "候補版の受領通知"), reason: label("Delivery receipts stay in the team log.", "受領確認はチームの記録に残します。"), time: stamp("32")}
      ]
    };
  }

  async function readJson(path, signal) {
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, {once: true});
    const deadline = setTimeout(abort, 25000);
    try {
      const response = await fetch(path, {signal: controller.signal, credentials: "same-origin", cache: "no-store"});
      if (!response.ok) {
        const error = new Error("HTTP " + response.status);
        error.status = response.status;
        throw error;
      }
      return await response.json();
    } finally {
      clearTimeout(deadline);
      signal?.removeEventListener("abort", abort);
    }
  }

  // Preview uses the regular board cards and navigation with a local, read-only roster.
  function sampleOverview(snapshot, lang) {
    const config = globalThis.FlowConfig;
    const name = config.name || {};
    const brand = {
      name: typeof name === "string" ? name : name.ja || name.en || "Snowrabbit.inc",
      nameEn: typeof name === "string" ? name : name.en || name.ja || "Snowrabbit.inc"
    };
    const nodes = snapshot.agents.map(agent => ({
      id: agent.id, title: agent.name, kind: "agent", level: agent.id === "coord" ? 1 : 2,
      reportsTo: agent.id === "coord" ? null : "coord", role: "",
      roleLabel: agent.role || "", duty: agent.activity
    }));
    const cards = snapshot.agents.map((agent, index) => ({
      id: agent.id, shortId: agent.id, orgId: agent.id, org: nodes[index],
      name: agent.name, named: true, isCurrent: true, seatCount: 1,
      statusKind: agent.status, statusLabel: agent.statusLabel, avatarUrl: agent.avatarUrl,
      initial: Array.from(agent.name)[0], activity: {preview: agent.activity},
      actionsDisabled: true, canArchive: false, sendBehaviors: [], updatedAt: snapshot.at
    }));
    return {
      ok: true, brand, roster: {agents: cards, harness: []}, orgChart: {nodes},
      seats: Object.fromEntries(cards.map(card => [card.orgId, {count: 1, agentIds: [card.id]}])),
      reports: {unread: 0, latest: []}, actionNeeded: [], workbench: {}, queues: [],
      decisions: {open: [], resolved: []}, connection: {mode: "sample"}
    };
  }

  function previewsHidden() {
    try { return localStorage.getItem("orgboard.redactPreviews") === "1"; }
    catch { return true; }
  }

  function rosterSnapshot(roster, lang) {
    const groups = new Map();
    const statusPriority = card => [Number(!card.placeholder), Number(!!card.isCurrent), Number(card.statusKind === "running"), Date.parse(card.updatedAt) || 0];
    function preferred(card, previous) {
      const a = statusPriority(card);
      const b = statusPriority(previous);
      for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] > b[i];
      return false;
    }
    for (const card of [...roster.harness, ...roster.agents]) {
      if (!card?.id || card.org?.kind === "human" || card.statusKind === "human") continue;
      const key = card.named && card.orgId ? "org:" + card.orgId : "seat:" + card.id;
      if (!groups.has(key) || preferred(card, groups.get(key))) groups.set(key, card);
    }
    const strings = typeof I18N === "undefined" ? {} : I18N[lang] || {};
    const hidden = previewsHidden();
    return [...groups.values()].map(card => ({
      id: card.id,
      name: card.displayName || card.org?.title || card.name || card.shortId || card.id,
      avatarUrl: card.avatarUrl,
      initial: card.initial,
      role: strings["role_" + card.org?.role] || card.org?.roleLabel || card.modelLabel || card.provider || "",
      status: card.statusKind || "unknown",
      statusLabel: strings["status_" + card.statusKind] || card.statusLabel || strings.status_unknown || "",
      activity: hidden ? "" : (typeof card.activity === "string" ? card.activity : card.activity?.preview || card.activity?.text || "")
    }));
  }

  function agentRows(people, roster, lang, hidden) {
    const bySeat = new Map();
    const byPerson = new Map();
    for (const card of [...(roster?.harness || []), ...(roster?.agents || [])]) {
      if (!card?.id) continue;
      bySeat.set(card.id, card);
      const person = card.orgId || card.org?.id;
      if (person && card.avatarUrl) byPerson.set(person, card);
    }
    const strings = I18N[lang] || {};
    return people.filter(person => person?.id && person.kind !== "human").map(person => {
      const seat = person.seat;
      const card = bySeat.get(seat?.id) || byPerson.get(person.id);
      const status = seat ? seat.statusKind || "unknown" : "missing";
      const role = strings["role_" + person.role] || person.roleLabel || person.vessel || "";
      return {
        id: person.id, name: person.title || person.id, avatarUrl: card?.avatarUrl, initial: card?.initial,
        role: person.duty || role,
        activity: hidden ? "" : (person.lastReply?.text || person.lastMessage?.text || ""),
        status, statusLabel: seat ? (strings["status_" + status] || seat.statusLabel || strings.status_unknown)
          : (lang === "ja" ? "席なし" : "No active seat")
      };
    });
  }

  function handoffRows(items, lang, hidden) {
    const states = {"届いた": "Delivered", "置いた": "In inbox", "届かなかった": "Undelivered",
      "送らなかった": "Not sent", "断った": "Refused"};
    return items.filter(item => item && typeof item === "object").map(item => {
      const state = item["結果"] || item["種"] || "";
      const body = String(item["文面"] || "").replace(/\s+/g, " ").trim();
      const preview = body.length > 160 ? body.slice(0, 159) + "…" : body;
      return {
        id: item["鍵"], time: item["時刻"],
        fromId: item["差出人"], from: item["差出人の名"] || item["差出人"],
        toId: item["宛先"], to: item["宛先の名"] || item["宛先"],
        subject: hidden ? (lang === "ja" ? "本文は非表示" : "Message hidden") : preview,
        state: lang === "en" ? states[state] || state : state, reason: item["理由"] || ""
      };
    });
  }

  function decisionRows(records, route, lang, hidden) {
    return records.filter(item => item && typeof item === "object").map(item => ({
      id: item.id, time: item.at, route,
      subject: hidden ? (lang === "ja" ? "件名は非表示" : "Subject hidden") : item.title,
      reason: item.reason, ruleId: item.ruleId
    }));
  }

  async function load(lang, boardOverview, signal) {
    const results = await Promise.allSettled([
      readJson("/api/roster", signal), readJson("/api/directbox?limit=50", signal),
      readJson("/api/escalations?limit=100", signal), boardOverview === undefined ? readJson("/api/overview", signal) : boardOverview
    ]);
    if (signal?.aborted) throw new DOMException("Board view changed", "AbortError");
    for (const result of results) {
      if (result.status === "rejected" && [401, 403].includes(result.reason?.status)) throw result.reason;
    }
    const [people, box, feed, overview] = results.map(result => result.value);
    const snapshot = {
      at: new Date().toISOString(), brand: overview?.brand,
      sources: {agents: "unavailable", handoffs: "unavailable", routing: "unavailable"},
      sourceErrors: {}, agents: [], handoffs: [], routing: [], routingCounts: null
    };
    const hidden = previewsHidden();
    if (people?.ok && Array.isArray(people.people)) {
      snapshot.agents = agentRows(people.people, overview?.roster, lang, hidden);
      snapshot.sources.agents = "live";
    } else if (results[0].reason?.status === 404 && overview?.ok &&
        Array.isArray(overview.roster?.agents) && Array.isArray(overview.roster?.harness)) {
      // Older boards still provide a roster. Their ledger and routing are unavailable.
      snapshot.agents = rosterSnapshot(overview.roster, lang);
      snapshot.sources.agents = "live";
    }
    if (box?.ok && Array.isArray(box.items)) {
      snapshot.handoffs = handoffRows(box.items, lang, hidden);
      snapshot.sources.handoffs = "live";
    }
    if (feed?.ok && Array.isArray(feed.urgent) && Array.isArray(feed.batch)) {
      snapshot.routing = [...decisionRows(feed.urgent, "urgent", lang, hidden),
        ...decisionRows(feed.batch, "digest", lang, hidden)];
      snapshot.routingCounts = {urgent: feed.counts?.urgent, digest: feed.counts?.batch, silent: feed.counts?.drop};
      snapshot.sources.routing = "live";
    }
    for (const [index, key] of ["agents", "handoffs", "routing"].entries()) {
      if (snapshot.sources[key] === "unavailable" && results[index].reason?.status !== 404) {
        snapshot.sourceErrors[key] = "network";
      }
    }
    return snapshot;
  }

  return {sample, sampleOverview, load};
})();
