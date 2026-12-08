(function () {
    if (window.__swLog) { window.__swLog.length = 0; return 'reset'; }
    window.__swLog = [];
    var proto = Game_Switches.prototype;
    var orig = proto.setValue;
    proto.setValue = function (id, value) {
        if (window.__swLog.length < 500) window.__swLog.push([id, value]);
        return orig.call(this, id, value);
    };
    return 'switch logger installed';
})()
