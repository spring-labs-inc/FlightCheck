"use strict";

const byId = (id) => document.getElementById(id);
const setText = (id, value) => { byId(id).textContent = value; };
const verdicts = new Set(["APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS", "REVISE", "CHECKS_PASSED"]);
const taskPath = location.pathname;
const defaultSettingsURL = "settings/";
function settingsDestination(value) {
  if (value === undefined) return defaultSettingsURL;
  try {
    const url = new URL(value);
    if (url.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) && !url.username && !url.password && !url.search && !url.hash && /^\/project\/[^/]+\/settings\/$/.test(url.pathname)) return url.href;
  } catch (_) {}
  return null;
}
const timeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

function element(tag, content, className) {
  const node = document.createElement(tag);
  node.textContent = content;
  if (className) node.className = className;
  return node;
}

function link(label, url) {
  const destination = new URL(url);
  if (destination.protocol !== "https:" || destination.username || destination.password || destination.search) {
    throw new Error("Invalid work link");
  }
  const anchor = element("a", label);
  anchor.href = destination.href;
  anchor.rel = "noopener noreferrer";
  anchor.target = "_blank";
  return anchor;
}

function dateLabel(value) {
  const time = element("time", timeFormat.format(new Date(value)));
  time.dateTime = value;
  return time;
}

function activityTime(data) {
  return [data.observed_at, data.updated_at, data.created_at]
    .filter((value) => Number.isFinite(Date.parse(value)))
    .sort((left, right) => Date.parse(right) - Date.parse(left))[0];
}

let selectedObservation;
let observationPanels = [];
function observationRow(data, candidate, detail) {
  const row = element("li", "");
  const state = candidate === data.candidate && !data.stale ? data.state : "stale";
  row.dataset.state = state;
  const description = element("div", "");
  const name = element(data.url ? "button" : "span", data.name, data.url ? "gate-name observation-select" : "gate-name");
  const meta = element("span", detail ? `${detail} · ` : "", "gate-detail");
  const time = activityTime(data);
  if (time) meta.append(dateLabel(time));
  if (state === "stale") meta.append(` · Candidate ${data.candidate} · Was ${data.state}`);
  const marks = {running:"→", passed:"✓", failed:"×", interrupted:"!", unavailable:"!", stale:"!", cancelled:"×", skipped:"-", pending:"·"};
  const word = state.charAt(0).toUpperCase() + state.slice(1);
  const status = element("span", state === "running" ? `[ ${word} ]` : `${marks[state] ?? "!"} ${word}`, "gate-state");
  status.dataset.state = state;
  description.append(name, meta);
  if (data.url) {
    const key = JSON.stringify([data.kind, data.name, data.candidate, data.commit, data.attempt, data.url]);
    const panel = element("div", "", "observation-detail");
    name.type = "button";
    name.setAttribute("aria-label", `${data.name}, ${state}, show recorded details`);
    function show() {
      const selected = selectedObservation === key;
      name.setAttribute("aria-expanded", String(selected));
      panel.hidden = !selected;
      panel.replaceChildren();
      if (!selected) return;
      panel.append(element("p", `${data.name} · ${word}`), element("p", `Commit ${data.commit ?? "unknown"} · Candidate ${data.candidate}`));
      if (data.attempt) panel.append(element("p", `Attempt ${data.attempt}`));
      if (time) panel.append(element("p", `Observed ${time}`));
      try {
        const arrow = link(">", data.url);
        arrow.className = "work-link-open";
        arrow.setAttribute("aria-label", `Open ${data.name} CI run in a new tab`);
        panel.append(arrow);
      } catch { panel.append(element("p", "Destination unavailable.")); }
    }
    observationPanels.push({key, show});
    name.addEventListener("click", () => {
      selectedObservation = selectedObservation === key ? undefined : key;
      for (const panel of observationPanels) panel.show();
    });
    show();
    description.append(panel);
  }
  row.append(description, status);
  return row;
}

