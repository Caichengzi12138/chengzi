(function () {
  if (window.__cancelHook) return 'already installed';
  window.__cancelLog = [];
  var _onCancel = TouchInput._onCancel;
  TouchInput._onCancel = function (x, y) {
    window.__cancelLog.push({ t: Date.now(), x: x, y: y });
    return _onCancel.call(this, x, y);
  };
  // Also sample isCancelled() for a while to see whether the flag survives
  // long enough for the game's parallel event to observe it.
  window.__cancelSeen = 0;
  var _update = TouchInput.update;
  TouchInput.update = function () {
    if (this.isCancelled()) window.__cancelSeen++;
    return _update.call(this);
  };
  window.__cancelHook = true;
  return 'cancel hook installed';
})()
