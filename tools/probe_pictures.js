(function () {
  var out = { scene: SceneManager._scene.constructor.name, pictures: [] };
  var spriteset = SceneManager._scene._spriteset;
  if (!spriteset) { return JSON.stringify({ error: 'no spriteset' }); }

  spriteset.iteratePictures(function (sp) {
    if (!sp || !sp.bitmap) { return true; }
    var cid = $gameScreen.getPictureCid(sp._pictureId);
    var pid = $gameScreen.getPicturePid(sp._pictureId);
    var entry = {
      id: sp._pictureId,
      name: sp._pictureName,
      x: sp.x,
      y: sp.y,
      anchor: [sp.anchor.x, sp.anchor.y],
      scale: [sp.scale.x, sp.scale.y],
      rotation: sp.rotation,
      opacity: sp.opacity,
      visible: sp.visible,
      bmp: [sp.bitmap.width, sp.bitmap.height],
      bounds: [sp.minX(), sp.maxX(), sp.minY(), sp.maxY()],
      commandIds: cid ? Array.prototype.slice.call(cid) : null,
      pointerIdVar: pid,
      touchable: sp.isTouchable(),
    };
    // Probe the geometric centre of the picture rect.
    var cx = Math.round((sp.minX() + sp.maxX()) / 2);
    var cy = Math.round((sp.minY() + sp.maxY()) / 2);
    var savedX = TouchInput._x, savedY = TouchInput._y;
    TouchInput._x = cx;
    TouchInput._y = cy;
    entry.probeAt = [cx, cy];
    entry.inRect = sp.isTouchPosInRect();
    entry.transparent = sp.isTransparent();
    entry.includePointer = sp.isIncludePointer();
    TouchInput._x = savedX;
    TouchInput._y = savedY;
    out.pictures.push(entry);
    return true;
  });

  out.touch = { x: TouchInput._x, y: TouchInput._y, triggered: TouchInput.isTriggered(), cancelled: TouchInput.isCancelled() };
  out.vars = { v39: $gameVariables.value(39), v40: $gameVariables.value(40) };
  out.mouse = { mouseX: TouchInput.mouseX, mouseY: TouchInput.mouseY };
  out.invalidSwitch = { id: 7, value: $gameSwitches.value(7) };
  return JSON.stringify(out, null, 1);
})()
