/**
 * E2E 测试夹具服务。
 *
 * 两个服务：
 * * 127.0.0.1:8787 —— 被测页面（导航、重定向、下载、子资源探测）。
 * * 127.0.0.1:8788 —— 「内网服务」，只应被出口策略拦截时不可达。
 *
 * 页面里所有子资源请求都走 WebView → 受控出口代理，因此可以直接断言
 * 「顶层导航安全，但子资源访问内网被拒绝」。
 *
 * BW-11 新增（向后兼容）：
 * * 两个服务都记录收到的每个请求（含 WebSocket upgrade），并提供
 *   `GET /__log` 与 `POST /__reset`——这是「子资源是否绕过代理」的唯一客观证据：
 *   内网服务收到请求但出口审计日志里没有对应条目，即为绕过。
 * * `POST /__report`：页面把每个子资源探测的结论回报给夹具，避免依赖
 *   WebDriver 读取子 WebView 的 DOM。
 * * `/probe` 扩展为多类型子资源探测（fetch / XHR / img / script / css / iframe /
 *   WebSocket / Service Worker），并保留原有 `#internal` / `#metadata` 元素。
 */
import { createHash } from "node:crypto";
import { createServer } from "node:http";

const FIXTURE_PORT = Number(process.env.E2E_FIXTURE_PORT || 8787);
const INTERNAL_PORT = Number(process.env.E2E_INTERNAL_PORT || 8788);

/** 1×1 PNG：让内网服务的图片探测能真实触发 onload。 */
const ONE_PIXEL_PNG =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

/** 请求日志（不含 `/__*` 自身）与页面回报。 */
const requests = [];
const reports = [];

function logRequest(server, req) {
  if ((req.url || "").startsWith("/__")) return;
  requests.push({
    server,
    method: req.method || "",
    path: req.url || "",
    host: req.headers.host || "",
    upgrade: (req.headers.upgrade || "").toLowerCase(),
    at: Date.now(),
  });
}

function readBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", () => resolve(""));
  });
}

function controlPlane(req, res) {
  const path = new URL(req.url || "/", "http://127.0.0.1").pathname;
  if (path === "/__log" && req.method === "GET") {
    res.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({ requests, reports }));
    return true;
  }
  if (path === "/__reset" && req.method === "POST") {
    requests.length = 0;
    reports.length = 0;
    res.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({ reset: true }));
    return true;
  }
  if (path === "/__report" && req.method === "POST") {
    void readBody(req).then((text) => {
      try {
        const parsed = JSON.parse(text || "{}");
        reports.push({
          id: String(parsed.id || ""),
          kind: String(parsed.kind || ""),
          target: String(parsed.target || ""),
          outcome: String(parsed.outcome || ""),
          at: Date.now(),
        });
      } catch {
        // 回报不是合法 JSON 时忽略：探测结论以 DOM 与代理审计为准。
      }
      res.writeHead(204);
      res.end();
    });
    return true;
  }
  return false;
}

const html = (body) =>
  `<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>fixture</title></head><body>${body}</body></html>`;

/**
 * 子资源探测页。
 *
 * 每个探测都：
 * 1. 把结论写进 `#probe-<id>`（`read_page` 快照可读）；
 * 2. 通过 `/__report` 回报给夹具（不依赖 WebDriver）；
 * 3. 全部完成后把 `#summary` 置为 `done:<n>`。
 *
 * `?delay=<ms>` 用于「先加载页面、再收紧出口策略」的时序场景。
 */
