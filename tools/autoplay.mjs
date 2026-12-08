// Drive the RPG Maker MV build through the story automatically and report
// every map transition, dialogue stop and console error.
//
// Usage: node tools/autoplay.mjs [maxSteps] [tapCssX] [tapCssY]
//
// It talks to one page over CDP and keeps a single WebSocket for the whole run,
// which is far faster than spawning a process per tap.
const PORT = process.env.CDP_PORT || '9335';
const BASE = `http://127.0.0.1:${PORT}`;
const MAX = Number(process.argv[2] || 400);
const TX = Number(process.argv[3] || 454);
const TY = Number(process.argv[4] || 145);

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function findTarget() {
  const list = await (await fetch(`${BASE}/json/list`)).json();
  const page = list.find(t => t.type === 'page' && t.webSocketDebuggerUrl && /8123|127\.0\.0\.1|localhost/.test(t.url));
  if (!page) throw new Error('game page not found');
  return page;
}

function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    let id = 0;
    const pending = new Map();
    ws.onopen = () => resolve({ ws, send });
    ws.onerror = e => reject(new Error('ws: ' + (e.message || 'error')));
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.id && pending.has(m.id)) {
        const { res, rej } = pending.get(m.id);
        pending.delete(m.id);
        m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
      }
    };
    function send(method, params = {}) {
      const my = ++id;
      return new Promise((res, rej) => {
        pending.set(my, { res, rej });
        ws.send(JSON.stringify({ id: my, method, params }));
        setTimeout(() => {
          if (pending.has(my)) { pending.delete(my); rej(new Error('timeout ' + method)); }
        }, 20000);
      });
    }
  });
}

const STATE_JS = `(function(){
  var it = $gameMap && $gameMap._interpreter;
  var scene = SceneManager._scene ? SceneManager._scene.constructor.name : '?';
  var mapId = $gameMap ? $gameMap.mapId() : 0;
  var info = ($dataMapInfos && $dataMapInfos[mapId]) || {};
  var form = document.getElementById('_111_input');
  var choice = null;
  try {
    if ($gameMessage && $gameMessage.isChoice()) {
      var sc = SceneManager._scene;
      var w = sc._choiceWindow || (sc._messageWindow && sc._messageWindow._choiceWindow);
      if (w) {
        // canvas-space rect of the first selectable line
        choice = {
          x: Math.round(w.x + w.width / 2),
          y: Math.round(w.y + w.itemHeight() / 2),
          n: $gameMessage.choices().length,
          items: $gameMessage.choices().map(function (c) { return String(c).slice(0, 20); })
        };
      }
    }
  } catch (e) { choice = { error: String(e) }; }
  return JSON.stringify({
    scene: scene,
    map: mapId,
    mapName: info.name || '',
    run: it ? it.isRunning() : false,
    wait: it ? (it._waitMode || '') : '',
    idx: it ? it._index : -1,
    form: form ? { visible: form.getBoundingClientRect().height > 0, value: form.value } : null,
    choice: choice
  });
})()`;

async function state(send) {
  const r = await send('Runtime.evaluate', { expression: STATE_JS, returnByValue: true });
  if (r.exceptionDetails) return { error: r.exceptionDetails.text };
  return JSON.parse(r.result.value);
}

async function tap(send, x, y) {
  await send('Input.dispatchTouchEvent', {
    type: 'touchStart',
    touchPoints: [{ x, y, id: 0, radiusX: 6, radiusY: 6, force: 1 }],
  });
  await sleep(45);
  await send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
}

async function pressKey(send, keyCode, key) {
  const base = { key, code: key, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode };
  await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base });
  await sleep(40);
  await send('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
}

async function clickSubmit(send) {
  await send('Runtime.evaluate', {
    expression: `(function(){var b=document.getElementById('_111_submit'); if(b){b.click(); return 'ok';} return 'none';})()`,
    returnByValue: true,
  });
}

