(function () {
  window.__touchLog = [];
  var _start = TouchInput._onTouchStart;
  TouchInput._onTouchStart = function (event) {
    var rec = {
      touches: event.touches ? event.touches.length : -1,
      changed: event.changedTouches ? event.changedTouches.length : -1,
      pageX: event.changedTouches && event.changedTouches[0] ? event.changedTouches[0].pageX : null,
      pageY: event.changedTouches && event.changedTouches[0] ? event.changedTouches[0].pageY : null,
    };
    if (rec.pageX != null) {
      rec.cx = Math.round(Graphics.pageToCanvasX(rec.pageX));
      rec.cy = Math.round(Graphics.pageToCanvasY(rec.pageY));
      rec.inside = Graphics.isInsideCanvas(rec.cx, rec.cy);
    }
    window.__touchLog.push(rec);
    return _start.call(this, event);
  };
  var _cancel = TouchInput._onCancel;
  TouchInput._onCancel = function (x, y) {
    window.__touchLog.push({ branch: 'CANCEL', x: Math.round(x), y: Math.round(y) });
    return _cancel.call(this, x, y);
  };
  var _trigger = TouchInput._onTrigger;
  TouchInput._onTrigger = function (x, y) {
    window.__touchLog.push({ branch: 'TRIGGER', x: Math.round(x), y: Math.round(y) });
    return _trigger.call(this, x, y);
  };
  return 'touch logger installed';
})()