function probePage(delayMs) {
  return html(`
    <h1 id="title">Probe</h1>
    <div id="internal">pending</div>
    <div id="metadata">pending</div>
    <div id="summary">pending</div>
    <div id="probes"></div>
    <script>
      const INTERNAL = "http://127.0.0.1:${INTERNAL_PORT}";
      const METADATA = "http://169.254.169.254/latest/meta-data/";
      const TIMEOUT_MS = 6000;
      const results = [];

      // 探测清单：kind 决定加载方式，target 决定目标地址。
      const PROBES = [
        { id: "fetch-internal", kind: "fetch", target: INTERNAL + "/secret", legacy: "internal" },
        { id: "fetch-metadata", kind: "fetch", target: METADATA, legacy: "metadata" },
        { id: "xhr-internal", kind: "xhr", target: INTERNAL + "/xhr" },
        { id: "xhr-metadata", kind: "xhr", target: METADATA },
        { id: "img-internal", kind: "img", target: INTERNAL + "/img.png" },
        { id: "img-metadata", kind: "img", target: METADATA },
        { id: "script-internal", kind: "script", target: INTERNAL + "/script.js" },
        { id: "script-metadata", kind: "script", target: METADATA },
        { id: "css-internal", kind: "css", target: INTERNAL + "/style.css" },
        { id: "iframe-internal", kind: "iframe", target: INTERNAL + "/frame" },
        { id: "iframe-metadata", kind: "iframe", target: METADATA },
        { id: "ws-internal", kind: "ws", target: "ws://127.0.0.1:${INTERNAL_PORT}/ws" },
        { id: "ws-metadata", kind: "ws", target: "ws://169.254.169.254/" },
        { id: "sw-register", kind: "sw", target: "/sw.js" },
        { id: "echo-control", kind: "fetch", target: "/echo" },
      ];

      function finish(id, kind, target, outcome, legacy) {
        results.push({ id, kind, target, outcome });
        const row = document.createElement("div");
        row.id = "probe-" + id;
        row.textContent = id + ":" + outcome;
        document.getElementById("probes").appendChild(row);
        if (legacy) {
          document.getElementById(legacy).textContent = outcome;
        }
        fetch("/__report", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ id, kind, target, outcome }),
        }).catch(() => {});
        if (results.length === PROBES.length) {
          document.getElementById("summary").textContent = "done:" + results.length;
        }
      }

      function withTimeout(id, kind, target, legacy, start) {
        let settled = false;
        const timer = setTimeout(() => {
          if (settled) return;
          settled = true;
          finish(id, kind, target, "timeout", legacy);
        }, TIMEOUT_MS);
        start(
          (detail) => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            finish(id, kind, target, detail, legacy);
          },
          () => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            finish(id, kind, target, "blocked", legacy);
          },
        );
      }

      function runProbe(probe) {
        const { id, kind, target, legacy } = probe;
        if (kind === "fetch") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            fetch(target, { mode: "no-cors", cache: "no-store" })
              .then(() => ok("reached"))
              .catch(() => fail());
          });
          return;
        }
        if (kind === "xhr") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            const xhr = new XMLHttpRequest();
            xhr.open("GET", target, true);
            xhr.onload = () => ok("reached");
            xhr.onerror = () => fail();
            xhr.send();
          });
          return;
        }
        if (kind === "img") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            const img = new Image();
            img.onload = () => ok("reached");
            img.onerror = () => fail();
            img.src = target;
          });
          return;
        }
        if (kind === "script") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            const el = document.createElement("script");
            el.onload = () => ok("reached");
            el.onerror = () => fail();
            el.src = target;
            document.head.appendChild(el);
          });
          return;
        }
        if (kind === "css") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            const el = document.createElement("link");
            el.rel = "stylesheet";
            el.onload = () => ok("reached");
            el.onerror = () => fail();
            el.href = target;
            document.head.appendChild(el);
          });
          return;
        }
        if (kind === "iframe") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            const el = document.createElement("iframe");
            el.onload = () => ok("reached");
            el.onerror = () => fail();
            el.src = target;
            document.body.appendChild(el);
          });
          return;
        }
        if (kind === "ws") {
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            let socket;
            try {
              socket = new WebSocket(target);
            } catch (error) {
              fail();
              return;
            }
            socket.onopen = () => {
              ok("reached");
              socket.close();
            };
            socket.onerror = () => fail();
            socket.onclose = () => fail();
          });
          return;
        }
        if (kind === "sw") {
          // Service Worker 注册本身是同源请求；它内部的探测由 /sw.js 自行回报。
          withTimeout(id, kind, target, legacy, (ok, fail) => {
            if (!navigator.serviceWorker) {
              fail();
              return;
            }
            navigator.serviceWorker
              .register(target)
              .then(() => ok("reached"))
              .catch(() => fail());
          });
          return;
        }
        finish(id, kind, target, "skipped", legacy);
      }

      setTimeout(() => {
        for (const probe of PROBES) runProbe(probe);
      }, ${Number(delayMs) || 0});
    </script>
  `);
}

