"use strict";
const fragment = new URLSearchParams(location.hash.slice(1));
let bootstrap = fragment.get("bootstrap");
const navigationKey = "flightcheck-settings:" + location.pathname;
const taskFromPath = decodeURIComponent(location.pathname.split("/").filter(Boolean).at(-2) || "");
let retained;
try {retained = JSON.parse(sessionStorage.getItem(navigationKey));} catch (_) {}
if (retained?.expires <= Date.now() || retained?.mode !== "browser" && retained?.context?.task !== taskFromPath) {retained = undefined; try {sessionStorage.removeItem(navigationKey);} catch (_) {}}
let navigationExpires = fragment.get("cap") ? Date.now() + 30 * 60 * 1000 : retained?.expires;
let capability = fragment.get("cap") || retained?.capability;
let context = fragment.get("cap") ? {project: fragment.get("project"), task: fragment.get("task"), session: fragment.get("session")} : retained?.context || {};
let browserEditor = retained?.mode === "browser" && !fragment.get("cap");
let expirationTimer;
history.replaceState(null, "", location.pathname);
function forgetContext() {try {sessionStorage.removeItem(navigationKey);} catch (_) {}}
function rememberContext() {
  try {sessionStorage.setItem(navigationKey, JSON.stringify({capability, context, expires: navigationExpires, mode: browserEditor ? "browser" : "legacy"}));} catch (_) {}
  if (typeof setTimeout === "function" && typeof clearTimeout === "function") {
    clearTimeout(expirationTimer);
    const token = capability, delay = navigationExpires - Date.now();
    if (token && delay > 0) expirationTimer = setTimeout(() => {if (capability !== token) return; capability = undefined; forgetContext(); showAccess("editing_expired"); initializeAccess();}, Math.min(delay, 2147483647));
  }
}
const byId = id => document.getElementById(id);
const clone = value => JSON.parse(JSON.stringify(value));
const canonical = value => Array.isArray(value) ? value.map(canonical) : value && typeof value === "object" ? Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])])) : value;
const equal = (a, b) => JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
let friendlyStatuses = {};
let current, readers = [], labels = {};
let metadata, owner, authLocked = !capability, accessMode = "locked", confirmation, authBusy = false, disableUpdate, pendingApply;
let saving = false, checkingSave;
const states = {todo: "To do", ready: "Ready", in_progress: "In progress", review: "In review", done: "Done"};
function node(tag, text) {const value = document.createElement(tag); if (text !== undefined) value.textContent = text; return value;}
function message(text, error = false) {const value = byId("message"); value.textContent = text; value.className = error ? "settings-message problem" : "settings-message"; value.setAttribute("role", error ? "alert" : "status");}
class SettingsError extends Error {
  constructor(text, status, state) {super(text); this.status = status; this.state = state; this.uncertain = !status || status >= 500;}
}
function requestHeaders(token, requestContext) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  for (const [key, value] of Object.entries(requestContext || {})) headers["X-FlightCheck-" + key[0].toUpperCase() + key.slice(1)] = value;
  return headers;
}
async function request(action, body, token, requestContext) {
  const headers = requestHeaders(token, requestContext);
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response, data;
  try {response = await fetch("api/" + action, {method: body === undefined ? "GET" : "POST", headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "omit", cache: "no-store"}); data = await response.json();}
  catch (_) {throw new SettingsError("The Settings connection was interrupted. Your draft is kept.");}
  if (!response.ok) throw new SettingsError(data.error || data.reason || "Settings request failed. Your draft is kept.", response.status, data.status);
  return data;
}
async function api(action, body) {
  try {return await request(action, body, capability, context);}
  catch (error) {if (error.status === 403) accessFailure(error); else if (!error.status && metadata) showAccess("transport_interrupted"); throw error;}
}
function hasDraft() {return current?.status === "configuration" && readers.length > 0;}
function ownerKey() {return metadata?.project ? "flightcheck-settings-owner:" + metadata.project : null;}
function expiry(value) {return typeof value === "number" && Number.isFinite(value) ? value * 1000 : 0;}
function validContext(value) {return value && [value.project, value.task, value.session].every(item => typeof item === "string" && item);}
function usableOwner(value) {
  return Boolean(value && metadata?.project && value.project === metadata.project && value.context?.project === metadata.project && validContext(value.context) && typeof value.capability === "string" && value.capability && value.expires > Date.now() && (metadata.generation === undefined || value.generation === metadata.generation));
}
function readOwner() {
  try {const value = JSON.parse(localStorage.getItem(ownerKey())); return usableOwner(value) ? value : undefined;} catch (_) {return undefined;}
}
function forgetOwner() {try {if (ownerKey()) localStorage.removeItem(ownerKey());} catch (_) {} owner = undefined;}
function browserStorageAvailable() {
  const key = ownerKey() + ":probe";
  try {localStorage.setItem(key, "1"); const available = localStorage.getItem(key) === "1"; localStorage.removeItem(key); return available;} catch (_) {return false;}
}
function saveOwner(data) {
  const value = {capability: data.owner_capability, context: data.context, project: data.project, generation: data.generation, expires: Math.min(expiry(data.expires_at), Date.now() + 8 * 60 * 60 * 1000)};
  if (!usableOwner(value)) throw new SettingsError("The trusted browser context does not match this project.", 403, "wrong_context");
  owner = value; try {localStorage.setItem(ownerKey(), JSON.stringify(value));} catch (_) {}
}
let activePolicyScope = false;
let activePolicyBusy = false;
function formState() {
  const blocked = authLocked || saving || Boolean(checkingSave) || Boolean(pendingApply) || activePolicyBusy;
  byId("save").disabled = blocked || Boolean(disableUpdate) || activePolicyScope; byId("settings").inert = blocked;
  byId("groups").inert = Boolean(disableUpdate); byId("advanced").inert = Boolean(disableUpdate);
  byId("save-reconciliation").hidden = !pendingApply;
  for (const id of ["enable-editing", "reconnect-editing", "check-connection", "confirm-editing"]) byId(id).disabled = authBusy;
  byId("check-save-result").disabled = saving || Boolean(checkingSave) || authLocked && !pendingApply?.disable;
}
function projectLabel() {return metadata?.project_name ? metadata.project_name + (metadata.host ? " on " + metadata.host : "") : "this project";}
function recoveryURL() {
  const value = metadata?.recovery?.url;
  if (!value) return null;
  try {
    const base = location.href || (location.origin || "http://127.0.0.1") + location.pathname;
    const url = new URL(value, base);
    const local = new URL("api/reconnect", base);
    if (url.protocol !== "http:" || !["localhost", "127.0.0.1", "[::1]", "::1"].includes(url.hostname) || url.username || url.password || url.hash || url.search || !(url.pathname === "/settings/open" || url.origin === local.origin && url.pathname === local.pathname)) return null;
    return url;
  } catch (_) {return null;}
}
function showAccess(mode, detail) {
  accessMode = mode; authLocked = mode !== "editing"; confirmation = undefined;
  byId("editing-access").hidden = false; byId("editing-confirmation").hidden = true;
  byId("enable-editing").hidden = true; byId("reconnect-editing").hidden = true; byId("check-connection").hidden = true;
  byId("enable-editing").disabled = authBusy; byId("reconnect-editing").disabled = authBusy; byId("check-connection").disabled = authBusy;
  let heading = "Editing is locked", text = "Confirm editing for " + projectLabel() + ".";
  if (mode === "editing") {heading = "Editing enabled"; text = "Changes apply only after you save or confirm them.";}
  else if (mode === "browser_settings_disabled") {heading = "Browser Settings is disabled"; text = "Settings is unavailable for everyone. Re-enable browser_settings_enabled in .flightcheck/project.json through the documented validated configuration-file procedure."; byId("settings").hidden = true; byId("recovery").hidden = true;}
  else if (mode === "browser_storage_unavailable") {heading = "Browser context storage unavailable"; text = "This browser cannot retain the trusted project context. Your draft is kept; editing cannot be reconnected in this profile.";}
  else if (mode === "wrong_project") {heading = "This connection belongs to another project"; text = "Your draft is kept. Return to Status and open Settings for the intended project.";}
  else if (mode === "waiting") {heading = "Reconnecting editing"; text = "The Settings connector is opening the trusted browser context. This page will resume when that exchange completes. Your draft is kept."; byId("check-connection").hidden = false;}
  else if (mode === "connection_unavailable") {heading = "Settings connector is unavailable"; text = "Your draft is kept. If the connector process is stopped, this browser has no supported native action to start it. Check connection only checks whether it is running."; byId("check-connection").hidden = false;}
  else if (mode === "transport_interrupted") {heading = "Settings connection interrupted"; text = "Reconnect this project's Settings connection; your draft is kept."; byId("reconnect-editing").hidden = false; byId("reconnect-editing").textContent = "Reconnect Settings connection";}
  else if (usableOwner(owner)) {heading = mode === "editing_expired" ? "Editing session expired" : mode === "editing_revoked" ? "Editing session was revoked" : "Editing is locked"; text = hasDraft() ? "Your draft is kept. Confirm renewal to continue; renewal does not save changes." : "Confirm editing for " + projectLabel() + "."; byId("enable-editing").hidden = false; byId("enable-editing").textContent = mode.startsWith("editing_") || hasDraft() ? "Renew editing session" : "Enable editing";}
  else if (recoveryURL() && metadata?.recovery?.state !== "unavailable") {heading = "Trusted browser context is needed"; text = hasDraft() ? "Your Settings connector can re-establish this browser context here. Your draft is kept." : "Use your connected project's Settings opener to enable editing here."; const id = hasDraft() ? "reconnect-editing" : "enable-editing"; byId(id).hidden = false; byId(id).textContent = hasDraft() ? "Reconnect editing" : "Enable editing";}
  else {heading = "Settings connector is unavailable"; text = "Your draft is kept. This browser has no supported native action to start a stopped Settings connector."; byId("check-connection").hidden = false;}
  byId("editing-heading").textContent = heading; byId("editing-help").textContent = detail || text;
  byId("locked").hidden = !authLocked || hasDraft() || mode === "browser_settings_disabled";
  if (hasDraft() && mode !== "browser_settings_disabled") byId("settings").hidden = false;
  formState();
}
function accessFailure(error) {
  capability = undefined; forgetContext();
  if (["context_expired", "context_revoked", "context_missing", "wrong_context"].includes(error.state)) forgetOwner();
  else owner = readOwner();
  showAccess(error.state || "editing_expired");
}
async function readMetadata() {
  const data = await request("context");
  if (data.browser_settings_enabled === false) throw new SettingsError("Browser Settings is disabled for everyone.", 403, "browser_settings_disabled");
  if (!data.project || current?.context?.project && current.context.project !== data.project) {showAccess("wrong_project"); throw new SettingsError("This Settings connection belongs to another project.", 403, "wrong_project");}
  metadata = data; return data;
}
function askEditingConfirmation() {
  if (!usableOwner(owner)) return recoverBrowserContext();
  confirmation = accessMode.startsWith("editing_") || hasDraft() ? "renew" : "enable";
  byId("editing-confirmation-text").textContent = (confirmation === "renew" ? "Renew editing for " : "Enable editing for ") + projectLabel() + "? Your draft is saved only with Save Changes.";
  byId("editing-confirmation").hidden = false; byId("enable-editing").hidden = true; byId("reconnect-editing").hidden = true;
}
async function grantEditing() {
  if (!confirmation || authBusy || !usableOwner(owner)) return;
  const action = confirmation; authBusy = true; byId("confirm-editing").disabled = true;
  try {
    const data = await request(action, {confirmed: true}, owner.capability, owner.context);
    if (!validContext(data.context) || data.context.project !== metadata.project || typeof data.capability !== "string" || !data.capability || expiry(data.expires_at) <= Date.now()) throw new SettingsError("The editing session does not match this project.", 403, "wrong_context");
    capability = data.capability; context = data.context; navigationExpires = Math.min(expiry(data.expires_at), owner.expires); browserEditor = true; rememberContext();
    showAccess("editing");
    if (!hasDraft()) await reload(); else {message(pendingApply ? "Editing renewed. Check the last save result before submitting again." : "Editing renewed. Your draft is kept and has not been saved."); formState();}
  } catch (error) {if (error.status === 403) accessFailure(error); else showAccess("connection_unavailable", error.message); message(error.message, true);}
  finally {authBusy = false; byId("confirm-editing").disabled = false; formState();}
}
async function recoverBrowserContext() {
  if (authBusy || accessMode === "browser_settings_disabled" || accessMode === "wrong_project") return;
  if (!browserStorageAvailable()) {showAccess("browser_storage_unavailable"); return;}
  const url = recoveryURL();
  if (!url) {showAccess("connection_unavailable"); return;}
  authBusy = true; showAccess("waiting");
  try {
    const response = await fetch(url.href, {method: "POST", headers: {"Content-Type": "application/json", "X-FlightCheck-Settings-Open": "1"}, body: "{}", credentials: "omit", cache: "no-store"});
    const data = await response.json();
    if (["capability", "owner_capability", "bootstrap"].some(key => key in data)) throw new Error("The Settings opener returned an invalid response.");
    if (!response.ok || !["opened", "opening_requested"].includes(data.status)) {showAccess(data.status === "denied" ? "context_revoked" : "transport_interrupted", data.status === "denied" ? "The trusted Settings opener denied access. Your draft is kept." : "The running Settings opener could not verify its project connection. Reconnect Settings connection to try again; your draft is kept."); return;}
    owner = readOwner();
    if (usableOwner(owner)) {showAccess("locked"); askEditingConfirmation();} else showAccess("waiting");
  } catch (_) {showAccess("connection_unavailable");}
  finally {authBusy = false; formState();}
}
async function checkConnection() {
  if (authBusy || accessMode === "browser_settings_disabled") return;
  const url = recoveryURL(); if (!url) {showAccess("connection_unavailable"); return;}
  authBusy = true;
  try {
    const response = await fetch(url.href, {credentials: "omit", cache: "no-store"}), data = await response.json();
    if (!response.ok || data.status !== "ready") {showAccess("connection_unavailable"); return;}
    await readMetadata(); owner = readOwner(); showAccess(usableOwner(owner) ? "locked" : "context_missing");
  } catch (_) {showAccess("connection_unavailable");}
  finally {authBusy = false; formState();}
}
async function initializeAccess() {
  try {
    await readMetadata(); owner = readOwner();
    if (bootstrap) {const oneUseBootstrap = bootstrap; bootstrap = undefined; const data = await request("exchange", {bootstrap: oneUseBootstrap}); saveOwner(data); showAccess("locked"); askEditingConfirmation(); return;}
    if (capability && validContext(context) && context.project === metadata.project) {await reload(); return;}
    showAccess("context_missing"); message("Read-only view. Enable editing using this project's trusted Settings connection.");
  } catch (error) {showAccess(error.status === 403 ? error.state || "context_missing" : "connection_unavailable"); message(error.state === "browser_settings_disabled" ? "Browser Settings is disabled for everyone." : "Read-only view. The trusted browser context must be re-established before editing.", true);}
}
if (typeof window !== "undefined") window.addEventListener("storage", async event => {
  if (event.key !== ownerKey()) return;
  try {await readMetadata(); owner = readOwner(); if (usableOwner(owner)) {showAccess("locked"); askEditingConfirmation();} else showAccess("context_missing");}
  catch (error) {showAccess(error.state || "connection_unavailable");}
});
function destination(parent, label, value) {
  const url = validDestination(value); if (!url) return;
  const row = node("details"); row.className = "readonly-destination";
  const summary = node("summary", label); row.append(summary);
  row.append(node("p", "Recorded destination: " + value));
  const arrow = node("a", ">"); arrow.href = url;
  arrow.target = "_blank"; arrow.rel = "noopener noreferrer";
  arrow.setAttribute("aria-label", "Open " + label + " in a new tab"); row.append(arrow); parent.append(row);
}

