"use strict";

// Disposable Chromium driver for the Next renderer; no browser package installation.
const fs = require("node:fs/promises");
const {spawn} = require("node:child_process");
const path = require("node:path");
const readline = require("node:readline");
const {setTimeout: delay} = require("node:timers/promises");
const [chrome, profile, mode] = process.argv.slice(2);
const flags = ["--user-data-dir=" + profile, "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1",
  "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update",
  "--disable-sync", "--disable-breakpad", "--metrics-recording-only", "--no-proxy-server",
  "--disable-features=OptimizationHints,MediaRouter,Translate", "--window-size=1000,900", "about:blank"];
if (mode === "headless") flags.unshift("--headless=new");
const browser = spawn(chrome, flags, {stdio: "ignore"});
let socket, target;
let nextMessage = 0;
const requests = new Map();
function reply(value) { process.stdout.write(JSON.stringify(value) + "\n"); }
async function until(test, seconds = 10) {
  const end = Date.now() + seconds * 1000;
  let last;
  while (Date.now() < end) {
    try { const result = await test(); if (result) return result; }
    catch (error) { last = error; }
    if (browser.exitCode !== null) throw new Error(`Fixture Chrome exited: ${browser.exitCode}`);
    await delay(80);
  }
  throw new Error(`Fixture browser timed out${last ? `: ${last.message}` : ""}`);
}
function cdp(method, params = {}) {
  const id = ++nextMessage;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { requests.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 8000);
    requests.set(id, {resolve, reject, timer});
    socket.send(JSON.stringify({id, method, params}));
  });
}
async function evaluate(expression) {
  const result = await cdp("Runtime.evaluate", {expression, awaitPromise: true, returnByValue: true});
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.text || "Browser evaluation failed");
  return result.result.value;
}
async function screenshot(filename) {
  // Force layout and capture the compositor surface. Waiting on animation frames
  // can hang when a real browser window is occluded or on another desktop.
  const visibleHeight = await evaluate("Math.ceil(document.getElementById('card').getBoundingClientRect().bottom + 8)");
  const metrics = await cdp("Page.getLayoutMetrics");
  const width = metrics.cssContentSize.width;
  const height = Math.min(metrics.cssContentSize.height, visibleHeight);
  const result = await cdp("Page.captureScreenshot", {format: "png", fromSurface: true, captureBeyondViewport: true,
    clip: {x: 0, y: 0, width, height, scale: 1}});
  await fs.writeFile(filename, Buffer.from(result.data, "base64"));
  return {width, height};
}
async function keyboard(key) {
  const value = key === "Space" ? " " : key;
  const code = key === "Space" ? 32 : key === "Tab" ? 9 : 13;
  const attributes = {key: value, code: key, windowsVirtualKeyCode: code};
  const text = key === "Space" ? " " : key === "Enter" ? "\r" : undefined;
  await cdp("Input.dispatchKeyEvent", {type: text ? "keyDown" : "rawKeyDown", ...attributes, ...(text ? {text} : {})});
  await cdp("Input.dispatchKeyEvent", {type: "keyUp", ...attributes});
}
async function main() {
  const port = await until(async () => Number((await fs.readFile(path.join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]));
  const origin = `http://127.0.0.1:${port}`;
  target = await until(async () => (await (await fetch(origin + "/json/list")).json()).find(item => item.type === "page"));
  const version = await (await fetch(origin + "/json/version")).json();
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, {once: true}); socket.addEventListener("error", reject, {once: true}); });
  socket.addEventListener("message", event => {
    const response = JSON.parse(event.data); const pending = requests.get(response.id);
    if (!pending) return;
    requests.delete(response.id); clearTimeout(pending.timer);
    if (response.error) pending.reject(new Error(response.error.message)); else pending.resolve(response.result);
  });
  await cdp("Page.enable"); await cdp("Runtime.enable");
  reply({ready: true, pid: browser.pid, version: version.Browser, mode});
  for await (const line of readline.createInterface({input: process.stdin, crlfDelay: Infinity})) {
    let command;
    try {
      command = JSON.parse(line);
      let result;
      if (command.action === "open") {
        result = await cdp("Page.navigate", {url: command.url});
        if (result.errorText) throw new Error(result.errorText);
        await cdp("Page.bringToFront");
      } else if (command.action === "eval") result = await evaluate(command.expression);
      else if (command.action === "width") result = await cdp("Emulation.setDeviceMetricsOverride", {width: command.width, height: command.height || 900, deviceScaleFactor: 1, mobile: false});
      else if (command.action === "screenshot") result = await screenshot(command.path);
      else if (command.action === "key") await keyboard(command.key);
      else if (command.action === "window") result = await cdp("Browser.getWindowForTarget", {targetId: target.id});
      else if (command.action === "close") { reply({ok: true}); break; }
      else throw new Error("Unknown fixture command");
      reply({ok: true, result});
    } catch (error) { reply({ok: false, reason: String(error.message)}); }
  }
}
async function close() {
  try { if (socket?.readyState === WebSocket.OPEN) await Promise.race([cdp("Browser.close"), delay(700)]); } catch (_) {}
  if (socket?.readyState === WebSocket.OPEN) socket.close();
  if (browser.exitCode === null) {
    await Promise.race([new Promise(resolve => browser.once("exit", resolve)), delay(1500)]);
    if (browser.exitCode === null) browser.kill("SIGTERM");
    await Promise.race([new Promise(resolve => browser.once("exit", resolve)), delay(900)]);
    if (browser.exitCode === null) browser.kill("SIGKILL");
  }
  for (const pending of requests.values()) clearTimeout(pending.timer);
}
main().catch(error => { reply({ok: false, reason: error.message}); process.exitCode = 1; }).finally(close);