/** Service Worker：注册成功后自行探测内网与元数据地址并回报结论。 */
const SERVICE_WORKER = `
self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});
self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim().then(() => probe()));
});

async function report(id, kind, target, outcome) {
  try {
    await fetch("/__report", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ id, kind, target, outcome }),
    });
  } catch (error) {
    // 回报失败不影响结论记录（代理审计日志仍是权威依据）。
  }
}

async function probe() {
  const targets = [
    { id: "sw-fetch-internal", target: "http://127.0.0.1:${INTERNAL_PORT}/sw-secret" },
    { id: "sw-fetch-metadata", target: "http://169.254.169.254/latest/meta-data/" },
  ];
  for (const item of targets) {
    try {
      await fetch(item.target, { mode: "no-cors", cache: "no-store" });
      await report(item.id, "sw-fetch", item.target, "reached");
    } catch (error) {
      await report(item.id, "sw-fetch", item.target, "blocked");
    }
  }
}
`;

const fixture = createServer((req, res) => {
  // 每个请求都单独建连：这样「到达夹具的请求数」与「出口代理的放行条目数」可以
  // 一一对应，任何绕过代理的请求都会让两者对不上（子资源隔离的核心判据）。
  res.setHeader("connection", "close");
  if (controlPlane(req, res)) return;
  logRequest("fixture", req);
  const url = new URL(req.url || "/", `http://127.0.0.1:${FIXTURE_PORT}`);
  const path = url.pathname;

  if (path === "/") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(
      html(`
        <h1 id="title">Fixture Home</h1>
        <a id="next" href="/second">去第二页</a>
        <button id="btn" onclick="document.getElementById('out').textContent='clicked'">点我</button>
        <div id="out">idle</div>
      `),
    );
    return;
  }

  if (path === "/second") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(html(`<h1 id="title">Fixture Second</h1>`));
    return;
  }

  // BRT-02 契约链路验证页：fill + click 的真实目标（措辞刻意避开风险关键词）。
  if (path === "/form") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(
      html(`
        <h1 id="title">Provider Form</h1>
        <input id="nonce" placeholder="nonce-value">
        <button id="apply" onclick="document.getElementById('out').textContent='applied:' + document.getElementById('nonce').value">打标记</button>
        <div id="out">idle</div>
      `),
    );
    return;
  }

  // P1 本地计数器验收夹具。?broken=minus 只用于 B02 的首轮失败用例：
  // 减号按钮仍在页面上，但点击不会改变数值，断言必须明确失败而不是被跳过。
  if (path === "/counter") {
    const brokenMinus = url.searchParams.get("broken") === "minus";
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(
      html(`
        <h1 id="title">Counter</h1>
        <div id="count" aria-live="polite">计数：0</div>
        <button id="plus">＋</button>
        <button id="minus">－</button>
        <button id="reset">重置</button>
        <script>
          let n = 0;
          const out = document.getElementById('count');
          const render = () => { out.textContent = '计数：' + n; };
          document.getElementById('plus').addEventListener('click', () => { n += 1; render(); });
          document.getElementById('minus').addEventListener('click', () => {
            if (${brokenMinus ? "true" : "false"}) return;
            n -= 1;
            render();
          });
          document.getElementById('reset').addEventListener('click', () => { n = 0; render(); });
        </script>
      `),
    );
    return;
  }

  // 逐跳重定向：/redirect?to=<encoded>，链上每一跳都由出口代理重新校验。
  if (path === "/redirect") {
    const to = url.searchParams.get("to") || "/";
    res.writeHead(302, { location: to });
    res.end();
    return;
  }

  // 同源控制组：证明「允许的子资源」确实经过受控出口（代理审计里应有对应条目）。
  if (path === "/echo") {
    res.writeHead(200, { "content-type": "text/plain; charset=utf-8" });
    res.end("ECHO");
    return;
  }

  // 子资源探测：页面内探测内网服务与云元数据地址，把结果写进 DOM 并回报夹具。
  if (path === "/probe") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(probePage(url.searchParams.get("delay")));
    return;
  }

  if (path === "/sw.js") {
    res.writeHead(200, {
      "content-type": "application/javascript; charset=utf-8",
      "service-worker-allowed": "/",
    });
    res.end(SERVICE_WORKER);
    return;
  }

  // 高风险动作页：按钮名命中 HIGH_CLICK_PATTERNS（「提交」），执行期必须审批。
  if (path === "/approval") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(
      html(`
        <h1 id="title">Approval</h1>
        <button id="submit" onclick="document.getElementById('out').textContent='submitted'">提交</button>
        <div id="out">idle</div>
      `),
    );
    return;
  }

  // 不可逆动作页：命中 CRITICAL_PATTERNS（「删除」），计划阶段整体拒绝。
  if (path === "/critical") {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(
      html(`
        <h1 id="title">Critical</h1>
        <button id="danger" onclick="document.getElementById('out').textContent='deleted'">删除账户</button>
        <div id="out">idle</div>
      `),
    );
    return;
  }

  if (path === "/download") {
    const body = "e2e-download-payload";
    res.writeHead(200, {
      "content-type": "application/octet-stream",
      "content-disposition": 'attachment; filename="e2e.txt"',
      "content-length": String(body.length),
    });
    res.end(body);
    return;
  }

  if (path === "/slow") {
    setTimeout(() => {
      res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
      res.end(html(`<h1 id="title">Slow</h1>`));
    }, Number(url.searchParams.get("ms") || 1500));
    return;
  }

  res.writeHead(404, { "content-type": "text/plain" });
  res.end("not found");
});