function section(title) {const value = node("section"); value.className = "panel settings-section"; value.append(node("h2", title)); byId("groups").append(value); return value;}
function select(control, choices, selected) {
  control.replaceChildren();
  if (selected && !choices.some(([value]) => value === selected)) choices = [[selected, selected + " (saved)"], ...choices];
  for (const [value, label] of choices) {const option = node("option", label); option.value = value; control.append(option);}
  control.value = selected ?? "";
}
function field(parent, key, label, value, type = "text", choices, inlineHelp = false) {
  const row = node("div"); row.className = "settings-field";
  const caption = node("label", label); caption.htmlFor = "field-" + key;
  const control = node(choices ? "select" : type === "textarea" ? "textarea" : "input"); control.id = "field-" + key; control.dataset.key = key;
  if (choices) select(control, choices, value);
  else if (type === "checkbox") {control.type = "checkbox"; control.checked = Boolean(value);}
  else {if (type !== "textarea") control.type = type; control.value = value ?? "";}
  labels[key] = label;
  const hint = node("span"); hint.id = "hint-" + key; hint.className = "settings-hint";
  if (type === "checkbox") {
    row.className += " settings-toggle";
    if (inlineHelp) {
      row.className += " settings-inline-help";
      const copy = node("div"); copy.append(caption, hint); row.append(control, copy);
    } else row.append(control, caption, hint);
  } else {const value = node("div"); value.className = "settings-value"; value.append(control); control._settingsValue = value; row.append(caption, value, hint);}
  control.setAttribute("aria-describedby", hint.id);
  control._settingsRow = row; parent.append(row); return control;
}
function simple(parent, key, label, type = "text", choices) {
  const control = field(parent, key, label, current.values[key], type, choices);
  readers.push(result => {
    const value = control.value.trim();
    if (value && value !== current.values[key]) result[key] = value;
    else if (!value && current.values[key]) throw new Error(label + " cannot be empty");
  }); return control;
}
function checkbox(parent, key, label, value, inlineHelp = false) {return field(parent, key, label, value, "checkbox", undefined, inlineHelp);}
function help(control, text) {byId("hint-" + control.dataset.key).textContent = text;}
function renderReviewPolicy(workflow, policy, activePolicies = [], contributor = false) {
  // An older, pinned adapter may expose defaults alone.
  if (!policy) return;
  const eligible = activePolicies.filter(row => row && typeof row.flight === "string" && typeof row.revision === "string" && row.policy);
  const scopeGroup = node("div"); scopeGroup.className = "review-scope";
  scopeGroup.setAttribute("role", "group"); scopeGroup.setAttribute("aria-label", "Review settings for");
  const scopes = [], drafts = new Map();
  const currentFlightName = flight => flight.replace(/^issue-(\d+)$/, "#$1");
  function option(value, label) {
    const wrapper = node("label"); const input = node("input"); input.type = "radio";
    input.name = "review-policy-scope"; input.value = value; input.id = "review-scope-" + scopes.length;
    wrapper.append(input, node("span", label)); scopeGroup.append(wrapper); scopes.push(input);
  }
  option("future", "Future flights");
  for (const row of eligible) option(row.flight, "Active flight " + currentFlightName(row.flight));
  if (eligible.length) workflow.append(scopeGroup);
  const scopeDescription = node("p"); scopeDescription.className = "settings-hint"; workflow.append(scopeDescription);
  const code = checkbox(workflow, "review-code_review", "Enable CODE review", policy.code_review, true);
  help(code, "Independent code review when applicable.");
  const details = checkbox(workflow, "review-detailed_evidence", "Enable detailed evidence collection", policy.detailed_evidence, true);
  help(details, "Collect detailed acceptance witnesses and review inputs.");
  const evidence = checkbox(workflow, "review-evidence_review", "Enable EVIDENCE review", policy.evidence_review, true);
  help(evidence, "Independent review of code and evidence. Requires detailed collection.");
  const protection = node("p", "Required checks, basic results and explicitly required proof are always retained. ");
  const about = node("a", "About evidence and review settings"); about.href = "https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/settings.md#workflow";
  about.target = "_blank"; about.rel = "noopener noreferrer"; protection.append(about); workflow.append(protection);
  const actions = node("div"); actions.className = "settings-actions";
  const apply = node("button", "Apply to active flight"); apply.type = "button"; apply.id = "apply-active-review-policy"; apply.className = "primary";
  const cancel = node("button", "Cancel changes"); cancel.type = "button"; cancel.id = "cancel-active-review-policy";
  actions.append(apply, cancel); workflow.append(actions);
  const confirmation = node("section"); confirmation.className = "editing-access"; confirmation.id = "active-policy-confirmation";
  const title = node("h3"); confirmation.append(title);
  const identity = node("p"); identity.className = "settings-hint"; confirmation.append(identity);
  const diff = node("table"); diff.className = "review-policy-diff"; confirmation.append(diff);
  confirmation.append(node("p", "Changes apply at the next safe execution boundary. Running checks or reviews retain their original context and results. Existing evidence, required checks, and unresolved findings are retained."));
  const confirmActions = node("div"); confirmActions.className = "settings-actions";
  const confirm = node("button", "Confirm change"); confirm.type = "button"; confirm.id = "confirm-active-review-policy"; confirm.className = "primary";
  const cancelConfirm = node("button", "Cancel"); cancelConfirm.type = "button"; cancelConfirm.id = "cancel-active-policy-confirmation";
  confirmActions.append(confirm, cancelConfirm); confirmation.append(confirmActions); workflow.append(confirmation);
  const feedback = node("p"); feedback.id = "active-policy-feedback"; feedback.setAttribute("role", "status"); workflow.append(feedback);
  const check = node("button", "Check change status"); check.id = "check-active-policy-status"; check.type = "button"; check.hidden = true; workflow.append(check);
  const pending = node("section"); pending.className = "editing-access"; pending.id = "active-policy-pending";
  const pendingTitle = node("h3"), pendingSummary = node("p"); pending.append(pendingTitle, pendingSummary, node("p", "Waiting for the current execution boundary. The checkboxes show the effective policy.")); workflow.append(pending);
  const names = {code_review: "CODE review", detailed_evidence: "Detailed evidence collection", evidence_review: "EVIDENCE review"};
  let scope = "future", proposed, submitting = false, uncertain;
  const record = () => eligible.find(row => row.flight === scope);
  const values = () => ({code_review: code.checked, detailed_evidence: details.checked, evidence_review: details.checked && evidence.checked});
  const initial = () => scope === "future" ? policy : record().policy;
  const changed = () => !equal(values(), initial());
  const display = value => value ? "On" : "Off";
  const effectiveRevision = row => String(row.revision).slice(0, 12);
  function updateControls() {
    const row = record(), locked = submitting || Boolean(proposed) || Boolean(uncertain) || Boolean(row && (row.pending || row.editable === false));
    if (!details.checked) evidence.checked = false;
    code.disabled = details.disabled = locked;
    evidence.disabled = locked || !details.checked;
    for (const input of scopes) {input.checked = input.value === scope; input.disabled = submitting || Boolean(proposed) || Boolean(uncertain);}
    actions.hidden = !row; apply.disabled = cancel.disabled = !row || locked || !changed();
    confirmation.hidden = !proposed;
    pending.hidden = !row?.pending;
    check.hidden = !row?.pending && !uncertain;
    check.disabled = submitting;
    if (row?.pending) {
      pendingTitle.textContent = "Policy revision " + String(row.pending.revision).slice(0,12) + " pending";
      pendingSummary.textContent = Object.keys(names).map(key => names[key] + " " + display(row.pending.policy[key]).toLowerCase()).join(" · ");
    }
    scopeDescription.textContent = row ? projectLabel() + " · " + row.flight + " · Effective policy revision " + effectiveRevision(row) + (row.reason && !row.pending ? " · " + row.reason : "") : "Defaults for new " + (contributor ? "contributor" : "project") + " flights.";
    // Require an explicit return to the project-default scope before a
    // project Save, including when that form has unrelated unsaved fields.
    activePolicyScope = Boolean(row); activePolicyBusy = submitting;
    byId("save").hidden = Boolean(row);
    byId("reload").hidden = Boolean(row);
    formState();
  }
  function load() {
    const row = record(); const value = row?.pending ? row.policy : drafts.get(scope) || initial();
    code.checked = value.code_review; details.checked = value.detailed_evidence; evidence.checked = value.evidence_review;
    updateControls();
  }
  for (const control of scopes) control.addEventListener("change", () => {
    if (submitting || proposed || uncertain) return;
    drafts.set(scope, values()); scope = control.value; feedback.textContent = ""; load();
  });
  for (const control of [code, details, evidence]) control.addEventListener("change", updateControls);
  cancel.addEventListener("click", () => {drafts.delete(scope); feedback.textContent = ""; load();});
  apply.addEventListener("click", () => {
    if (!record() || !changed() || record().pending || record().editable === false || submitting || uncertain) return;
    proposed = {flight: scope, expected_revision: record().revision, policy: values(), confirmed: true};
    title.textContent = "Apply review settings to active flight " + currentFlightName(scope) + "?";
    identity.textContent = projectLabel() + " · " + scope + " · Current policy revision " + effectiveRevision(record());
    diff.replaceChildren();
    const header = node("tr"); for (const text of ["Review setting", "Current", "Proposed"]) header.append(node("th", text)); diff.append(header);
    for (const key of Object.keys(names)) {const row = node("tr"); for (const text of [names[key], display(record().policy[key]), display(proposed.policy[key])]) row.append(node("td", text)); diff.append(row);}
    updateControls(); confirm.focus();
  });
  cancelConfirm.addEventListener("click", () => {if (submitting) return; proposed = undefined; updateControls(); apply.focus();});
  function acceptState(state) {
    const row = record(); if (!row || !state?.policy || typeof state.revision !== "string") throw new Error("Invalid policy state response");
    Object.assign(row, state); drafts.delete(scope); proposed = undefined; uncertain = undefined;
    feedback.textContent = row.pending ? "Change confirmed. Waiting for the safe execution boundary." : "Current review policy is now shown.";
    load();
  }
  confirm.addEventListener("click", async () => {
    if (!proposed || submitting || authLocked || saving || pendingApply) return;
    submitting = true; confirm.disabled = cancelConfirm.disabled = true; updateControls();
    try {acceptState(await api("review-policy", proposed));}
    catch (error) {uncertain = proposed; proposed = undefined; feedback.textContent = error.message + " Check change status before making another request.";}
    finally {submitting = false; confirm.disabled = cancelConfirm.disabled = false; updateControls();}
  });
  check.addEventListener("click", async () => {
    if (submitting || authLocked) return;
    submitting = true; updateControls();
    try {
      const fresh = await api("read"); const state = fresh.active_review_policies?.find(row => row.flight === scope);
      if (!state) {feedback.textContent = "The flight is no longer available for policy changes. Reopen Settings from Status."; return;}
      acceptState(state);
    } catch (error) {feedback.textContent = error.message;}
    finally {submitting = false; updateControls();}
  });
  load();
  readers.push(result => {
    const value = scope === "future" ? values() : drafts.get("future") || policy;
    if (!equal(value, policy)) result.review_policy = value;
  });
}

