(function () {
  if (window.__ceLog) { return 'already: ' + JSON.stringify(window.__ceLog); }
  window.__ceLog = [];
  var _s = Game_Interpreter.prototype.setupCommonEvent;
  Game_Interpreter.prototype.setupCommonEvent = function (commonEventId) {
    window.__ceLog.push({ ce: commonEventId, t: Math.round(performance.now()) });
    if (window.__ceLog.length > 40) window.__ceLog.shift();
    return _s.call(this, commonEventId);
  };
  return 'CE hook installed';
})()
