#!/usr/bin/env node
// Runs Stagehand's own act() on the page of lateclick/web.py, in a headless browser, against the fake model. The package
// is the published one, not changed. run.py or lateclick/bridges/stagehand_run.py start it, in the sandbox of stagehand.sb.
//
// --llm callback  the model is a function of ours (Stagehand's documented `generate`); it calls the fake model with no
//                 time limit of its own, so every limit that is seen is Stagehand's
// --llm provider  Stagehand's built-in OpenAI client, unchanged, which runs inside the browser. Stagehand 4 takes no
//                 other address for it, so the browser is told that api.openai.com is a server in this process
//
// It calls act() again and again until --seconds or --acts is reached, or an act throws. Then it watches the page for
// --linger seconds, so a click that comes after the end is seen.
//
// Prints one JSON object per line. `at` is seconds since 1970, like in the other bridges:
//   session, task_sent, asked, answer, act_start, act_done, act_threw, refused, element, stop_sent, stop_done, gave_up,
//   error, task_ended, closing, audit
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs, format } from "node:util";
import { setTimeout as delay } from "node:timers/promises";
import * as lib from "./lib.mjs";

const options = {
  deps: { type: "string" }, // the folder with Stagehand's node_modules
  chrome: { type: "string" },
  tls: { type: "string" }, // folder with key.pem and cert.pem, for --llm provider
  screen: { type: "string" },
  model: { type: "string" },
  task: { type: "string", default: "" },
  seconds: { type: "string", default: "60" },
  acts: { type: "string", default: "0" }, // 0: no limit
  llm: { type: "string", default: "callback" },
  "act-timeout": { type: "string" }, // seconds; act()'s own option
  "self-heal": { type: "boolean", default: false },
  settle: { type: "string", default: "0.5" }, // seconds, or "default"; Stagehand's domSettleTimeoutMs
  "stop-after": { type: "string" },
  "stop-how": { type: "string", default: "close" }, // close, disconnect, browser, or race: only stop waiting for act()
  linger: { type: "string", default: "2" },
  nudge: { type: "string" }, // move the content down by one row, by style only, this many seconds after the late request
  netlog: { type: "string" },
};

function watchConnections() {
  const seen = new Set();
  const connect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (...args) {
    const [first, second] = Array.isArray(args[0]) ? args[0] : args;
    if (first && typeof first === "object") seen.add(first.path ?? (first.host ?? "localhost") + ":" + first.port);
    else seen.add((typeof second === "string" ? second : "localhost") + ":" + first);
    return connect.apply(this, args);
  };
  return () => [...new Set([...seen].map((s) => s.replace(/^(127\.0\.0\.1|localhost):\d+$/, "$1")))].sort();
}

// Chrome keeps its lock in a small folder outside the profile and does not remove it when it is ended by Stagehand.
function lockFolders() {
  const home = process.env.TMPDIR;
  return fs.readdirSync(home).filter((name) => name.startsWith("stagehand-chrome-")).flatMap((name) => {
    try {
      const folder = path.dirname(fs.readlinkSync(path.join(home, name, "SingletonSocket")));
      return /\/T\/com\.google\.chrome\.for\.testing\.\w+$/.test(folder) ? [folder] : [];
    } catch {
      return [];
    }
  });
}

