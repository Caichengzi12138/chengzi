(function () {
  var target = document.getElementById('GameCanvas') || document.body;

  function mkTouch(id, x, y) {
    return new Touch({
      identifier: id,
      target: target,
      clientX: x,
      clientY: y,
      pageX: x,
      pageY: y,
      screenX: x,
      screenY: y,
    });
  }

  function fire(type, touches, changed) {
    var ev = new TouchEvent(type, {
      bubbles: true,
      cancelable: true,
      touches: touches,
      targetTouches: touches,
      changedTouches: changed,
    });
    target.dispatchEvent(ev);
  }

  window.__log.length = 0;

  var t1 = mkTouch(1, 500, 200);
  var t2 = mkTouch(2, 540, 230);

  // Finger one lands alone — this is the case that used to leak a trigger.
  fire('touchstart', [t1], [t1]);
  var afterFirst = {
    triggered: TouchInput._events.triggered,
    cancelled: TouchInput._events.cancelled,
  };

  // Finger two lands — the shim should wipe that trigger and MV should cancel.
  fire('touchstart', [t1, t2], [t2]);
  var afterSecond = {
    triggered: TouchInput._events.triggered,
    cancelled: TouchInput._events.cancelled,
  };

  fire('touchend', [], [t1, t2]);

  return JSON.stringify({
    log: window.__log,
    afterFirst: afterFirst,
    afterSecond: afterSecond,
    verdict: afterSecond.cancelled && !afterSecond.triggered ? 'PASS' : 'FAIL',
  });
})()
