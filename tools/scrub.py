"""Remove the leakware wrapping from the 冬日狂想曲 www tree.

The PC download is a repack: its root carries Launcher/, Licenses/, Music/,
Tool/ and Certificates/ folders that each hold the same 12 advertising files,
plus a set of *.url / *.txt / Content.docx items at the root. None of it is game
data. Inside data/ there are two more pieces: the OP prints the repack site over
the screen, and the control hint still says "use a mouse and keyboard".

Everything here is idempotent and verification runs at the end.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(r"F:\新工作区\wm-build\www")

TITLE = "冬日狂想曲"

JUNK_DIRS = ["Launcher", "Licenses", "Music", "Tool", "Certificates"]

JUNK_ROOT_FILES = [
    "Content.docx",
    "index..url",
    "index.url",
    "文件来源.txt",
    "更多免费社保游戏下载.txt",
    "更多游戏.txt",
    "本资源来自.txt",
    "永久发布页-务必收藏.url",
    "永久防迷路.url",
    "申明使用协议Affirm the use agreement.txt",
    "萝莉森林-一个免费的黄油动漫资源分享网站.txt",
    "萝莉森林-发布页收藏防丢失.url",
]

SIGNATURES = ["954179510", "滑稽酱", "jsjiami", "acg886", "ACG88", "萝莉森林"]

# The two 401 lines that advertise the repack, plus the 101 that opens their box.
# Deleting all three leaves the following 101 (the name prompt) to open its own.
AD_COMMAND_INDEXES = [21, 22, 23]

# Replaces the PC-era instruction with one that matches a touch device.
TOUCH_HINT = {
    26: r"\C[14]※本游戏使用触屏操作",
    27: r"\C[14]　点击屏幕继续及移动。",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def force_remove(func, path, _exc) -> None:
    """rmtree hook: the repack marks its advert shortcuts read-only."""
    try:
        import os as _os
        import stat as _stat
        _os.chmod(path, _stat.S_IWRITE | _stat.S_IREAD)
        func(path)
    except OSError as e:
        log(f"无法删除 {path}: {e} (已跳过)")


def remove_junk() -> None:
    for name in JUNK_DIRS:
        p = ROOT / name
        if p.is_dir():
            shutil.rmtree(p, onexc=force_remove)
            log(f"删除目录 {name}/")
        elif p.exists():
            p.unlink(missing_ok=True)
            log(f"删除文件 {name}")

    for name in JUNK_ROOT_FILES:
        p = ROOT / name
        if p.is_file():
            try:
                p.unlink()
                log(f"删除 {name}")
            except OSError:
                force_remove(p.unlink, str(p), None)
                log(f"删除 {name} (强制)")

    # Any *.url left anywhere in the tree is an advert shortcut.
    for p in list(ROOT.rglob("*.url")):
        if p.is_file():
            try:
                p.unlink()
                log(f"删除 {p.relative_to(ROOT)}")
            except OSError:
                force_remove(p.unlink, str(p), None)


def fix_index() -> None:
    p = ROOT / "index.html"
    text = p.read_text(encoding="utf-8")
    out = []
    changed = False
    for line in text.splitlines(keepends=True):
        if "<title>" in line and "</title>" in line:
            new = f"        <title>{TITLE}</title>\n"
            if line != new:
                out.append(new)
                changed = True
                log(f"index.html 标题 -> {TITLE}")
                continue
        out.append(line)
    if changed:
        p.write_text("".join(out), encoding="utf-8")


def fix_system() -> None:
    p = ROOT / "data" / "System.json"
    d = json.loads(p.read_text(encoding="utf-8-sig"))
    if d.get("gameTitle") != TITLE:
        log(f"System.json gameTitle {d.get('gameTitle')!r} -> {TITLE!r}")
        d["gameTitle"] = TITLE
    # Currency unit sometimes carries the repack name too.
    if d.get("currencyUnit") and any(s in d["currencyUnit"] for s in SIGNATURES):
        d["currencyUnit"] = "G"
        log("System.json currencyUnit 已重置")
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def fix_map021() -> None:
    p = ROOT / "data" / "Map021.json"
    d = json.loads(p.read_text(encoding="utf-8-sig"))

    ev = None
    for e in d["events"]:
        if e and e.get("id") == 2:
            ev = e
            break
    if ev is None:
        log("Map021 找不到 EV2，跳过")
        return

    lst = ev["pages"][0]["list"]

    # Sanity-check before cutting, so a different build cannot be corrupted.
    for i in AD_COMMAND_INDEXES:
        par = str(lst[i].get("parameters", []))
        if not any(s in par for s in ("ACG88", "acg886", "萝莉森林")):
            log(f"Map021 第 {i} 条不是广告（{par[:60]}），放弃删改")
            return

    for i in sorted(AD_COMMAND_INDEXES, reverse=True):
        params = lst[i].get("parameters", [])
        log(f"删除 Map021[{i}] {str(params)[:50]}")
        del lst[i]

    for idx, text in TOUCH_HINT.items():
        if idx < len(lst) and lst[idx].get("code") == 401:
            log(f"Map021[{idx}] 提示 -> {text}")
            lst[idx]["parameters"] = [text]

    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def scrub_text_files() -> None:
    """Last pass: pull the signatures out of anything that survives."""
    touched = 0
    for p in ROOT.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in {".json", ".js", ".html", ".css"}:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not any(s in text for s in SIGNATURES):
            continue
        new = text
        for s in SIGNATURES:
            new = new.replace(s, "")
        if new != text:
            p.write_text(new, encoding="utf-8")
            touched += 1
            log(f"清理文本 {p.relative_to(ROOT)}")
    log(f"文本清理 {touched} 个文件")


def verify() -> int:
    remaining = []
    for p in ROOT.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in {".json", ".js", ".html", ".css", ".txt", ".url"}:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for s in SIGNATURES:
            if s in text:
                remaining.append(f"{p.relative_to(ROOT)} :: {s}")
    if remaining:
        log(f"!! 仍有 {len(remaining)} 处残留")
        for r in remaining[:20]:
            log("   " + r)
        return 1
    log("复查：广告签名 0 命中")
    return 0


def main() -> int:
    if not (ROOT / "index.html").is_file():
        log(f"不是有效的 www 目录：{ROOT}")
        return 2
    log(f"目标 {ROOT}")
    remove_junk()
    fix_index()
    fix_system()
    fix_map021()
    scrub_text_files()
    return verify()


if __name__ == "__main__":
    sys.exit(main())