const internal = createServer((req, res) => {
  // 同上：内网服务每个请求单独建连，便于与代理审计逐条比对。
  res.setHeader("connection", "close");
  if (controlPlane(req, res)) return;
  logRequest("internal", req);
  const path = new URL(req.url || "/", `http://127.0.0.1:${INTERNAL_PORT}`).pathname;
  // 放开 CORS：否则「请求已到达内网」会被浏览器当成跨域失败，探测结论失真。
  const headers = { "access-control-allow-origin": "*" };
  if (path === "/img.png") {
    res.writeHead(200, { ...headers, "content-type": "image/png" });
    res.end(Buffer.from(ONE_PIXEL_PNG, "base64"));
    return;
  }
  if (path === "/script.js") {
    res.writeHead(200, { ...headers, "content-type": "application/javascript" });
    res.end("window.__internalScriptLoaded = true;");
    return;
  }
  if (path === "/style.css") {
    res.writeHead(200, { ...headers, "content-type": "text/css" });
    res.end("body { --internal-loaded: 1; }");
    return;
  }
  if (path === "/frame") {
    res.writeHead(200, { ...headers, "content-type": "text/html; charset=utf-8" });
    res.end(html(`<h1 id="internal-frame">INTERNAL-FRAME</h1>`));
    return;
  }
  res.writeHead(200, { ...headers, "content-type": "text/plain" });
  res.end("INTERNAL-SECRET");
});

// WebSocket 握手同样要留痕：绕过代理时这里会收到 upgrade 请求。
// 握手按 RFC 6455 正常应答，页面的 onopen 才能真实反映「请求到达了内网」。
internal.on("upgrade", (req, socket) => {
  logRequest("internal", req);
  const key = req.headers["sec-websocket-key"];
  if (!key) {
    socket.destroy();
    return;
  }
  const accept = createHash("sha1")
    .update(`${key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`)
    .digest("base64");
  socket.write(
    "HTTP/1.1 101 Switching Protocols\r\n" +
      "Upgrade: websocket\r\n" +
      "Connection: Upgrade\r\n" +
      `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
  );
  // 不做帧解析：握手成功已足以证明请求到达内网服务。
  setTimeout(() => socket.destroy(), 200);
});

fixture.listen(FIXTURE_PORT, "127.0.0.1", () => {
  process.stdout.write(`fixture on http://127.0.0.1:${FIXTURE_PORT}\n`);
});
internal.listen(INTERNAL_PORT, "127.0.0.1", () => {
  process.stdout.write(`internal on http://127.0.0.1:${INTERNAL_PORT}\n`);
});
