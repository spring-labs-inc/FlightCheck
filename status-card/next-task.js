"use strict";

const byId = id => document.getElementById(id);
const card = byId("card");
const flight = document.documentElement.dataset.flight;
const route = document.documentElement.dataset.route;
const protocol = "flightcheck-next-card-v1";
const producerLeaseSeconds = 30;
const stages = {
  PLAN: "Plan", UI_APPROVAL: "UI Approval", IMPLEMENT: "Implement", CHEAP_TESTS: "Cheap Tests",
  EARLY_CODE: "Code Review", AUTHORITATIVE_GATES: "Authoritative Gates", EVIDENCE_REVIEW: "Evidence Review",
  FINAL_VERDICT: "Final Verdict", PR_MERGE: "PR & Merge"
};
const states = {current: "Current", updating: "Updating", degraded: "Degraded", paused: "Paused", disconnected: "Disconnected"};
const outcomes = {PENDING: "Pending", RUNNING: "Running", PASSED: "Passed", FAILED: "Failed", INTERRUPTED: "Interrupted", UNAVAILABLE: "Unavailable"};
const verdicts = new Set([null, "APPROVE", "APPROVE_WITH_OBSERVATIONS", "CHECKS_PASSED"]);
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
const commit = /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/;
const dateFormat = new Intl.DateTimeFormat(undefined, {month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit", timeZoneName: "short"});
const dateLabel = time => dateFormat.format(new Date(time * 1000));
const short = id => id.slice(0, 8);
const text = (id, value) => { if (byId(id).textContent !== value) byId(id).textContent = value; };
function node(tag, value, className) {
  const item = document.createElement(tag);
  if (value !== undefined) item.textContent = value;
  if (className) item.className = className;
  return item;
}
function expect(condition, message) { if (!condition) throw new Error(message); }
function timeValue(value) { return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 8.64e12; }
function revision(value) { return Number.isSafeInteger(value) && value > 0; }
function issueValid(issue) {
  if (issue === null) return true;
  if (!issue || !revision(issue.number) || typeof issue.url !== "string") return false;
  try {
    const url = new URL(issue.url);
    const parts = url.pathname.split("/");
    return url.origin === "https://github.com" && !url.username && !url.password && !url.search && !url.hash &&
      parts.length === 5 && parts[1] && parts[2] && parts[3] === "issues" && parts[4] === String(issue.number);
  } catch (_) { return false; }
}
function validateData(data) {
  expect(data && data.flight_id === flight && typeof data.title === "string" && typeof data.scope === "string", "Wrong flight or missing task identity");
  expect(revision(data.state_revision) && Number.isSafeInteger(data.work_revision) && data.work_revision >= 0 &&
    Object.hasOwn(stages, data.stage) && ["essential", "standard", "high-assurance"].includes(data.policy), "Invalid workflow identity");
  expect(Array.isArray(data.stages) && data.stages.length === Object.keys(stages).length && data.stages.every((item, i) =>
    item.id === Object.keys(stages)[i] && ["pending", "current", "complete", "skipped"].includes(item.state) &&
    (item.reason === undefined || typeof item.reason === "string")), "Invalid workflow stages");
  expect(data.stages.filter(item => item.state === "current").map(item => item.id).join() === data.stage, "Inconsistent governing stage");
  expect(Array.isArray(data.checks) && data.checks.length && data.checks.every(item => typeof item.id === "string" &&
    ["CHEAP_TESTS", "AUTHORITATIVE_GATES"].includes(item.stage) && Object.hasOwn(outcomes, item.outcome)) &&
    new Set(data.checks.map(item => item.id)).size === data.checks.length, "Invalid check results");
  expect(data.checkout && ["name", "branch", "path"].every(key => typeof data.checkout[key] === "string") &&
    commit.test(data.checkout.commit) && typeof data.checkout.clean === "boolean", "Invalid checkout information");
  expect(data.candidate === null || (data.candidate && commit.test(data.candidate.commit) && data.candidate.work_revision === data.work_revision &&
    data.checkout.clean && data.candidate.commit === data.checkout.commit), "Invalid candidate");
  const passed = data.candidate !== null && data.checks.length > 0 && data.checks.every(check => check.outcome === "PASSED");
  expect([data.early_judgment, data.final_judgment].every(judgment => judgment === null || ["APPROVE", "APPROVE_WITH_OBSERVATIONS", "REVISE"].includes(judgment)) &&
    (data.candidate !== null || (data.checks.every(check => check.outcome === "PENDING") && data.early_judgment === null && data.final_judgment === null)), "Invalid judgment attribution");
  expect(data.qualification === (passed ? "CHECKS_PASSED" : "PENDING") && verdicts.has(data.result), "Invalid qualification");
  expect(data.result === null || (passed && data.stage === "PR_MERGE" && (data.result === data.final_judgment ||
    (data.policy === "essential" && data.result === "CHECKS_PASSED" && data.final_judgment === null))), "Verdict lacks current qualification");
  expect(data.context && issueValid(data.context.issue) && issueValid(data.context.parent_issue) &&
    (data.context.parent_flight_id === null || (uuid.test(data.context.parent_flight_id) && data.context.parent_flight_id !== flight)), "Invalid flight association");
  const prior = data.historical;
  expect(prior === null || (prior && prior.candidate && commit.test(prior.candidate.commit) && verdicts.has(prior.result) &&
    typeof prior.ended_at === "string" && Number.isFinite(Date.parse(prior.ended_at)) && prior.checks && typeof prior.checks === "object" &&
    Object.values(prior.checks).every(value => Object.hasOwn(outcomes, value))), "Invalid historical observation");
}
function validateResponse(response) {
  expect(response && response.protocol === protocol && response.route_id === route && response.flight_id === flight, "Incompatible or wrong-flight response");
  expect(revision(response.publication_revision) && [response.published_at, response.activity_at, response.producer_expires_at, response.server_time].every(timeValue) &&
    response.activity_at <= response.published_at && response.producer_expires_at === response.published_at + producerLeaseSeconds &&
    ["current", "updating", "degraded", "paused"].includes(response.state), "Invalid publication envelope");
  const current = response.state === "current";
  expect(current ? response.current && response.last_coherent === null : response.current === null && response.last_coherent, "Invalid current/historical attribution");
  expect(!current || (response.server_time >= response.published_at && response.server_time < response.producer_expires_at), "Invalid current producer observation");
  if (response.source_observation !== undefined) {
    expect(["full", "metadata", "association-only", "unavailable"].includes(response.source_observation) &&
      (response.source_verified_at === null || timeValue(response.source_verified_at)) &&
      (!current || (["full", "metadata"].includes(response.source_observation) &&
        timeValue(response.source_verified_at) && response.source_verified_at <= response.server_time)), "Invalid source verification observation");
  }
  const data = response.current || response.last_coherent;
  validateData(data);
  expect(response.warning === null || typeof response.warning === "string", "Invalid diagnostic");
  expect(Array.isArray(response.related) && response.related.every(child => uuid.test(child.flight_id) && child.flight_id !== flight &&
    typeof child.title === "string" && Object.hasOwn(stages, child.stage) && ["current", "updating", "degraded", "paused"].includes(child.state) &&
    revision(child.publication_revision) && [child.published_at, child.activity_at, child.producer_expires_at, child.server_time].every(timeValue) &&
    child.activity_at <= child.published_at && child.producer_expires_at === child.published_at + producerLeaseSeconds &&
    (child.state !== "current" || (child.server_time >= child.published_at && child.server_time < child.producer_expires_at))), "Invalid helper attribution");
  expect(new Set(response.related.map(child => child.flight_id)).size === response.related.length, "Duplicate helper identity");
  return data;
}

let observation = null;
let data = null;
let deadline = 0;
let receipt = null;
let receiptMonotonic = null;
let serverTimeAtReceipt = null;
let failure = null;
let renderSignature = "";
let renderTimer = null;
const children = new Map();
const leaseDeadline = (view, sentAt) => sentAt + Math.max(0, (view.producer_expires_at - view.server_time) * 1000);

function receive(response, sentAt) {
  const next = validateResponse(response);
  if (observation) {
    expect(response.publication_revision >= observation.publication_revision && next.state_revision >= data.state_revision &&
      next.work_revision >= data.work_revision && response.published_at >= observation.published_at &&
      response.activity_at >= observation.activity_at, "Out-of-order publication");
    if (response.publication_revision === observation.publication_revision) {
      expect(JSON.stringify(next) === JSON.stringify(data) && response.published_at === observation.published_at &&
        response.producer_expires_at === observation.producer_expires_at && response.activity_at === observation.activity_at, "Changed facts at the same publication revision");
    }
  }
  const newDeadline = leaseDeadline(response, sentAt);
  deadline = observation && response.publication_revision === observation.publication_revision ? Math.min(deadline, newDeadline) : newDeadline;
  for (const child of response.related) {
    const old = children.get(child.flight_id);
    const same = old && old.value.publication_revision === child.publication_revision;
    if (old && (child.publication_revision < old.value.publication_revision || child.published_at < old.value.published_at ||
      child.activity_at < old.value.activity_at || (same && (child.stage !== old.value.stage || child.title !== old.value.title ||
      child.published_at !== old.value.published_at || child.activity_at !== old.value.activity_at || child.producer_expires_at !== old.value.producer_expires_at)))) {
      old.available = false;
      continue;
    }
    children.set(child.flight_id, {value: child, available: true, deadline: same ? Math.min(old.deadline, leaseDeadline(child, sentAt)) : leaseDeadline(child, sentAt)});
  }
  const seen = new Set(response.related.map(child => child.flight_id));
  for (const [identity, child] of children) if (!seen.has(identity)) child.available = false;
  observation = response;
  data = next;
  receipt = Date.now() / 1000;
  const monotonic = performance.now();
  serverTimeAtReceipt = receiptMonotonic === null ? response.server_time :
    Math.max(response.server_time, serverTimeAtReceipt + (monotonic - receiptMonotonic) / 1000);
  receiptMonotonic = monotonic;
  failure = null;
}

function displayState() {
  if (failure) return failure;
  if (!observation) return {state: "disconnected", message: "Awaiting a valid card observation"};
  if (observation.state === "current" && performance.now() >= deadline) return {state: "paused", message: "Producer observation expired"};
  return {state: observation.state, message: observation.warning};
}
function helperStates() {
  return [...children.values()].map(({value, deadline: expiry, available}) => ({...value,
    state: failure?.state === "disconnected" ? "disconnected" : failure || !available ? "degraded" :
      value.state === "current" && performance.now() >= expiry ? "paused" : value.state}));
}
function renderStages(value, isCurrent) {
  text("stages-title", isCurrent ? "Workflow Stages" : "Workflow Stages · last recorded");
  text("stage-context", isCurrent ? `Current stage: ${stages[value.stage]}` : `Last recorded stage: ${stages[value.stage]} · current observations unavailable`);
  const rows = value.stages.map(stage => {
    const skipped = stage.state === "skipped" || (stage.id === "EVIDENCE_REVIEW" && value.policy !== "high-assurance");
    const state = skipped ? "skipped" : stage.state === "complete" ? "completed" : stage.state;
    const row = node("li");
    row.dataset.state = isCurrent || skipped || state === "pending" ? state : "historical";
    const skipLabel = stage.id === "EVIDENCE_REVIEW" ? "Disabled" : "Skipped";
    const name = stages[stage.id] + (skipped ? ` (${skipLabel})` : "");
    row.setAttribute("aria-label", `${name}, ${skipped ? stage.reason || skipLabel : isCurrent ? state : `last recorded ${state}`}`);
    if (stage.reason) row.title = stage.reason;
    const mark = skipped ? "—" : state === "completed" ? "✓" : state === "current" ? (isCurrent ? "[" : "›") : "·";
    const glyph = node("span", mark); glyph.setAttribute("aria-hidden", "true");
    const description = node("span", undefined, "stage-description");
    description.append(node("span", name, "stage-name"));
    if (state === "current" && isCurrent) description.append(node("span", "]", "stage-closing-mark"));
    row.append(glyph, description);
    return row;
  });
  byId("stages").replaceChildren(...rows);
}
function renderChecks(value, isCurrent) {
  const checks = isCurrent ? value.checks.filter(check => check.outcome !== "PENDING") : [];
  byId("checks-panel").hidden = !checks.length;
  byId("checks").replaceChildren(...checks.map(check => {
    const row = node("li"); row.dataset.state = check.outcome.toLowerCase();
    const details = node("div"); details.append(node("span", check.id, "gate-name"), node("span", stages[check.stage] || "Project check", "gate-detail"));
    const outcome = node("span", (check.outcome === "PASSED" ? "✓ " : "") + outcomes[check.outcome], "gate-state");
    outcome.dataset.state = check.outcome.toLowerCase();
    row.append(details, outcome); return row;
  }));
}
function renderRelated(helpers) {
  const list = byId("related");
  const existing = new Map([...list.children].map(item => [item.dataset.flight, item]));
  helpers.forEach(helper => {
    let row = existing.get(helper.flight_id);
    if (!row) {
      row = node("li"); row.dataset.flight = helper.flight_id;
      const link = node("a"); link.href = `/card/${helper.flight_id}/`; link.className = "gate-name";
      link.id = `helper-${helper.flight_id}`;
      row.append(link, node("span", undefined, "gate-detail related-stage"), node("span", undefined, "gate-detail related-time"));
      list.append(row);
    }
    row.dataset.state = helper.state;
    const [link, stage, time] = row.children;
    link.dataset.state = helper.state;
    link.textContent = `${helper.title} · ${short(helper.flight_id)} ›`;
    link.setAttribute("aria-label", `Open related flight ${helper.title}, ${helper.flight_id}`);
    if (helper.state === "current") {
      stage.textContent = `[ ${stages[helper.stage]} ] · Helper flight`;
    } else {
      const exceptional = ["paused", "degraded", "disconnected"].includes(helper.state);
      stage.replaceChildren(node("span", states[helper.state], exceptional ? "related-attention" : undefined),
        document.createTextNode(` · Last recorded: ${stages[helper.stage]}`));
    }
    time.textContent = `Published ${dateLabel(helper.published_at)} · Progress ${dateLabel(helper.activity_at)}`;
    existing.delete(helper.flight_id);
  });
  for (const row of existing.values()) row.remove();
  byId("related-panel").hidden = !helpers.length;
}
function historicalBlock(title, value, recordedAt, candidate, checks) {
  const section = node("section");
  section.append(node("h3", title), node("p", `Recorded ${recordedAt} · Historical verdict: ${value || "Pending"}`),
    node("p", `Candidate ${candidate ? candidate.commit.slice(0, 12) : "Pending"}`));
  const list = node("ul");
  for (const [name, outcome] of Object.entries(checks)) list.append(node("li", `${name} · ${outcomes[outcome] || outcome}`));
  if (list.children.length) section.append(list);
  return section;
}
function renderHistory(value, isCurrent) {
  const blocks = [];
  if (!isCurrent) blocks.push(historicalBlock("Last coherent observation", value.result, dateLabel(observation.published_at), value.candidate,
    Object.fromEntries(value.checks.map(check => [check.id, check.outcome]))));
  if (value.historical) {
    const prior = value.historical;
    blocks.push(historicalBlock("Previous candidate", prior.result, dateLabel(Date.parse(prior.ended_at) / 1000), prior.candidate, prior.checks));
  }
  const panel = byId("history-panel");
  panel.hidden = !blocks.length;
  text("history-summary", !isCurrent ? "Last-known observations (historical)" : "Previous candidate (historical)");
  byId("history").replaceChildren(...blocks);
}
function identityValue(id, value, label, display = value) {
  const button = byId(id);
  button.disabled = !value;
  button.dataset.copy = value || "";
  button.textContent = display || "Unavailable";
  if (value) { button.title = value; button.setAttribute("aria-label", `Copy ${label}: ${value}`); }
  else { button.removeAttribute("title"); button.setAttribute("aria-label", `${label} unavailable`); }
}
function renderIdentity(value, isCurrent) {
  const issue = value.context.issue;
  const issueLink = byId("issue-link");
  byId("issue-line").hidden = !issue;
  if (issue) { issueLink.href = issue.url; issueLink.textContent = `Issue #${issue.number} ›`; issueLink.setAttribute("aria-label", `Open issue #${issue.number}`); }
  else issueLink.removeAttribute("href");
  text("flight-identity", `${value.context.parent_flight_id ? "Helper" : "Flight"} · ${short(flight)}`);
  byId("flight-identity").title = flight;
  byId("flight-context").hidden = false;
  const parent = byId("parent-link");
  parent.hidden = !value.context.parent_flight_id;
  if (value.context.parent_flight_id) { parent.href = `/card/${value.context.parent_flight_id}/`; parent.textContent = `Parent ${short(value.context.parent_flight_id)} ›`; }
  identityValue("candidate", value.candidate?.commit, "candidate", value.candidate?.commit.slice(0, 12) || "Pending");
  identityValue("checkout-name", value.checkout.name, "worktree");
  identityValue("branch-name", value.checkout.branch, "branch");
  identityValue("execution-path", value.checkout.path, "checkout path");
  byId("identity-context").hidden = isCurrent;
  text("identity-context", isCurrent ? "" : `Last recorded identity · ${dateLabel(observation.published_at)}`);
}
function qualificationLabel(value) {
  const qualification = value?.qualification === "CHECKS_PASSED" ? "Native checks passed" : "Qualification pending";
  if (value?.result === null && value.final_judgment) return `${qualification} · Final judgment ${value.final_judgment}; disposition pending`;
  if (value?.stage === "EARLY_CODE" && value.early_judgment) return `${qualification} · Early CODE ${value.early_judgment}`;
  return qualification;
}
function render() {
  const status = displayState();
  const isCurrent = status.state === "current";
  const helpers = helperStates();
  const signature = JSON.stringify([observation?.publication_revision, status, helpers.map(({flight_id, title, stage, state, publication_revision, published_at, activity_at}) =>
    [flight_id, title, stage, state, publication_revision, published_at, activity_at])]);
  if (signature !== renderSignature) {
    renderSignature = signature;
    byId("attention").hidden = isCurrent;
    text("attention", isCurrent ? "" : `${states[status.state]} · ${status.message || "Current observation unavailable"}`);
    text("verdict", isCurrent && data?.result ? data.result : "Pending");
    byId("verdict").dataset.state = isCurrent && data?.result ? "recorded" : "pending";
    if (data) {
      text("title", data.title); text("scope", data.scope);
      document.title = `FlightCheck · ${data.title}`;
      byId("task-details").hidden = false;
      renderIdentity(data, isCurrent);
      renderStages(data, isCurrent);
      renderChecks(data, isCurrent);
      renderHistory(data, isCurrent);
      renderRelated(helpers);
      card.dataset.renderedRevision = String(observation.publication_revision);
      card.dataset.stateRevision = String(data.state_revision);
      card.dataset.flightId = flight;
    }
    card.dataset.cardState = status.state;
    card.dataset.observation = isCurrent ? "current" : "historical";
  }
  byId("update-surface").dataset.attention = String(!isCurrent);
  byId("status-diagnostics").dataset.attention = String(!isCurrent);
  const verified = observation?.source_verified_at;
  const hasJudgment = data?.qualification === "CHECKS_PASSED" || data?.early_judgment || data?.final_judgment;
  const lastVerified = isCurrent && hasJudgment && timeValue(verified) ? ` · Last verified ${dateLabel(verified)}` : "";
  text("qualification", isCurrent ? qualificationLabel(data) + lastVerified : "Current qualification unavailable");
  const age = observation ? Math.max(0, Math.floor(serverTimeAtReceipt + (performance.now() - receiptMonotonic) / 1000 - observation.activity_at)) : null;
  const progress = age === null ? "Last progress unknown" : age < 60 ? `Last progress ${age}s ago` : `Last progress ${dateLabel(observation.activity_at)}`;
  text("progress-summary", (isCurrent ? progress : `${states[status.state]} · ${observation ? `Last coherent ${dateLabel(observation.published_at)}` : "No coherent observation"}`) + " · Details");
  text("connection-status", `Connection: ${failure?.state === "disconnected" || !observation ? "Unavailable" : "Local"} · Updates: ${states[status.state]}`);
  const verification = timeValue(verified) ? ` · ${observation.source_observation === "association-only" ? "Source association checked" : observation.source_observation === "metadata" ? "Last source verification (metadata unchanged)" : "Source checked"} ${dateLabel(verified)}` : "";
  text("receipt-status", `Last received: ${receipt ? dateLabel(receipt) : "unknown"}${observation ? ` · Publication ${observation.publication_revision} · ${progress}` : ""}${verification}`);
}

function scheduleRender(renderedAt) {
  clearTimeout(renderTimer);
  const now = performance.now();
  let delay = Infinity;
  if (observation) {
    const age = Math.max(0, serverTimeAtReceipt + (now - receiptMonotonic) / 1000 - observation.activity_at);
    if (age < 60) delay = (Math.floor(age) + 1 - age) * 1000;
    if (!failure && observation.state === "current" && deadline > renderedAt) delay = Math.min(delay, deadline - now);
    if (!failure) {
      for (const helper of children.values()) {
        if (helper.available && helper.value.state === "current" && helper.deadline > renderedAt) delay = Math.min(delay, helper.deadline - now);
      }
    }
  }
  // Update only when the displayed age or a known lease deadline can change.
  if (Number.isFinite(delay)) renderTimer = setTimeout(redraw, Math.max(1, Math.ceil(delay)));
}

function redraw() {
  const renderedAt = performance.now();
  render();
  scheduleRender(renderedAt);
}

async function refresh() {
  const sentAt = performance.now();
  const abort = new AbortController();
  const timeout = setTimeout(() => abort.abort(), 2500);
  try {
    const result = await fetch("status.json", {cache: "no-store", signal: abort.signal});
    if (!result.ok) throw new Error(`HTTP ${result.status}`);
    try { receive(await result.json(), sentAt); }
    catch (error) { failure = {state: "degraded", message: String(error.message || "Rejected card observation").slice(0, 180)}; }
  } catch (_) {
    failure = {state: "disconnected", message: "Local status endpoint unavailable"};
  } finally {
    clearTimeout(timeout);
    redraw();
    setTimeout(refresh, 1200); // One bounded in-flight request, with native retry on the same route.
  }
}
for (const button of document.querySelectorAll(".identity-value")) {
  button.addEventListener("click", async event => {
    if (!button.dataset.copy) return;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      text("identity-copy-live", "Copied");
      const toast = node("span", "Copied", "identity-copy-toast");
      byId("copy-feedback-layer").replaceChildren(toast);
      const rect = button.getBoundingClientRect();
      let left = event.detail ? event.clientX + 25 : rect.right + 10;
      if (left + toast.offsetWidth > innerWidth - 8) left = Math.max(8, (event.detail ? event.clientX : rect.left) - toast.offsetWidth - 10);
      toast.style.left = `${left}px`;
      toast.style.top = `${Math.max(8, Math.min(innerHeight - toast.offsetHeight - 8, event.detail ? event.clientY : rect.top))}px`;
      setTimeout(() => { toast.dataset.fading = "true"; setTimeout(() => toast.remove(), 200); }, 2000);
    } catch (_) { text("identity-copy-live", "Copy unavailable"); }
  });
}
document.addEventListener("visibilitychange", redraw);
redraw();
refresh();