function fill(id, rows, render) {
  byId(`${id}-panel`).hidden = rows.length === 0;
  byId(id).replaceChildren(...rows.map(render));
}

function stageRow([name, state], updatedAt, displayName = name) {
  const marks = { completed: "✓", current: "[", skipped: "-", pending: "·" };
  const row = element("li", "");
  const mark = element("span", marks[state]);
  mark.setAttribute("aria-hidden", "true");
  row.dataset.state = state;
  row.dataset.stage = name;
  if (updatedAt) row.title = `Updated ${timeFormat.format(new Date(updatedAt))}`;
  if (state === "current") row.setAttribute("aria-current", "step");
  displayName = ({"Interactive UI Approval":"UI Approval", "Independent Code Review":"Code Review", "Skeptical Evidence Review":"Evidence Review"})[displayName] ?? displayName;
  const status = element("span", ` (${state})`, "visually-hidden");
  const description = element("span", "", "stage-description");
  description.append(element("span", displayName, "stage-name"));
  if (state === "current") {
    const closing = element("span", "]", "stage-closing-mark");
    closing.setAttribute("aria-hidden", "true");
    description.append(closing);
  }
  description.append(status);
  row.append(mark, description);
  return row;
}

let lastLinks;
let selectedWorkLink;
let issueStages;
function renderWorkLinkStage() {
  const flight = selectedWorkLink?.item.flight;
  const record = flight && Object.hasOwn(issueStages, flight) ? issueStages[flight] : undefined;
  byId("work-link-stage").hidden = !record;
  if (record) {
    const label = record.shared ? "Shared flight stage" : "Workflow stage";
    const value = `${label} · ${record.stage}`;
    if (byId("work-link-stage").textContent !== value) setText("work-link-stage", value);
  }
}

function workState(item, data) {
  const status = item.work_status;
  if (status) {
    if (status.candidate !== data.candidate || status.stale) return undefined;
    if (status.state === "active" && status.basis === "started") return "active";
    if (status.state === "completed" && (item.kind === "pr" ? status.basis === "merged" : status.basis === "accepted")) return "completed";
    return undefined;
  }
  const metadata = item.metadata;
  if (item.kind === "pr" && metadata?.ready && metadata.candidate === data.candidate && metadata.provider_state === "merged") return "completed";
  if (item.kind === "issue" && item.flight === data.task && Object.values(data.stages ?? {}).includes("current")) return "active";
  return undefined;
}

