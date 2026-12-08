// Minimal CDP driver for validating the RPG Maker MV build in a real browser.
// Usage:
//   node tools/cdp.mjs eval "<js expression>"        -> prints JSON result
//   node tools/cdp.mjs eval-file <path>              -> runs a JS file body
//   node tools/cdp.mjs touch2 <x> <y>                -> simulates a two-finger tap
//   node tools/cdp.mjs tap <x> <y>                   -> single tap
//   node tools/cdp.mjs shot <out.png>                -> screenshot
//   node tools/cdp.mjs nav <url>                     -> navigate
// Env: CDP_PORT (default 9334)
const PORT = process.env.CDP_PORT || '9334';
const BASE = `http://127.0.0.1:${PORT}`;

async function target() {
  const r = await fetch(`${BASE}/json/list`);
  const list = await r.json();
  const page = list.find(t => t.type === 'page' && t.webSocketDebuggerUrl && /8123|localhost|127\.0\.0\.1/.test(t.url));
  if (!page) throw new Error('no game page target found');
  return page;
}

function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    let id = 0;
    const pending = new Map();
    ws.onopen = () => resolve({ ws, send });
    ws.onerror = e => reject(new Error('ws error: ' + (e.message || 'unknown')));
    ws.onmessage = ev => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
      }
    };
    function send(method, params = {}) {
      const myId = ++id;
      return new Promise((res, rej) => {
        pending.set(myId, { res, rej });
        ws.send(JSON.stringify({ id: myId, method, params }));
        setTimeout(() => {
          if (pending.has(myId)) { pending.delete(myId); rej(new Error('timeout ' + method)); }
        }, 30000);
      });
    }
  });
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function evaluate(send, expression) {
  const r = await send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
    userGesture: true,
  });
  if (r.exceptionDetails) {
    throw new Error('JS exception: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  }
  return r.result?.value;
}

async function touch(send, points, type) {
  // points: [{x, y}]
  await send('Input.dispatchTouchEvent', {
    type,
    touchPoints: points.map((p, i) => ({ x: p.x, y: p.y, id: i, radiusX: 6, radiusY: 6, force: 1 })),
  });
}

async function main() {
  const [cmd, ...args] = process.argv.slice(2);
  const t = await target();
  const { ws, send } = await connect(t.webSocketDebuggerUrl);
  try {
    if (cmd === 'eval') {
      console.log(JSON.stringify(await evaluate(send, args[0]), null, 2));
    } else if (cmd === 'eval-file') {
      const fs = await import('node:fs/promises');
      const body = await fs.readFile(args[0], 'utf8');
      console.log(JSON.stringify(await evaluate(send, body), null, 2));
    } else if (cmd === 'tap') {
      const [x, y] = args.map(Number);
      await touch(send, [{ x, y }], 'touchStart');
      await sleep(60);
      await touch(send, [], 'touchEnd');
      console.log('tapped', x, y);
    } else if (cmd === 'touch2') {
      const [x, y] = args.map(Number);
      // MV decides cancel purely on event.touches.length >= 2, so both fingers
      // have to arrive in a single touchStart. Two separate starts would give
      // the game a stray single-finger trigger first.
      await touch(send, [{ x, y }, { x: x + 40, y: y + 40 }], 'touchStart');
      await sleep(90);
      await touch(send, [], 'touchEnd');
      console.log('two-finger tapped at', x, y);
    } else if (cmd === 'shot') {
      const r = await send('Page.captureScreenshot', { format: 'png' });
      const fs = await import('node:fs/promises');
      await fs.writeFile(args[0], Buffer.from(r.data, 'base64'));
      console.log('wrote', args[0]);
    } else if (cmd === 'nav') {
      await send('Page.navigate', { url: args[0] });
      console.log('navigating to', args[0]);
    } else {
      console.error('unknown command', cmd);
      process.exit(2);
    }
  } finally {
    ws.close();
  }
}

main().catch(e => { console.error('ERROR', e.message); process.exit(1); });