async function main() {
  const t = await findTarget();
  const { ws, send } = await connect(t.webSocketDebuggerUrl);

  // Canvas transform, so canvas-space coordinates from the game can be turned
  // into CSS pixels for Input.dispatchTouchEvent.
  const geo = await send('Runtime.evaluate', {
    expression: `(function(){var c=document.getElementById('GameCanvas');var r=c.getBoundingClientRect();
      return JSON.stringify({l:r.left,t:r.top,w:r.width,h:r.height,bw:Graphics.boxWidth,bh:Graphics.boxHeight});})()`,
    returnByValue: true,
  });
  const G = JSON.parse(geo.result.value);
  const scale = G.w / G.bw;
  const toCss = (cx, cy) => ({ x: G.l + cx * scale, y: G.t + cy * scale });
  console.log(`画布 CSS=${G.w.toFixed(0)}x${G.h.toFixed(0)} @(${G.l.toFixed(0)},${G.t.toFixed(0)}) 内部=${G.bw}x${G.bh} 缩放=${scale.toFixed(4)}`);

  // Collect page errors and console errors for the whole run.
  const errors = [];
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    if (m.method === 'Runtime.exceptionThrown') {
      errors.push('EXCEPTION: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text || '').slice(0, 300));
    }
    if (m.method === 'Runtime.consoleAPICalled' && (m.params.type === 'error' || m.params.type === 'warning')) {
      const txt = (m.params.args || []).map(a => a.value ?? a.description ?? '').join(' ').slice(0, 250);
      if (txt) errors.push(m.params.type.toUpperCase() + ': ' + txt);
    }
  });
  await send('Runtime.enable');

  let last = { map: -1, wait: '' };
  let stalls = 0;
  let sameIdx = 0;
  const timeline = [];

  // Candidate rows used when a custom choice window (EventSelector / MessageEx)
  // is blocking progress but reports no items through $gameMessage.
  const CHOICE_LADDER = [];
  for (let cy = 180; cy <= 330; cy += 24) CHOICE_LADDER.push(cy);
  let ladderStep = 0;
  let keyTries = 0;

  for (let step = 0; step < MAX; step++) {
    let s;
    try { s = await state(send); } catch (e) { console.error('state error', e.message); break; }
    if (s.error) { console.error('eval error', s.error); break; }

    if (s.map !== last.map) {
      const line = `[${step}] MAP ${s.map} 「${s.mapName}」 scene=${s.scene}`;
      console.log(line);
      timeline.push(line);
      last.map = s.map;
      stalls = 0;
      sameIdx = 0;
    }

    // Detect a stuck interpreter: same command index across several taps.
    if (s.idx === last.idx && s.scene === 'Scene_Map') {
      sameIdx++;
    } else {
      sameIdx = 0;
      keyTries = 0;
    }
    last.idx = s.idx;

    // Title map: the 开始游戏 button is picture 4, whose measured canvas rect is
    // [70,246,190,205]. Tap its centre to start a new game.
    if (s.map === 17) {
      const p = toCss(158, 197);
      console.log(`[${step}] 标题画面 -> 点「开始游戏」 canvas(158,197)`);
      await tap(send, p.x, p.y);
      await sleep(1400);
      continue;
    }

    if (s.form && s.form.visible) {
      console.log(`[${step}] 名字输入框: "${s.form.value}" -> 提交`);
      await clickSubmit(send);
      await sleep(700);
      continue;
    }

    if (s.choice && !s.choice.error && s.choice.n > 0) {
      const p = toCss(s.choice.x, s.choice.y);
      console.log(`[${step}] 选项(${s.choice.n}) ${JSON.stringify(s.choice.items)} -> 点第1项 @canvas(${s.choice.x},${s.choice.y})`);
      await tap(send, p.x, p.y);
      await sleep(600);
      continue;
    }

    // Custom choice window (EventSelector / MessageEx) that $gameMessage cannot
    // describe: confirm with Enter, which all MV window classes honour.
    if (sameIdx >= 2) {
      console.log(`[${step}] idx=${s.idx} 停滞 -> 发送 Enter`);
      await pressKey(send, 13, 'Enter');
      await sleep(500);
      keyTries++;
      if (keyTries > 12) {
        console.log(`[${step}] Enter 无效，停止`);
        break;
      }
      continue;
    }

    if (s.scene === 'Scene_Map' && (s.wait === 'message' || (s.wait === '' && s.run))) {
      await tap(send, TX, TY);
      await sleep(380);
    } else if (s.scene === 'Scene_Map' && !s.run) {
      // Idle map: nudge with a tap, but give up after many silent steps.
      stalls++;
      if (stalls > 30) {
        console.log(`[${step}] 地图 ${s.map} 空闲 ${stalls} 步，停止`);
        break;
      }
      await tap(send, TX, TY);
      await sleep(300);
    } else {
      // Some other scene (menu, load, etc.)
      if (s.scene !== last.scene) {
        console.log(`[${step}] scene=${s.scene} map=${s.map} wait=${s.wait}`);
        last.scene = s.scene;
      }
      stalls++;
      if (stalls > 40) {
        console.log(`[${step}] scene ${s.scene} 停滞，停止`);
        break;
      }
      await sleep(200);
    }

    if (s.lastIdx === last.idx) { /* progress tracking below */ }
    last.idx = s.idx;
    last.wait = s.wait;
  }

  console.log('\n===== 时间线 =====');
  timeline.forEach(l => console.log(l));
  console.log('\n===== 页面错误/警告 (' + errors.length + ') =====');
  const uniq = [...new Set(errors)];
  uniq.slice(0, 40).forEach(e => console.log('  ' + e));
  if (uniq.length > 40) console.log(`  ... 还有 ${uniq.length - 40} 条`);

  ws.close();
}

main().catch(e => { console.error('FATAL', e.message); process.exit(1); });
