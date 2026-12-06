// Runs the view's script against a fake host: one watch, three events, then a fourth; prints the host's ui/message calls as JSON.
const fs = require("fs"), vm = require("vm");
const html = fs.readFileSync(process.argv[2], "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const mode = process.argv[3] || "accept";
const els = {}, listeners = {}, sent = [], log = [];
const el = (id) => (els[id] = els[id] || { textContent: "", children: [], appendChild(c) { this.children.push(c.textContent); }, addEventListener() {} });
let queue = [1, 2, 3, 4].map((n) => ({ eventId: "evt_" + n, turn: n, text: "wake " + n }));
let turns = 0;
const win = {
  parent: { postMessage(m) {
    sent.push(m);
    if (m.method === "ui/initialize") setImmediate(() => win.deliver({ jsonrpc: "2.0", id: m.id, result: { hostCapabilities: mode === "nocap" ? {} : { experimental: { "openai/message": {} } } } }));
    else if (m.method === "tools/call" && m.params.name === "buzz_watch_poll") {
      const wake = turns < 3 ? queue.shift() : null; if (wake) turns++;
      setImmediate(() => win.deliver({ jsonrpc: "2.0", id: m.id, result: { structuredContent: { wake, stopped: false, turns } } }));
    } else if (m.method === "ui/message") {
      log.push(m.params);
      setImmediate(() => win.deliver(mode === "refuse" ? { jsonrpc: "2.0", id: m.id, error: { code: -32000, message: "user gesture required" } } : { jsonrpc: "2.0", id: m.id, result: {} }));
    }
  } },
  addEventListener(t, f) { listeners[t] = f; },
  deliver(data) { listeners.message({ data }); },
};
let ticks = null;
const ctx = { window: win, document: { getElementById: el, createElement: () => ({ textContent: "" }) }, setInterval: (f) => { ticks = f; return 1; }, clearInterval() {}, setImmediate, Promise, Error, console };
vm.createContext(ctx);
vm.runInContext(script, ctx);
(async () => {
  await new Promise((r) => setImmediate(r));
  win.deliver({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: { watch: "tok", turnCap: 3 } } });
  for (let i = 0; i < 5; i++) { await ticks(); await new Promise((r) => setTimeout(r, 5)); }
  console.log(JSON.stringify({ messages: log, notes: els.t.children, status: els.s.textContent }));
})();