function workReference(item) {
  const label = item.label.replace(/^(?:epic|issue|pr)\s+(?=#)/i, "");
  if (item.kind === "epic") return label;
  try {
    const destination = new URL(item.url);
    const identity = destination.pathname.match(/^\/[^/]+\/[^/]+\/(issues|pull)\/([1-9][0-9]*)\/?$/);
    if (destination.protocol === "https:" && destination.hostname === "github.com"
        && !destination.port && !destination.username && !destination.password && !destination.search
        && identity && (item.kind === "pr") === (identity[1] === "pull")) return `#${identity[2]}`;
  } catch { /* Legacy links may not expose a known destination identity. */ }
  return label.match(/#[1-9][0-9]*\b/)?.[0] ?? "#?";
}

function renderWorkLinks(links, stages, data) {
  issueStages = stages;
  const visible = links.map(item => ({...item, displayState:workState(item, data)})).filter(item => item.displayState);
  const signature = JSON.stringify(visible);
  if (signature === lastLinks) { renderWorkLinkStage(); return; }
  const labels = {epic:"Epic", issue:"Issue", pr:"PR"};
  const choices = [];
  const detail = byId("work-link-detail");
  const focusKey = selectedWorkLink && selectedWorkLink.button === document.activeElement ? selectedWorkLink.key : undefined;
  function showSelection() {
    const selected = choices.find(choice => choice.key === selectedWorkLink?.key);
    selectedWorkLink = selected;
    for (const choice of choices) choice.button.setAttribute("aria-expanded", String(choice === selected));
    detail.hidden = !selected;
    byId("work-link-destination").replaceChildren();
    if (!selected) { setText("work-link-title", ""); setText("work-link-description", ""); byId("work-link-stage").hidden = true; return; }
    const {item} = selected;
    const title = item.title || item.label;
    setText("work-link-title", title);
    const metadata = item.metadata;
    let description = item.description || "Details not loaded.";
    if (metadata?.state === "empty") description = "No description published.";
    else if (metadata?.state === "stale") description = `Last known details · ${metadata.reason || "Refresh is due."}${item.description ? ` ${item.description}` : ""}`;
    else if (metadata && metadata.state !== "ready") description = metadata.reason || "Details unavailable.";
    setText("work-link-description", description);
    renderWorkLinkStage();
    try {
      const arrow = link(">", item.url);
      arrow.className = "work-link-open";
      arrow.setAttribute("aria-label", `Open ${labels[item.kind]} ${item.label} in a new tab`);
      byId("work-link-destination").append(arrow);
    } catch { byId("work-link-destination").append(element("span", "Destination unavailable.")); }
  }
  byId("links").replaceChildren();
  for (const kind of ["epic", "issue", "pr"]) {
    const items = visible.filter(item => item.kind === kind);
    if (!items.length) continue;
    const row = element("li", "", kind === "epic" ? "work-link-group work-link-epic" : "work-link-group");
    row.append(element("span", labels[kind], "work-link-group-label"));
    items.forEach((item, index) => {
      if (index) row.append(", ");
      const entry = element("span", "", kind === "epic" ? "work-link-item work-link-item--epic" : "work-link-item");
      entry.dataset.state = item.displayState;
      const active = item.displayState === "active";
      entry.append(element("span", active ? "[" : "✓", "work-link-mark"));
      const reference = workReference(item);
      const fullTitle = item.title || item.label;
      const shortTitle = item.title && item.title.length > 48 ? `${item.title.slice(0, 48).replace(/\s+\S*$/, "").replace(/[,:;]$/, "")} …` : item.title;
      const text = kind === "epic" && shortTitle ? `${reference} ${shortTitle}` : reference;
      const button = element("button", text, "work-link-select");
      button.type = "button";
      button.title = fullTitle;
      button.setAttribute("aria-controls", "work-link-detail");
      button.setAttribute("aria-label", `${labels[kind]} ${reference}${fullTitle !== reference ? " " + fullTitle : ""}, ${item.displayState}`);
      const choice = {key:`${kind}:${item.url}`, item, button};
      button.addEventListener("click", () => { selectedWorkLink = selectedWorkLink?.key === choice.key ? undefined : choice; showSelection(); });
      choices.push(choice); entry.append(button);
      if (active) entry.append(element("span", "]", "work-link-mark"));
      row.append(entry, " ");
    });
    byId("links").append(row);
  }
  byId("links-panel").hidden = !visible.length;
  if (byId("link-count")) setText("link-count", `${visible.length} visible`);
  showSelection();
  if (focusKey) choices.find(choice => choice.key === focusKey)?.button.focus?.();
  lastLinks = signature;
}

let lastDetails;
function renderDetails(data) {
  const { candidate, stages = {}, links = [], checks = [], ci = [], history = [] } = data;
  const stageEntries = Object.entries(stages);
  renderWorkLinks(links, data.issue_stages ?? {}, data);
  const policy = data.review_policy;
  if (byId("review-policy")) {
    byId("review-policy").hidden = !policy;
    if (policy) setText("review-policy", `CODE review ${policy.code_review ? "on" : "off"} · Detailed evidence collection ${policy.detailed_evidence ? "on" : "off"} · EVIDENCE review ${policy.evidence_review ? "on" : "off"}`);
  }
  const fingerprint = JSON.stringify([candidate, stageEntries, data.stage_updated_at, checks, ci, history]);
  if (fingerprint !== lastDetails) {
    fill("stages", stageEntries, (entry) => stageRow(entry, data.stage_updated_at?.[entry[0]], data.stage_labels?.[entry[0]] ?? entry[0]));
    byId("evidence").hidden = !checks.length && !ci.length;
    observationPanels = [];
    fill("checks", checks.filter(check => check.state !== "pending"), (check) => observationRow(check, candidate,
      Object.entries(check.counts).map(([label, count]) => `${count} ${label}`).join(" · ")));
    fill("ci", ci, (run) => observationRow(run, candidate,
      [run.kind === "pr" ? "PR" : "Post-merge", run.attempt && `Attempt ${run.attempt}`, run.commit.slice(0, 12)]
        .filter(Boolean).join(" · ")));
    if (!observationPanels.some(panel => panel.key === selectedObservation)) selectedObservation = undefined;
    fill("history", history, (event) => {
      const row = element("li", "");
      const description = element("div", "");
      const meta = element("span", ` · ${event.kind} · Candidate ${event.candidate.slice(0, 12)}`, "gate-detail");
      meta.prepend(dateLabel(event.observed_at));
      meta.title = event.candidate;
      description.append(element("span", event.summary, "gate-name"), meta);
      row.append(description);
      return row;
    });
    setText("history-count", String(history.length));
    lastDetails = fingerprint;
  }
  byId("task-details").hidden = ![stageEntries, links, checks, ci, history].some((rows) => rows.length);
}

function identityValue(id, value, label, shown = value) {
  const button = byId(id);
  if (button.dataset.copyValue !== (value || "") && activeCopyField === id) { ++copyNoticeRevision; byId("copy-feedback-layer").replaceChildren(); setText("identity-copy-live", ""); activeCopyField = null; }
  button.textContent = shown || "Unavailable";
  button.dataset.copyValue = value || "";
  button.dataset.copyLabel = label;
  button.disabled = !value;
  button.title = value ? `Copy full ${label.toLowerCase()}: ${value}` : `${label} unavailable`;
  button.setAttribute("aria-label", button.title);
}
let copyNoticeRevision = 0;
let activeCopyField;
function copyNotice(text, button, event, revision) {
  if (revision !== copyNoticeRevision) return;
  activeCopyField = button.id;
  const toast = element("span", text, "identity-copy-toast");
  const layer = byId("copy-feedback-layer");
  layer.replaceChildren(toast);
  const control = button.getBoundingClientRect?.() || {left:8, bottom:8};
  const pointer = event.detail > 0 && Number.isFinite(event.clientX) && Number.isFinite(event.clientY);
  const box = toast.getBoundingClientRect?.() || {width:180, height:28};
  const width = window.innerWidth || 1024, height = window.innerHeight || 768;
  const right = pointer ? event.clientX + 25 : control.left;
  const horizontal = pointer && right + box.width > width - 8 ? event.clientX - box.width - 25 : right;
  const left = Math.max(8, Math.min(horizontal, width - box.width - 8));
  const top = Math.max(8, Math.min(pointer ? event.clientY : control.bottom + 6, height - box.height - 8));
  toast.style.left = `${left}px`;
  toast.style.top = `${top}px`;
  setText("identity-copy-live", text);
  setTimeout(() => { if (revision === copyNoticeRevision) toast.dataset.fading = "true"; }, 2000);
  setTimeout(() => { if (revision === copyNoticeRevision) { layer.replaceChildren(); setText("identity-copy-live", ""); activeCopyField = null; } }, 2200);
}
for (const id of ["candidate", "checkout-name", "branch-name", "execution-path"]) {
  byId(id).addEventListener("click", async (event = {}) => {
    const button = byId(id), value = button.dataset.copyValue;
    if (!value) return;
    const revision = ++copyNoticeRevision;
    activeCopyField = id;
    byId("copy-feedback-layer").replaceChildren();
    setText("identity-copy-live", "");
    if (!globalThis.navigator?.clipboard?.writeText) {
      copyNotice("clipboard unavailable", button, event, revision);
      return;
    }
    try {
      await globalThis.navigator.clipboard.writeText(value);
      if (button.dataset.copyValue !== value) return;
      copyNotice("Copied", button, event, revision);
    } catch (_) {
      if (button.dataset.copyValue === value) copyNotice("could not copy", button, event, revision);
    }
  });
}

function renderExecution(data, lastKnown = false) {
  const identity = data.execution;
  byId("checkout-line").hidden = false;
  const usable = identity && identity.candidate === data.candidate && ["verified", "unverified"].includes(identity.state);
  if (!usable) {
    setText("checkout-label", "Worktree");
    identityValue("checkout-name", "", "Worktree", "Identity unavailable");
    identityValue("branch-name", "", "Branch");
    identityValue("execution-path", "", "Checkout path");
    byId("branch-line").hidden = true;
    byId("checkout-path-line").hidden = true;
    byId("identity-context").hidden = true;
    return;
  }
  const path = identity.path || "";
  const suffix = path.split("/").filter(Boolean).slice(-2).join("/");
  setText("checkout-label", "Worktree");
  identityValue("checkout-name", suffix, "Worktree name");
  byId("branch-line").hidden = false;
  identityValue("branch-name", identity.branch || identity.commit || "", identity.branch ? "Branch" : "Detached commit", identity.branch || `Detached HEAD · ${identity.commit?.slice(0, 12) || "unknown"}`);
  byId("checkout-path-line").hidden = !path;
  identityValue("execution-path", path, "Checkout path");
  const state = identity.historical ? "Historical checkout" : lastKnown || identity.state !== "verified" ? "Last recorded identity" : "";
  byId("identity-context").hidden = !state;
  setText("identity-context", state);
}

const appearanceTokens = ["canvas", "panel", "raised", "ink", "muted", "cyan", "warn", "good",
  "attention", "failed", "selection", "frame", "line"];
let lastAppearance;

function renderAppearance(appearance) {
  // An absent projection can mean the committed Settings read is unavailable.
  // Null is an observed built-in Default, including system palette loss.
  if (appearance === undefined) return;
  const colors = appearance?.colors;
  if (appearance !== null && (!["dark", "light"].includes(appearance?.mode)
      || !appearanceTokens.every(token => /^#[0-9a-f]{6}$/i.test(colors?.[token])))) return;
  const signature = appearance === null ? "default" : JSON.stringify([appearance.mode, ...appearanceTokens.map(token => colors[token])]);
  if (signature === lastAppearance) return;
  const root = document.documentElement;
  for (const token of appearanceTokens) {
    if (colors) root.style.setProperty("--" + token, colors[token]);
    else root.style.removeProperty("--" + token);
  }
  for (const token of ["--theme-hero-tint", "--theme-hero-glow"]) {
    if (colors) root.style.setProperty(token, "transparent");
    else root.style.removeProperty(token);
  }
  root.style.colorScheme = appearance?.mode ?? "dark";
  const initial = byId("initial-appearance");
  if (initial) initial.disabled = true;
  lastAppearance = signature;
}

const pollInterval = 5000;
const requestDeadline = 4500;
const staleAfter = 30;
let lastSnapshot;
let receivedAt;
let connectionState = "Unknown";
let updateState = "Unknown";
let receiptMessage = "";
let hadTransportFailure = false;
let refreshTimer;
let refreshing = false;
let wakePending = false;
let observationGap = false;
let freshnessNotice = "Update freshness unknown";
let workLinksNotice = "";
let progressLabel = "Last progress unknown";

function freshness(data) {
  const value = data.freshness;
  const ages = [value?.activity_age_seconds, value?.publication_age_seconds, value?.heartbeat_age_seconds];
  const timestamps = [value?.activity_at, value?.published_at, value?.publisher_heartbeat_at, value?.owner_expires_at];
  // Ages come from the worker's clock. Never compare its timestamps with the browser clock.
  if (!value || !Number.isInteger(value.revision) || value.revision < 1
      || !timestamps.every((time) => typeof time === "string" && Number.isFinite(Date.parse(time)))
      || !ages.every((age) => typeof age === "number" && Number.isFinite(age) && age >= 0)
      || typeof value.owner_remaining_seconds !== "number" || !Number.isFinite(value.owner_remaining_seconds)
      || !["active", "closed", "expired", "stale"].includes(value.state)) {
    return { current: false, closed: false, unknown: true };
  }
  const elapsed = Math.max(0, (performance.now() - receivedAt) / 1000);
  const heartbeatAge = value.heartbeat_age_seconds + elapsed;
  const closed = value.state === "closed";
  const leaseExpired = !closed && (value.state === "expired" || value.owner_remaining_seconds <= elapsed);
  const stale = !closed && (value.state === "stale" || heartbeatAge > staleAfter);
  return { current: !leaseExpired && !stale, closed };
}

function relativeAge(value) {
  const age = Math.max(0, value);
  const [unit, scale] = age >= 86400 ? ["d", 86400] : age >= 3600 ? ["h", 3600]
    : age >= 60 ? ["m", 60] : ["s", 1];
  return `${Math.floor(age / scale)}${unit}`;
}

function renderFreshness(data) {
  const status = freshness(data);
  const elapsed = Math.max(0, (performance.now() - receivedAt) / 1000);
  const value = data.freshness;
  const progressKnown = typeof value?.activity_age_seconds === "number"
    && Number.isFinite(value.activity_age_seconds) && value.activity_age_seconds >= 0
    && typeof value.activity_at === "string" && Number.isFinite(Date.parse(value.activity_at));
  progressLabel = progressKnown
    ? `Last progress ${relativeAge(value.activity_age_seconds + elapsed)} ago` : "Last progress unknown";
  renderFreshnessSummary();
  return status;
}

function renderFreshnessSummary() {
  setText("progress-summary", `${freshnessNotice ? freshnessNotice + " · " : ""}${progressLabel} · Details`);
  byId("status-diagnostics").dataset.attention = String(Boolean(freshnessNotice));
  if (byId("update-surface")) byId("update-surface").dataset.attention = String(Boolean(freshnessNotice));
}

function notice(value) {
  freshnessNotice = value;
  renderFreshnessSummary();
}

function renderUpdateDetails() {
  setText("connection-status", `Connection: ${connectionState} · Updates: ${updateState}`);
  const age = receivedAt === undefined ? "unknown" : performance.now() - receivedAt < 1000
    ? "just now" : `${relativeAge((performance.now() - receivedAt) / 1000)} ago`;
  setText("receipt-status", [`Last received: ${age}`, receiptMessage, workLinksNotice].filter(Boolean).join(" · "));
}

function unverified(updates = "Unknown", message = observationGap ? "Resuming after gap" : "") {
  if (byId("settings-link")) byId("settings-link").hidden = true;
  if (byId("settings-navigation")) byId("settings-navigation").hidden = true;
  setText("verdict", "Pending");
  byId("verdict").dataset.state = "pending";
  notice(lastSnapshot ? "Updates paused · Showing last known status" : "Update freshness unknown");
  updateState = updates;
  receiptMessage = message;
  if (lastSnapshot) { renderFreshness(lastSnapshot); renderExecution(lastSnapshot, true); }
  renderUpdateDetails();
}

async function refresh() {
  if (refreshing) { wakePending = true; return; }
  refreshing = true;
  clearTimeout(refreshTimer);
  const startedAt = performance.now();
  if (lastSnapshot && startedAt - receivedAt > pollInterval + requestDeadline) {
    observationGap = true;
    unverified();
  } else if (lastSnapshot && !freshness(lastSnapshot).current) {
    unverified();
  }
  let reachedServer = false;
  let timeout;
  let closed = false;
  const abort = new AbortController();
  try {
    const request = (async () => {
      const response = await fetch("status.json", { cache: "no-store", signal: abort.signal });
      reachedServer = true;
      if (!response.ok) throw new Error("Task snapshot is unavailable");
      return await response.json();
    })();
    // Bound both headers and body decoding even when a transport fails to settle on abort.
    const deadline = new Promise((resolve, reject) => {
      timeout = setTimeout(() => { abort.abort(); reject(new Error("Snapshot deadline exceeded")); }, requestDeadline);
    });
    const data = await Promise.race([request, deadline]);
    if (document.visibilityState === "hidden") return;
    if (data?.snapshot !== "live" || `/task/${data.task}/` !== taskPath
        || ![data.title, data.summary, data.candidate].every((value) => typeof value === "string")
        || !Number.isInteger(data.publicationPort) || data.publicationPort < 1 || data.publicationPort > 65535) {
      throw new Error("Invalid task snapshot");
    }
    if (Number.isInteger(lastSnapshot?.freshness?.revision)
        && Number.isInteger(data.freshness?.revision)
        && data.freshness.revision < lastSnapshot.freshness.revision) {
      throw new Error("Snapshot revision moved backwards");
    }
    receivedAt = performance.now();
    lastSnapshot = data;
    renderAppearance(data.card_appearance);
    const status = renderFreshness(data);
    closed = status.closed;
    const current = status.current && data.candidate && data.candidate === data.verdict_candidate && verdicts.has(data.verdict);
    setText("title", data.title);
    setText("summary", data.summary);
    identityValue("candidate", data.candidate, "Candidate", data.candidate.slice(0, 12) || "Pending");
    renderExecution(data, !status.current);
    const noEvidenceReview = data.review_policy?.evidence_review === false;
    if (byId("verdict-label")) setText("verdict-label", noEvidenceReview ? "Recorded disposition" : "Recorded verdict");
    const permitted = current && (noEvidenceReview ? data.verdict === "CHECKS_PASSED" : data.verdict !== "CHECKS_PASSED");
    setText("verdict", permitted ? (data.verdict === "CHECKS_PASSED" ? "Checks passed · EVIDENCE review skipped" : data.verdict) : "Pending");
    byId("verdict").dataset.state = permitted ? "recorded" : "pending";
    renderDetails(data);
    workLinksNotice = typeof data.work_links_notice === "string" ? data.work_links_notice : "";
    const settingsURL = settingsDestination(data.browser_settings_url);
    const settingsVisible = data.browser_settings_enabled !== false && Boolean(settingsURL);
    if (byId("settings-link")) {byId("settings-link").hidden = !settingsVisible; if (settingsVisible) byId("settings-link").href = settingsURL;}
    if (byId("settings-navigation")) byId("settings-navigation").hidden = !settingsVisible;
    const reconnected = hadTransportFailure;
    connectionState = "Connected";
    updateState = status.closed ? "Closed" : status.unknown ? "Unknown" : status.current ? "Live" : "Paused";
    receiptMessage = reconnected ? "Reconnected after gap" : observationGap ? "Resumed after gap" : "";
    hadTransportFailure = false;
    renderUpdateDetails();
    notice(status.current ? "" : status.unknown ? "Update freshness unknown" : "Updates paused · Showing last known status");
    observationGap = false;
  } catch {
    connectionState = reachedServer ? "Connected" : "Disconnected";
    if (!reachedServer && receivedAt !== undefined) hadTransportFailure = true;
    unverified(reachedServer ? "Unavailable" : "Unknown", "");
  } finally {
    clearTimeout(timeout);
    refreshing = false;
    if (document.visibilityState === "hidden") {
      wakePending = false;
    } else if (wakePending) {
      wakePending = false;
      refreshTimer = setTimeout(refresh, 0);
    } else if (!closed) {
      refreshTimer = setTimeout(refresh, Math.max(0, pollInterval - (performance.now() - startedAt)));
    }
  }
}

function wake() {
  observationGap = receivedAt !== undefined;
  unverified();
  clearTimeout(refreshTimer);
  if (document.visibilityState !== "hidden") refresh();
}

document.addEventListener("visibilitychange", wake);
window.addEventListener("online", wake);
window.addEventListener("pageshow", wake);
refresh();
