(function () {
  var it = $gameMap._interpreter;
  return JSON.stringify({
    map: $gameMap.mapId(),
    mapName: ($dataMapInfos[$gameMap.mapId()] || {}).name || '',
    run: it.isRunning(),
    idx: it._index,
    wait: it._waitMode || '',
    player: { x: $gamePlayer.x, y: $gamePlayer.y, through: $gamePlayer.isThrough() },
    savefileId: $gameSystem._savefileId,
    localStorageKeys: Object.keys(localStorage),
    party: $gameParty.members().map(function (a) { return { name: a.name(), lv: a.level, hp: a.hp, mhp: a.mhp }; }),
    gold: $gameParty.gold(),
    switchesOn: (function () {
      var on = [];
      for (var i = 1; i <= 60; i++) if ($gameSwitches.value(i)) on.push(i);
      return on;
    })(),
  });
})()
