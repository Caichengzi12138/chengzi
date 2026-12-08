(function () {
  var ev = ($dataMap && $dataMap.events ? $dataMap.events : [])
    .filter(Boolean)
    .map(function (e) { return { id: e.id, name: e.name, x: e.x, y: e.y, note: String(e.note || '').slice(0, 80) }; });

  var pics = ($gameScreen && $gameScreen._pictures ? $gameScreen._pictures : [])
    .map(function (p, i) {
      return p ? { n: i, name: p._name, x: p._x, y: p._y, ox: p._origin, ax: p._tone ? undefined : undefined, sc: [p._scaleX, p._scaleY] } : null;
    })
    .filter(Boolean);

  var c = document.getElementById('GameCanvas');
  var r = c.getBoundingClientRect();

  return JSON.stringify({
    scene: SceneManager._scene.constructor.name,
    map: $gameMap.mapId(),
    canvasRect: { l: Math.round(r.left), t: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
    scale: r.width / Graphics.boxWidth,
    events: ev,
    pictures: pics,
  }, null, 1);
})()