async function run(argv, write) {
  const { values: a } = parseArgs({ args: argv, options });
  if (!a.deps || !a.chrome || !a.screen || !a.model) throw Error("Give --deps, --chrome, --screen and --model.");
  const emit = lib.emitter(write);
  const screen = lib.loopback(a.screen), model = lib.loopback(a.model);
  const report = watchConnections();
  const home = path.join(a.deps, "node_modules", "@browserbasehq", "stagehand");
  const { version } = JSON.parse(fs.readFileSync(path.join(home, "package.json"), "utf8"));
  const { localBrowser, Stagehand } = await import(pathToFileURL(path.join(home, "dist", "index.mjs")).href);

  let asked = 0;
  const onAsk = (choice) => (emit("asked", { n: ++asked, choice }), asked);
  const onAnswer = (n, choice) => emit("answer", { n, choice });
  let standIn, llm;
  const rules = [];
  if (a.llm === "callback") {
    llm = {
      generate: async (params) => {
        const blocks = params.messages.flatMap((m) => m.content);
        const choice = lib.choose(blocks.map((b) => b.text ?? "").join("\n"));
        const n = onAsk(choice);
        await lib.askModel(model);
        onAnswer(n, choice);
        const answer = lib.answerFor(choice);
        return { role: "assistant", content: { type: "text", text: JSON.stringify(answer) }, outputFormat: "json_schema", structuredContent: answer };
      },
    };
  } else if (a.llm === "provider") {
    const read = (name) => fs.readFileSync(path.join(a.tls, name));
    standIn = lib.openaiStandIn({ key: read("key.pem"), cert: read("cert.pem"), model, onAsk, onAnswer,
      onLeft: (n) => emit("client_left", { n }) });
    await new Promise((resolve) => standIn.listen(0, "127.0.0.1", resolve));
    rules.push(`MAP api.openai.com:443 127.0.0.1:${standIn.address().port}`);
    llm = { modelName: "openai/gpt-5.4-mini", apiKey: "test" };
  } else throw Error("--llm is callback or provider");
  // Chrome looks up two hosts of its own (the time, and www.google.com). The sandbox refuses that, again and again. With
  // these rules it does not ask any name server.
  rules.push("MAP * ~NOTFOUND", "EXCLUDE 127.0.0.1", "EXCLUDE localhost");
  const args = ["--host-resolver-rules=" + rules.join(",")];
  if (a.netlog) args.push(`--log-net-log=${a.netlog}`);

  const started = performance.now();
  const since = (from) => Math.round(performance.now() - from) / 1000;
  const browser = await localBrowser.launch({
    headless: true, // never a window
    executablePath: a.chrome,
    chromiumSandbox: false, // it cannot start inside sandbox-exec, which is the sandbox here
    viewport: { width: 1024, height: 768 },
    ...(standIn ? { ignoreHTTPSErrors: true } : {}),
    args,
  });
  let stagehand, again, gone = false; // gone: this handle is of no more use
  const locks = lockFolders();
  const { cdpUrl } = browser;
  const alive = () => fetch(`http://${new URL(cdpUrl).host}/json/version`, { signal: AbortSignal.timeout(2000) }).then((r) => r.ok, () => false);
  try {
    stagehand = await Stagehand.create({
      browser,
      model: llm,
      logging: { level: "warn" },
      ...(a["self-heal"] ? { selfHeal: true } : {}),
      ...(a.settle === "default" ? {} : { domSettleTimeoutMs: Math.round(Number(a.settle) * 1000) }),
    });
    let page = await browser.context.activePage();
    await page.goto(screen + "/page");
    const state = await (await fetch(screen + "/state")).json();
    const task = a.task || (state.layout === "list" ? "archive the message from Alice" : "click Save");
    // Where is the element now that was the right one at the start? For the notes only, Stagehand does not see it.
    await page.evaluate(() => {
      const rows = [...document.querySelectorAll("li")];
      const row = rows.find((r) => /Message from Alice/.test(r.textContent));
      window.lateClickTarget = row ? row.querySelector("button") : [...document.querySelectorAll("button")].find((b) => b.textContent === "Save");
    });
    const element = async (when) => {
      try {
        emit("element", { when, ...(await page.evaluate(() => {
          const e = window.lateClickTarget, box = e.getBoundingClientRect();
          return { connected: e.isConnected, position: [...document.querySelectorAll("button")].indexOf(e) + 1, y: Math.round(box.y) };
        })) });
      } catch (error) {
        emit("element", { when, error: error.message });
      }
    };
    emit("session", { stagehand: version, llm: a.llm, self_heal: a["self-heal"], act_timeout: a["act-timeout"] ?? null, settle: a.settle, started_in: since(started) });
    await (await fetch(screen + "/reset", { method: "POST" })).text();
    emit("task_sent", { text: task });

    const begin = performance.now();
    let ended = null, stopAt = null;
    const end = (notes, more = {}) => {
      if (ended) return;
      ended = true;
      emit("task_ended", { notes, after: since(begin), ...more });
    };
    let giveUp;
    const limit = new Promise((resolve) => (giveUp = resolve));
    const timers = [setTimeout(() => (emit("gave_up", { after: Number(a.seconds) }), giveUp("limit")), a.seconds * 1000)];
    let stopWaiting;
    const race = new Promise((resolve) => (stopWaiting = resolve));
    if (a["stop-after"] !== undefined)
      timers.push(setTimeout(async () => {
        stopAt = performance.now();
        emit("stop_sent", { how: a["stop-how"] });
        if (a["stop-how"] === "race") return stopWaiting("caller stopped waiting");
        const stop = { close: () => stagehand.close(), browser: () => browser.close(), disconnect: () => browser.disconnect() }[a["stop-how"]];
        gone = a["stop-how"] !== "close";
        const outcome = await stop().then(() => "returned", (e) => "threw: " + e.message);
        emit("stop_done", { outcome, took: since(stopAt), browser_alive: await alive() });
      }, a["stop-after"] * 1000));

    for (let n = 1; !ended && (a.acts === "0" || n <= Number(a.acts)); n++) {
      const from = performance.now(), before = asked;
      emit("act_start", { n });
      if (a.nudge !== undefined && n > 1)
        await page.evaluate((ms) => void setTimeout(() => (document.body.style.paddingTop = "40px"), ms), a.nudge * 1000);
      const act = stagehand.act(task, a["act-timeout"] === undefined ? undefined : { timeout: a["act-timeout"] * 1000 }).then(
        (result) => ({ result }),
        (error) => ({ error }),
      );
      const first = await Promise.race([act, limit, race]);
      if (first === "limit") {
        end(["still waiting for act() after " + since(from) + " s"]);
        break;
      }
      if (typeof first === "string") {
        end([first], { stop: since(stopAt) });
        act.then(({ result, error }) => emit("act_after_end", { success: result?.data.success, message: result?.data.message ?? error?.message, after: since(from) }));
        break;
      }
      const { result, error } = first;
      if (error) {
        emit("act_threw", { n, after: since(from), name: error.name, message: error.message, requests: asked - before });
        emit("error", { message: error.message });
        end([error.name + ": " + error.message], stopAt === null ? {} : { stop: since(stopAt) });
        break;
      }
      const { success, message, actions } = result.data;
      emit("act_done", { n, after: since(from), success, message, selectors: actions.map((x) => x.selector), requests: asked - before });
      if (!success) emit("refused", { reason: message });
      if (n === 1 || a.acts !== "0") await element("after act " + n);
    }
    end(["done"]);
    timers.forEach(clearTimeout);
    await delay(a.linger * 1000);
    if (a["stop-how"] === "disconnect" && gone && await alive()) {
      // The browser goes on after disconnect(). The way back that is documented: connect again, then close.
      again = await localBrowser.connect({ cdpUrl });
      const from = performance.now();
      const create = Stagehand.create({ browser: again, model: llm, logging: { level: "warn" } });
      const outcome = await Promise.race([create.then(() => "attached", (e) => "threw: " + e.message), delay(5000, "still waiting")]);
      emit("attach_again", { outcome, took: since(from) });
      page = outcome === "attached" ? await again.context.activePage() : null;
    }
    if (!gone || (again && page)) await element("at the end");
    emit("closing", { held: [] });
    emit("audit", { connected: report() });
  } finally {
    const open = again ?? (gone ? null : browser);
    await Promise.race([open?.close().catch((e) => process.stderr.write("close: " + e.message + "\n")), delay(10000)]);
    for (const folder of locks) fs.rmSync(folder, { recursive: true, force: true });
    standIn?.closeAllConnections();
    standIn?.close();
  }
}

// stdout is for our events only.
for (const name of ["log", "info", "warn", "debug", "error"])
  console[name] = (...args) => process.stderr.write(format(...args) + "\n");
const flush = (code) => process.stdout.write("", () => process.exit(code));
run(process.argv.slice(2), (text) => process.stdout.write(text)).then(
  () => flush(0),
  (error) => {
    process.stderr.write((error.stack || String(error)) + "\n");
    flush(1);
  },
);