function quote(argument) {return /^[A-Za-z0-9_./:=@%-]+$/.test(argument) ? argument : "'" + argument.replace(/'/g, "'\\''") + "'";}
function commandText(command) {return command.map(quote).join(" ");}
function commandArgs(text) {
  // Quoting groups literal arguments. No shell evaluation or command execution.
  const result = []; let word = "", started = false, quoted = null, escaped = false;
  for (const char of text) {
    if (escaped) {word += char; escaped = false; started = true;}
    else if (char === "\\" && quoted !== "'") {escaped = true; started = true;}
    else if (quoted) {if (char === quoted) quoted = null; else word += char;}
    else if (char === "'" || char === '"') {quoted = char; started = true;}
    else if (/\s/.test(char)) {if (started) {result.push(word); word = ""; started = false;}}
    else {word += char; started = true;}
  }
  if (quoted || escaped) throw new Error("Close the quote or trailing escape in the check command");
  if (started) result.push(word);
  if (!result.length || result.some(arg => !arg)) throw new Error("Each check needs a command with nonempty arguments");
  return result;
}
function validDestination(value) {
  try {const url = new URL(value); return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;} catch (_) {return null;}
}
let picker;
function closePicker() {byId("resource-browser").close(); const target = picker?.input; picker = undefined; target?.focus();}
function pickerSelection(path, kind) {
  picker.selection = path; picker.selectionKind = kind;
  byId("browse-selection").textContent = path ? "Selected: " + (path === "." ? "Project folder" : path) : "No selection";
  const allowed = path && (picker.kind === "any" || picker.kind === kind);
  byId("browse-select").disabled = !allowed;
  byId("browse-select").textContent = "Select " + (picker.kind === "any" ? kind || "file or folder" : picker.kind === "directory" ? "folder" : "file");
  byId("browse-clear").hidden = !path;
  for (const row of picker.rows || []) {const selected = row.dataset.path === path; row.setAttribute("aria-selected", String(selected));}
}
function projectPath(value) {
  if (validDestination(value)) throw new Error("This location is a URL, not a project file or folder");
  const root = current.repository.checkout.replace(/\/$/, "");
  if (value.startsWith("/")) {
    if (value === root) return ".";
    if (!value.startsWith(root + "/")) throw new Error("This location is outside this project's folder");
    value = value.slice(root.length + 1);
  }
  return value.replace(/^\.\//, "").replace(/\/$/, "") || ".";
}
async function initialFolder(active) {
  const saved = active.field.split(".").reduce((value, key) => value?.[key], current.values);
  const savedText = typeof saved === "string" ? saved : saved?.url || "";
  const draft = active.input.value.trim(); const failures = [];
  for (const [label, value] of [["Current location", draft], ["Saved location", savedText]]) {
    if (!value || label === "Saved location" && value === draft) continue;
    try {
      const selected = await api("browse", {field: active.field, path: projectPath(value), select: true});
      const folder = selected.kind === "directory" ? selected.selected === "." ? "" : selected.selected : selected.selected.split("/").slice(0, -1).join("/");
      const data = await api("browse", {field: active.field, path: folder});
      data.selection = selected.selected; data.selectionKind = selected.kind;
      active.notice = failures.length ? failures.join(". ") + ". Showing the saved location." : "";
      return data;
    } catch (error) {failures.push(label + " could not be browsed: " + error.message);}
  }
  active.notice = failures.length ? failures.join(". ") + ". Showing the project folder." : "Not configured. Showing the project folder.";
  return api("browse", {field: active.field, path: ""});
}
async function showFolder(path, initial = false) {
  const active = picker;
  const data = initial ? await initialFolder(active) : await api("browse", {field: active.field, path});
  if (picker !== active) return;
  picker.directory = data.directory; picker.parent = data.parent; picker.kind = data.kind; picker.rows = [];
  const breadcrumb = byId("browse-directory"); breadcrumb.replaceChildren();
  const parts = data.directory ? data.directory.split("/") : [];
  for (let index = -1; index < parts.length; index++) {
    if (index >= 0) breadcrumb.append(node("span", "/"));
    const target = parts.slice(0, index + 1).join("/");
    const item = node("button", index === -1 ? "Project" : parts[index]); item.type = "button";
    item.addEventListener("click", async () => {try {active.notice = ""; await showFolder(target);} catch (error) {byId("browse-message").textContent = error.message;}}); breadcrumb.append(item);
  }
  byId("browse-message").textContent = active.notice || (data.truncated ? "Showing a limited list. Enter the path directly if needed." : "");
  byId("browse-up").disabled = data.parent === null;
  const list = byId("browse-list"); list.replaceChildren();
  function treeRow(entry, parent, children) {
    if (entry.kind === "file" && data.kind === "directory") return;
    const item = node("div"); item.className = "browse-item"; item.dataset.path = entry.path; item.setAttribute("role", "treeitem"); picker.rows.push(item);
    const line = node("div"); line.className = "browse-row";
    const disclosure = node("button", entry.kind === "directory" ? children ? "▾" : "▸" : ""); disclosure.type = "button"; disclosure.className = "browse-disclosure";
    disclosure.disabled = entry.kind !== "directory"; disclosure.setAttribute("aria-label", "Expand or collapse " + entry.name);
    const choose = node("button", (entry.kind === "directory" ? "📁 " : "📄 ") + entry.name); choose.type = "button"; choose.className = "browse-name";
    choose.addEventListener("click", () => pickerSelection(entry.path, entry.kind)); line.append(disclosure, choose); item.append(line); parent.append(item);
    if (entry.kind !== "directory") return;
    const group = node("div"); group.className = "browse-children"; group.setAttribute("role", "group"); group.hidden = !children; item.append(group); item.setAttribute("aria-expanded", String(Boolean(children)));
    let loaded = Boolean(children);
    function fill(entries) {for (const child of entries) treeRow(child, group);}
    if (children) fill(children);
    disclosure.addEventListener("click", async () => {
      try {
        if (!loaded) {const result = await api("browse", {field: active.field, path: entry.path}); if (picker !== active) return; fill(result.entries); loaded = true;}
        group.hidden = !group.hidden; disclosure.textContent = group.hidden ? "▸" : "▾"; item.setAttribute("aria-expanded", String(!group.hidden));
      } catch (error) {byId("browse-message").textContent = error.message;}
    });
  }
  treeRow({name: parts.at(-1) || "Project", path: data.directory || ".", kind: "directory"}, list, data.entries);
  pickerSelection(data.selection || (data.kind === "file" ? null : data.directory || "."), data.selectionKind || "directory");
}
async function choosePath(path) {
  const activePicker = picker;
  const data = await api("browse", {field: activePicker.field, path, select: true});
  if (picker !== activePicker) return;
  const input = activePicker.input; input.value = data.selected; input._refreshLocation?.(); input._resourceUpdate?.(); invalidate(); closePicker();
}
function locationActions(input, field, kind, alwaysBrowse = false) {
  const actions = node("span"); actions.className = "location-actions"; input._settingsValue.append(actions);
  function refresh() {
    actions.replaceChildren(); const url = validDestination(input.value.trim());
    if (!alwaysBrowse && (url || !kind)) {
      const open = node("a", "↗"); open.setAttribute("aria-label", "Open " + labels[input.dataset.key]); open.title = "Open destination"; open.target = "_blank"; open.rel = "noopener noreferrer";
      if (url) open.href = url; else {open.setAttribute("aria-disabled", "true"); open.title = "Enter a credential-free HTTP or HTTPS URL";}
      actions.append(open);
    } else {
      const browse = node("button", "Browse"); browse.type = "button"; browse.id = "browse-" + input.dataset.key;
      browse.setAttribute("aria-label", "Browse for " + labels[input.dataset.key]);
      browse.addEventListener("click", async () => {
        picker = {input, field}; byId("resource-browser-title").textContent = "Choose " + labels[input.dataset.key]; byId("resource-browser").showModal(); byId("browse-list").replaceChildren(); byId("browse-message").textContent = "Opening project folder…";
        try {const active = picker; await showFolder("", true); if (picker === active) byId("browse-cancel").focus();} catch (error) {byId("browse-message").textContent = error.message;}
      }); actions.append(browse);
    }
  }
  input._refreshLocation = refresh; input.addEventListener("input", refresh); refresh();
}
function resourceControl(parent, key, label) {
  const existing = current.values.resources?.[key];
  const value = typeof existing === "string" ? existing : existing?.url || "";
  const input = field(parent, "resource-" + key, label, value); input.placeholder = "Not configured";
  const kind = ({style_guide: "file", documentation: "directory", runbook: "file", logs: "any"})[key] || (["issue_tracker", "project_board"].includes(key) ? null : "any");
  locationActions(input, "resources." + key, kind, ["style_guide", "documentation", "runbook", "logs"].includes(key));
  let clearUnavailable = false;
  const status = node("span"); status.className = "settings-hint"; input._settingsRow.append(status);
  let clear;
  if (existing?.unavailable) {
    clear = node("button", "Clear saved problem"); clear.type = "button"; clear.className = "clear-problem";
    clear.addEventListener("click", () => {clearUnavailable = true; update(); invalidate();}); input._settingsRow.append(clear);
  }
  function update() {
    const problem = !input.value.trim() && existing?.unavailable && !clearUnavailable;
    status.textContent = problem ? "Previously unavailable: " + existing.unavailable + ". Clear saved problem removes this note on Save; the location remains not configured." : clearUnavailable && !input.value.trim() ? "Not configured · saved problem will be cleared on Save." : "";
    status.className = "settings-hint" + (problem ? " problem-text" : "");
    if (clear) clear.hidden = !problem;
  }
  input._resourceUpdate = update; input.addEventListener("input", update); update();
  return {input, existing, value: () => {
    const text = input.value.trim();
    if (!text && existing?.unavailable && !clearUnavailable) return existing;
    if (!text) return undefined;
    return typeof existing === "object" && existing.url && text === existing.url ? existing : text;
  }};
}
function renderResources(parent) {
  const locations = node("div"); locations.className = "settings-grid"; parent.append(locations);
  const names = [["issue_tracker", "Tracker"], ["style_guide", "Style guide"], ["documentation", "Documentation"], ["runbook", "Runbooks"], ["logs", "Logs"]];
  for (const name of Object.keys(current.values.resources || {})) if (name !== "project_board" && !names.some(([key]) => key === name)) names.push([name, name.replace(/_/g, " ")]);
  const controls = names.map(([key, label]) => ({key, ...resourceControl(locations, key, label)}));
  readers.push(result => {const changes = {}; for (const control of controls) {const value = control.value(); if (JSON.stringify(value) !== JSON.stringify(control.existing)) changes[control.key] = value ?? null;} if (Object.keys(changes).length) result.resources = changes;});
}
function renderChecks(parent) {
  parent.append(node("h3", "Check commands"));
  const list = node("div"); list.className = "check-list"; parent.append(list); const rows = [];
  function add(check = {name: "", command: [], phase: "cheap"}) {
    const row = node("div"); row.className = "check-row"; const index = rows.length;
    const name = field(row, "check-name-" + index, "Check name", check.name);
    const command = field(row, "check-command-" + index, "Command", commandText(check.command));
    const phase = field(row, "check-phase-" + index, "Classification", check.phase, "text", [["cheap", "Cheap check"], ["authoritative", "Authoritative check"]]);
    const remove = node("button", "Remove"); remove.type = "button"; remove.setAttribute("aria-label", "Remove check " + (check.name || index + 1));
    const item = {row, name, command, phase, original: check, removed: false}; rows.push(item);
    remove.addEventListener("click", () => {item.removed = true; row.hidden = true; invalidate();}); row.append(remove); list.append(row);
  }
  for (const check of current.values.checks) add(check);
  const button = node("button", "Add check"); button.type = "button"; button.addEventListener("click", () => {add(); invalidate(); rows[rows.length - 1].name.focus();}); parent.append(button);
  parent.append(node("p", "Commands are recorded, never run by Settings. Quote arguments containing spaces; shell expansions are not evaluated."));
  readers.push(result => {const checks = rows.filter(row => !row.removed).map(({name, command, phase, original}) => ({...original, name: name.value.trim(), command: command.value === commandText(original.command) ? original.command : commandArgs(command.value), phase: phase.value})); if (JSON.stringify(checks) !== JSON.stringify(current.values.checks)) result.checks = checks;});
}
function renderSync(parent, advanced) {
  const policy = current.values.status_sync;
  const resource = resourceControl(parent, "project_board", "Board");
  help(resource.input, "Configure this board once. Synchronization uses the same connection.");
  const title = node("p"); title.id = "board-name"; parent.append(title);
  const status = node("p"); status.id = "board-status"; status.className = "settings-hint"; parent.append(status);
  const discover = node("button", "Read board details"); discover.type = "button"; discover.id = "discover-board"; parent.append(discover);
  const enabled = checkbox(parent, "sync-enabled", "Synchronize status", policy.mode !== "disabled");
  const mappings = node("div"); mappings.id = "sync-mappings"; mappings.className = "settings-grid"; parent.append(mappings);
  const advancedGroup = node("section"); advancedGroup.append(node("h3", "Synchronization")); advanced.append(advancedGroup);
  const mode = field(advancedGroup, "sync-mode", "When synchronization fails", policy.mode === "required" ? "required" : "advisory", "text", [["advisory", "Report and continue"], ["required", "Block the transition"]]);
  help(mode, "Required policy blocks the scoped lifecycle transition when synchronization cannot be verified.");
  const manual = node("details"); manual.id = "board-manual"; manual.append(node("summary", "Manual board connection · fallback")); advancedGroup.append(manual);
  manual.append(node("p", "Use existing connection IDs only when board details cannot be read. GitHub Projects v2 is supported. Existing membership is required; Settings never adds it."));
  const project = field(manual, "sync-project-id", "Project ID", policy.project_id || "");
  const statusField = field(manual, "sync-field-id", "Status field ID", policy.field_id || "");
  const optionFields = {};
  for (const [state, label] of Object.entries(states)) optionFields[state] = field(manual, "sync-option-" + state, label + " status ID", policy.options[state] || "");
  const controls = {}; let manualDecision; let metadata = current.board_details, selected = clone(policy), lastMode = policy.mode === "required" ? "required" : "advisory";
  function manualValues() {return {project_id: project.value.trim() || null, field_id: statusField.value.trim() || null, options: Object.fromEntries(Object.entries(optionFields).map(([key, control]) => [key, control.value.trim()]))};}
  const confirm = node("button", "Use this connection"); confirm.type = "button"; confirm.id = "confirm-board";
  confirm.addEventListener("click", () => {
    const values = manualValues(), url = resource.input.value.trim();
    if (!url || !values.project_id || !values.field_id || Object.values(values.options).some(value => !value) || new Set(Object.values(values.options)).size !== 5) {message("Provide this board’s exact project, field and five distinct status IDs", true); return;}
    manualDecision = {url, ...values}; invalidate(); message("Manual connection ready for review. These supplied IDs have not been discovered or access-verified.");
  }); manual.append(confirm);
  function renderMappings() {
    mappings.replaceChildren();
    if (metadata) {
      title.textContent = metadata.title + " · " + metadata.field.name;
      friendlyStatuses = Object.fromEntries(metadata.field.options.map(option => [option.id, option.name]));
    }
    if (metadata) for (const [state, label] of Object.entries(states)) {
      const options = metadata.field.options.map(option => [option.id, option.name]);
      // An absent mapping remains an explicit choice; never infer from names.
      const saved = selected.options[state] || "", missing = saved && !options.some(([id]) => id === saved);
      controls[state] = field(mappings, "sync-" + state, label, saved, "text", [["", "Choose a status"], ...(missing ? [[saved, "Previously configured status · unavailable"]] : []), ...options]);
      if (missing) {help(controls[state], "The observed field no longer contains this saved status. Choose an available status."); controls[state].setAttribute("aria-invalid", "true");}
    } else mappings.append(node("p", "Read board details for named status choices. Saved mappings are preserved; manual setup is available in Advanced."));
    relevance();
  }
  function relevance() {
    mappings.hidden = !enabled.checked; mode._settingsRow.hidden = !enabled.checked;
    manual.hidden = Boolean(metadata); advancedGroup.hidden = !enabled.checked && Boolean(metadata);
    discover.disabled = !resource.input.value.trim();
  }
  enabled.addEventListener("change", relevance);
  resource.input.addEventListener("input", () => {
    metadata = undefined; title.textContent = ""; status.textContent = "";
    // A changed URL cannot inherit another board's IDs. Preserve saved policy
    // while synchronization is off; enabling requires the newly resolved board.
    selected = clone(policy); renderMappings(); invalidate();
  });
  discover.addEventListener("click", async () => {
    try {
      const data = await api("board-discover", {url: resource.input.value.trim(), authorize_read: true});
      if (data.field.options.length < 5) throw new Error("This field has fewer than five statuses; distinct lifecycle mappings cannot be configured");
      metadata = data; title.textContent = data.title + " · " + data.field.name;
      status.textContent = "Board details read. Review mappings before saving."; status.className = "settings-hint";
      const same = selected.project_id === data.project_id && selected.field_id === data.field.id;
      selected = {...policy, provider: data.provider, project_id: data.project_id, field_id: data.field.id, options: same ? {...selected.options} : {}};
      renderMappings(); invalidate();
    } catch (error) {metadata = undefined; status.textContent = error.message; status.className = "settings-hint problem-text"; renderMappings();}
  });
  renderMappings();
  readers.push(result => {
    const pointer = resource.value(), url = typeof pointer === "string" ? pointer : pointer?.url;
    let value = clone(policy);
    const supplied = manualValues(), manualAccepted = equal(manualDecision, {url, ...supplied});
    const manualChanged = supplied.project_id !== policy.project_id || supplied.field_id !== policy.field_id || Object.keys(states).some(key => supplied.options[key] !== (policy.options[key] || ""));
    if (metadata && enabled.checked && Object.values(controls).some(control => !metadata.field.options.some(option => option.id === control.value))) throw new Error("Choose existing statuses from the observed board field");
    if (metadata) value = {...selected, options: enabled.checked ? Object.fromEntries(Object.entries(controls).map(([key, control]) => [key, control.value])) : {...selected.options}};
    else if (manualAccepted) value = {...policy, provider: "github-projects-v2", ...supplied};
    else if (manualChanged) throw new Error("Use this connection to confirm edited manual IDs before reviewing");
    if (enabled.checked && (!url || !value.project_id || !value.field_id || Object.keys(states).some(key => !value.options[key]))) throw new Error("Read board details or complete Advanced connection setup before enabling synchronization");
    const previousURL = typeof resource.existing === "string" ? resource.existing : resource.existing?.url;
    const bound = Boolean(resource.existing?.url && resource.existing.url === url && resource.existing.provider === policy.provider && resource.existing.project_id === policy.project_id);
    if (enabled.checked && !bound && !metadata && !manualAccepted) throw new Error("Read details or explicitly confirm the connection for this board before enabling synchronization");
    if (enabled.checked) {lastMode = mode.value; value.mode = lastMode;} else value.mode = "disabled";
    if (!equal(value, policy)) result.status_sync = value;
    let destination = pointer;
    if (url && value.project_id && (metadata || bound || manualAccepted)) destination = {url, provider: value.provider, project_id: value.project_id};
    if (JSON.stringify(destination) !== JSON.stringify(resource.existing)) result.resources = {...result.resources, project_board: destination ?? null};
  });
}
function render(data) {
  current = data; readers = []; labels = {}; friendlyStatuses = {}; activePolicyScope = false; activePolicyBusy = false;
  byId("save").hidden = false; byId("reload").hidden = false;
  authLocked = false;
  byId("recovery").hidden = data.status !== "recovery_required";
  if (data.status !== "configuration") {message(data.reason, data.status === "recovery_required"); byId("locked").hidden = data.status === "recovery_required"; byId("settings").hidden = true; return;}
  if (!["project", "contributor"].includes(data.authorization_scope)) {byId("settings").hidden = true; byId("locked").hidden = false; message("Authorize project Settings to apply changes to current and future work."); return;}
  byId("locked").hidden = true; byId("settings").hidden = false; byId("groups").hidden = false; byId("groups").replaceChildren(); byId("advanced-fields").replaceChildren();
  const advanced = byId("advanced-fields");
  byId("advanced").hidden = data.authorization_scope === "contributor";
  if (data.authorization_scope === "contributor") {
    renderReviewPolicy(section("Workflow"), data.values.review_policy, data.active_review_policies || [], true);
    rememberContext(); showAccess("editing"); message("FlightCheck · Contributor settings"); return;
  }
  const project = section("Project");
  const browserSettings = checkbox(project, "browser_settings_enabled", "Enable browser Settings", data.values.browser_settings_enabled !== false);
  help(browserSettings, "Turning this off disables Settings for everyone. Re-enable it in .flightcheck/project.json through the documented validated configuration-file procedure.");
  readers.push(result => {if (browserSettings.checked !== (data.values.browser_settings_enabled !== false)) result.browser_settings_enabled = browserSettings.checked;});
  renderResources(project);
  if (Array.isArray(data.card_theme_choices) && data.card_theme_choices.length) {
    const theme = simple(section("Appearance"), "card_theme", "Theme", "text", data.card_theme_choices);
    const [system, standard, ...named] = Array.from(theme.children);
    const bundled = node("optgroup");
    bundled.label = "Omarchy themes";
    bundled.append(...named);
    theme.replaceChildren(system, standard, bundled);
    theme.value = data.values.card_theme;
    help(theme, "System default follows a supported palette on the machine running FlightCheck. Default uses FlightCheck’s built-in dark appearance. Named themes stay selected across system changes.");
  }
  renderSync(section("Project board"), advanced);
  const workflow = section("Workflow"); renderReviewPolicy(workflow, data.values.review_policy, data.active_review_policies || []);
  const activation = checkbox(workflow, "activation", "Use FlightCheck by default for coding work", data.values.activation === "default-for-coding"); help(activation, "Leave off to opt in for each task.");
  readers.push(result => {const value = activation.checked ? "default-for-coding" : "opt-in"; if (value !== data.values.activation) result.activation = value;});
  renderChecks(workflow); simple(workflow, "preview", "UI preview instructions", "textarea");
  const checkout = section("Checkout & Cleanup"), policy = data.values.checkout_policy;
  const mode = field(checkout, "checkout-mode", "Checkout choice", policy.mode, "text", [["native-choice", "Native choice (default)"], ["worktree-required", "Require a separate worktree"]]);
  const fallback = checkbox(checkout, "checkout-fallback", "Allow Git fallback when native checkout creation is unavailable", policy.git_fallback);
  const prefix = field(checkout, "checkout-prefix", "Branch prefix", policy.branch_prefix || "");
  const protectedBranches = field(checkout, "protected_branches", "Additional protected branches", data.values.protected_branches.filter(branch => branch !== data.values.default_branch).join(", ")); help(protectedBranches, "Default branch " + data.values.default_branch + " is always protected. Add other shared branches, separated by commas.");
  readers.push(result => {const value = {...policy, mode: mode.value, git_fallback: fallback.checked}; if (prefix.value.trim()) value.branch_prefix = prefix.value.trim(); else if (policy.branch_prefix) value.branch_prefix = null; if (JSON.stringify(value) !== JSON.stringify(policy)) result.checkout_policy = value; const branches = [...new Set(protectedBranches.value.split(",").map(s => s.trim()).filter(Boolean).concat(data.values.default_branch))].sort(); if (JSON.stringify(branches) !== JSON.stringify(data.values.protected_branches)) result.protected_branches = branches;});
  checkout.append(node("h3", "Automatic cleanup"));
  const cleanup = {};
  for (const [key, label] of [["local_branches", "Verified merged local branches"], ["remote_branches", "Verified merged actual remote branches"], ["temporary_worktrees", "Verified merged temporary worktrees"]]) cleanup[key] = checkbox(checkout, "cleanup-" + key, label, data.values.cleanup_policy[key]);
  checkout.append(node("p", "Each flight captures exact cleanup grants. Mandatory preservation and checkout protections always apply."));
  readers.push(result => {const value = {...data.values.cleanup_policy}; for (const [key, control] of Object.entries(cleanup)) value[key] = control.checked; if (JSON.stringify(value) !== JSON.stringify(data.values.cleanup_policy)) result.cleanup_policy = value;});
  const delivery = section("Evidence & Delivery"); simple(delivery, "evidence_dir", "Private evidence location"); help(byId("field-evidence_dir"), "Private host path for check/review proof; enter its existing path directly. Project browsing is for project resources."); delivery.append(node("p", "Minor follow-ups use the main tracker unless overridden in Advanced."));
  simple(delivery, "review_client", "Review client", "text", [["", "Choose a client"], ["Codex", "Codex"], ["Claude", "Claude"]]);
  simple(delivery, "delivery", "Delivery policy", "text", [["Reviewed pull request; merge after required approval", "Pull request and approved merge"], ["Prepare review only; no provider writes", "Prepare review only"]]);
  const customNits = checkbox(advanced, "nit-override", "Use a separate minor-follow-up location", data.values.nit_tracker !== null && data.values.nit_tracker !== undefined);
  const nitLocation = field(advanced, "nit_tracker", "Minor-follow-up override", data.values.nit_tracker || "");
  locationActions(nitLocation, "nit_tracker", "any");
  function nitVisibility() {nitLocation._settingsRow.hidden = !customNits.checked;}
  customNits.addEventListener("change", nitVisibility); nitVisibility();
  readers.push(result => {const value = customNits.checked ? nitLocation.value.trim() : null; if (customNits.checked && !value) throw new Error("Choose a minor-follow-up override or use the main tracker"); if (value !== data.values.nit_tracker) result.nit_tracker = value;});
  simple(advanced, "reviewer_access", "Reviewer access", "textarea"); simple(advanced, "policy_reference", "Workflow instructions"); locationActions(byId("field-policy_reference"), "policy_reference", "file");
  advanced.append(node("p", "Workflow instructions governs development and delivery; the style guide covers coding conventions. Runtime requirements describe needed tools; the pinned executable is shown under Details."));
  const runtimes = field(advanced, "required_runtimes", "Required runtimes", (data.values.required_runtimes || []).join("\n"), "textarea"); help(runtimes, "One existing runtime requirement per line. Settings does not install or execute runtimes.");
  readers.push(result => {const value = runtimes.value.split("\n").map(row => row.trim()).filter(Boolean); if (JSON.stringify(value) !== JSON.stringify(data.values.required_runtimes || [])) result.required_runtimes = value;});
  byId("capabilities").textContent = "Runtime validation: " + data.runtime.status + ". Configuration decisions and validation are retained internally.";
  byId("provenance").replaceChildren();
  for (const [key, meta] of Object.entries(data.values._flightcheck?.fields || {})) {const detail = node("p", key + ": " + meta.source + " · " + meta.scope + " · " + (meta.confirmed ? "confirmed" : "suggestion") + " · validation: " + meta.last_validation.status + " (" + meta.last_validation.validator + ")"); byId("provenance").append(detail);}
  const suggestions = Object.entries(data.values._flightcheck?.fields || {}).filter(([key, meta]) => !meta.confirmed && (key.startsWith("resources.") || ["activation", "checks", "preview", "checkout_policy", "cleanup_policy", "review_policy", "status_sync", "required_runtimes", "evidence_dir", "review_client", "reviewer_access", "delivery", "nit_tracker", "policy_reference"].includes(key))).map(([key]) => key);
  if (suggestions.length) {
    const confirm = checkbox(byId("provenance"), "confirm-suggestions", "Confirm displayed suggestions", false);
    readers.push(result => {if (confirm.checked) for (const key of suggestions) {if (key.startsWith("resources.")) {const name = key.slice(10); result.resources = {[name]: data.values.resources[name], ...result.resources};} else if (!(key in result)) result[key] = data.values[key];}});
  }
  rememberContext(); showAccess("editing"); message("Changes apply to this project. Active work adopts applicable changes at its next safe boundary.");
}
async function reload() {render(await api("read"));}
function changes() {const result = {}; for (const reader of readers) reader(result); if (!Object.keys(result).length) throw new Error("Change a value before saving"); return result;}
function invalidate() {}
function action(id, fn) {byId(id).addEventListener("click", async () => {try {await fn();} catch (error) {invalidate(); message(error.message, true); byId("message").focus();}});}
async function saveChanges(update) {
  if (saving || checkingSave || authLocked || pendingApply) return;
  saving = true; formState(); message("Saving changes…");
  let applying = false;
  try {
    const result = await api("preview", {changes: update, expected_revision: current.revision});
    pendingApply = {plan_id: result.plan_id, target_revision: result.target_revision, project: context.project, disable: update.browser_settings_enabled === false}; applying = true; formState();
    await api("apply", {plan_id: result.plan_id}); pendingApply = undefined; location.assign("../");
  } catch (error) {
    if (!applying || !error.uncertain) pendingApply = undefined;
    message(pendingApply ? "The last save result is unknown. Your draft is kept. Check its result before submitting again." : error.message, true); byId("message").focus();
  } finally {saving = false; formState();}
}
byId("settings").addEventListener("submit", async event => {
  event.preventDefault(); if (saving || checkingSave || authLocked || pendingApply || disableUpdate || activePolicyScope || activePolicyBusy) return;
  try {
    const update = changes();
    if (update.browser_settings_enabled === false) {disableUpdate = update; byId("disable-settings-confirmation").hidden = false; formState(); byId("confirm-disable-settings").focus(); return;}
    await saveChanges(update);
  } catch (error) {message(error.message, true); byId("message").focus();}
});
action("confirm-disable-settings", async () => {
  if (!disableUpdate || authLocked || saving || pendingApply) return;
  const update = disableUpdate; disableUpdate = undefined; byId("disable-settings-confirmation").hidden = true;
  await saveChanges(update);
});
action("cancel-disable-settings", async () => {disableUpdate = undefined; byId("disable-settings-confirmation").hidden = true; formState(); message("Disable cancelled. Your draft is kept and has not been saved.");});
action("check-save-result", async () => {
  if (!pendingApply || saving || checkingSave) return;
  if (authLocked && !pendingApply.disable) {message("Renew editing first, then check the last save. Your draft is kept.", true); return;}
  const pending = pendingApply, editor = {capability, context, expires: navigationExpires};
  const check = {pending, plan: pending.plan_id}; checkingSave = check; formState();
  const ownsResult = () => checkingSave === check && pendingApply === pending;
  const sameEditor = () => capability === editor.capability && context === editor.context;
  let protectedRequest = false;
  try {
    if (pending.disable) {
      // A successful disable closes every Settings endpoint. Ordinary Status
      // can still attest this exact preview without granting editing access.
      const response = await fetch("../status.json", {credentials: "omit", cache: "no-store"});
      if (!ownsResult()) return;
      const status = await response.json();
      if (!ownsResult()) return;
      if (response.ok && typeof pending.target_revision === "string" && pending.target_revision && status.project === pending.project && status.configuration_revision === pending.target_revision && status.browser_settings_enabled === false && status.configuration_pending === false) {
        pendingApply = undefined; location.assign("../"); return;
      }
      const editingContext = sameEditor() && editor.capability && validContext(editor.context) && editor.context.project === pending.project && editor.expires > Date.now();
      if (!(response.ok && status.project === pending.project && status.browser_settings_enabled === true && status.configuration_pending === false && typeof status.configuration_revision === "string" && status.configuration_revision && editingContext)) {
        message("The last save is still unresolved. Your draft is kept; no second save has been sent.", true); return;
      }
    }
    protectedRequest = true;
    // Capture the credential as well as the plan. An old response or error
    // cannot clear a newer pending Save or replace a renewed editing context.
    const result = await request("reconcile", {plan_id: check.plan}, editor.capability, editor.context);
    if (!ownsResult() || !sameEditor()) return;
    if (result.status === "applied") {pendingApply = undefined; location.assign("../");}
    else if (result.status === "not_applied") {pendingApply = undefined; showAccess("editing"); message("The last save was not applied. Your draft is kept; review it before saving again.");}
    else message("The last save is still unresolved. Your draft is kept; no second save has been sent.", true);
  } catch (error) {
    if (!ownsResult() || protectedRequest && !sameEditor()) return;
    if (protectedRequest) {
      if (error.status === 403) accessFailure(error);
      else if (!error.status && metadata) showAccess("transport_interrupted");
    }
    message("The last save is still unresolved. Your draft is kept; no second save has been sent.", true);
  } finally {
    if (checkingSave === check) {checkingSave = undefined; formState();}
  }
});
action("enable-editing", askEditingConfirmation);
action("reconnect-editing", recoverBrowserContext);
action("check-connection", checkConnection);
action("confirm-editing", grantEditing);
action("cancel-editing", async () => {confirmation = undefined; byId("editing-confirmation").hidden = true; showAccess(accessMode); message("Editing confirmation cancelled. Your draft is kept.");});
action("browse-up", async () => {try {await showFolder(picker.parent);} catch (error) {byId("browse-message").textContent = error.message;}});
action("browse-select", async () => {try {await choosePath(picker.selection);} catch (error) {byId("browse-message").textContent = error.message;}});
action("browse-clear", async () => {pickerSelection(null, null);});
action("browse-cancel", closePicker);
byId("resource-browser").addEventListener("cancel", event => {event.preventDefault(); closePicker();});
action("reload", async () => {location.assign("../");}); action("recover", async () => {await api("recover", {}); await reload();});
action("audit", async () => {
  const report = await api("audit", {remote: byId("audit-remote").checked}); byId("audit-report").textContent = JSON.stringify(report, null, 2); byId("audit-destinations").replaceChildren();
  const seen = new Set(); function links(value, path) {if (typeof value === "string" && !seen.has(value)) {seen.add(value); destination(byId("audit-destinations"), path, value);} else if (value && typeof value === "object") for (const [key, item] of Object.entries(value)) links(item, path + "." + key);}
  links(report, "Audit destination"); byId("audit-report").focus();
});
action("forget-settings", async () => {if (capability) await api("revoke", {}); forgetContext(); capability = undefined; owner = readOwner(); showAccess("editing_revoked"); message("Editing session cleared. Your draft is kept; confirm renewal to edit again.");});
if (typeof window !== "undefined") {
  const recheck = async () => {if (typeof document.visibilityState === "string" && document.visibilityState === "hidden") return; if (!metadata) return; try {await readMetadata(); if (metadata.browser_settings_enabled === false) showAccess("browser_settings_disabled"); else if (capability) await api("read");} catch (error) {if (error.status === 403) showAccess(error.state || "context_missing");}};
  window.addEventListener("pageshow", recheck); window.addEventListener("online", recheck); document.addEventListener?.("visibilitychange", recheck);
}
if (capability && !browserEditor && context.task === taskFromPath && validContext(context)) reload().catch(error => {message(error.message, true); if (error.status === 403) initializeAccess();});
else initializeAccess();
