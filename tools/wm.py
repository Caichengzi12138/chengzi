#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
冬日狂想曲 iOS 移植 —— 资源处理工具

子命令：
    extract    从 APK 抽出 assets/www
    audit      体检 www（音频真伪 / 广告残留 / 引用缺失 / 版本信息）
    fix-audio  把假 m4a（真 OGG）转成真 AAC，并按需转 .ogg
    clean-ads  清掉内置广告文本与标题
    zip        打包成 www.zip（供 App 内导入）
    verify-ipa 校验 IPA 的 Mach-O 签名段

只依赖标准库 + ffmpeg。
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import zipfile
from pathlib import Path

# ---------------------------------------------------------------- 常量

AUDIO_EXT = {".m4a", ".ogg", ".mp3", ".wav", ".aac", ".opus"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}

AD_SIGNATURES = ["954179510", "滑稽酱", "jsjiami.com"]

MAGIC = {
    b"OggS": "ogg",
    b"RIFF": "wav",
    b"ID3": "mp3",
    b"\x89PNG": "png",
    b"fLaC": "flac",
}


def eprint(*a):
    print(*a, file=sys.stderr, flush=True)


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
        n /= 1024.0
    return f"{n:.1f}GB"


# ---------------------------------------------------------------- ffmpeg


def find_ffmpeg(explicit: str | None = None) -> str:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p)
        raise SystemExit(f"指定的 ffmpeg 不存在：{explicit}")

    env = os.environ.get("WM_FFMPEG")
    if env and Path(env).is_file():
        return env

    # PATH
    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return found

    # 仓库内随包携带（推荐：ASCII 路径，避免中文路径在 shell 间传递时损坏）
    here = Path(__file__).resolve().parent
    for rel in ("../wmtools/ffmpeg.exe", "../wmtools/ffmpeg", "ffmpeg.exe", "ffmpeg"):
        c = (here / rel).resolve()
        if c.is_file():
            return str(c)

    # 本机常见位置
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\TianJiFeng\resources\app.asar.unpacked\node_modules\@ffmpeg-installer\win32-x64\ffmpeg.exe",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c

    raise SystemExit("找不到 ffmpeg，请用 --ffmpeg 指定路径，或设置环境变量 WM_FFMPEG。")


def probe_audio_kind(path: Path) -> str:
    """只看文件头判断真实容器，不信任扩展名。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return "unreadable"

    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "mp4"
    for magic, name in MAGIC.items():
        if head.startswith(magic):
            return name
    if head[:2] == b"\xff\xfb" or head[:2] == b"\xff\xf3":
        return "mp3"
    return "unknown"


# ---------------------------------------------------------------- extract


def cmd_extract(args) -> int:
    apk = Path(args.apk)
    if not apk.is_file():
        eprint(f"APK 不存在：{apk}")
        return 2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(apk) as z:
        names = z.namelist()
        eprint(f"APK 内条目：{len(names)}")

        # 定位 assets/www（有的包是 assets/www/，有的直接 www/）
        prefixes = ["assets/www/", "www/"]
        prefix = None
        for p in prefixes:
            if any(n.startswith(p) for n in names):
                prefix = p
                break
        if prefix is None:
            sample = [n for n in names if "index.html" in n][:10]
            eprint("在 APK 里找不到 assets/www/。包含 index.html 的条目：")
            for s in sample:
                eprint("   ", s)
            return 3

        eprint(f"使用前缀：{prefix}")
        members = [n for n in names if n.startswith(prefix) and not n.endswith("/")]
        eprint(f"待抽文件：{len(members)}")

        total = 0
        t0 = time.time()
        for i, name in enumerate(members, 1):
            rel = name[len(prefix):]
            if not rel:
                continue
            dest = out / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(name) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            total += dest.stat().st_size
            if i % 5000 == 0:
                eprint(f"  {i}/{len(members)}  {human(total)}  {time.time()-t0:.0f}s")

    eprint(f"完成：{len(members)} 个文件，{human(total)}，耗时 {time.time()-t0:.0f}s")
    eprint(f"输出目录：{out}")
    return 0


# ---------------------------------------------------------------- audit


def iter_files(root: Path, exts: set[str] | None = None):
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if exts is None or p.suffix.lower() in exts:
            yield p


def cmd_audit(args) -> int:
    root = Path(args.www)
    if not (root / "index.html").is_file():
        eprint(f"警告：{root}/index.html 不存在，可能不是 MV 的 www 根目录。")

    report: dict = {"root": str(root)}
    files = list(iter_files(root))
    total = sum(f.stat().st_size for f in files)
    report["file_count"] = len(files)
    report["total_size"] = human(total)

    by_ext: dict[str, int] = {}
    for f in files:
        by_ext[f.suffix.lower()] = by_ext.get(f.suffix.lower(), 0) + 1
    report["by_extension"] = dict(sorted(by_ext.items(), key=lambda kv: -kv[1])[:15])

    # ---- 版本信息
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            d = json.loads(pkg.read_text(encoding="utf-8-sig"))
            report["package_version"] = d.get("version")
            report["package_name"] = d.get("name")
            win = d.get("window", {})
            report["package_window"] = f'{win.get("width")}x{win.get("height")}'
        except Exception as ex:
            report["package_error"] = str(ex)

    sysjson = root / "data" / "System.json"
    if sysjson.is_file():
        try:
            d = json.loads(sysjson.read_text(encoding="utf-8-sig"))
            report["game_title"] = d.get("gameTitle")
            report["start_map_id"] = d.get("startMapId")
            report["switches"] = len(d.get("switches", []))
            report["variables"] = len(d.get("variables", []))
            report["armors"] = len(d.get("armors", []))
            report["items"] = len(d.get("items", []))
        except Exception as ex:
            report["system_error"] = str(ex)

    # ---- 音频真伪
    audio = list(iter_files(root, AUDIO_EXT))
    kinds: dict[str, int] = {}
    fake_m4a: list[str] = []
    real_ogg: list[str] = []
    for f in audio:
        k = probe_audio_kind(f)
        kinds[k] = kinds.get(k, 0) + 1
        if f.suffix.lower() == ".m4a" and k == "ogg":
            fake_m4a.append(str(f.relative_to(root)))
        elif f.suffix.lower() == ".ogg" and k == "ogg":
            real_ogg.append(str(f.relative_to(root)))
    report["audio_files"] = len(audio)
    report["audio_real_format"] = kinds
    report["fake_m4a_count"] = len(fake_m4a)
    report["real_ogg_count"] = len(real_ogg)
    report["fake_m4a_sample"] = fake_m4a[:5]

    # ---- 广告残留
    hits: dict[str, list[str]] = {}
    scan_targets = list(iter_files(root, {".json", ".js", ".html"}))
    for f in scan_targets:
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for sig in AD_SIGNATURES:
            if sig in text:
                hits.setdefault(sig, []).append(str(f.relative_to(root)))
    report["ad_hits"] = {k: {"count": len(v), "files": v[:8]} for k, v in hits.items()}

    # ---- 插件清单（判断 DLC / MOD 痕迹用）
    plugins_js = root / "js" / "plugins.js"
    if plugins_js.is_file():
        try:
            text = plugins_js.read_text(encoding="utf-8", errors="ignore")
            names = re.findall(r'name\s*:\s*"([^"]+)"', text)
            report["plugins"] = names
            report["plugins_count"] = len(names)
        except Exception as ex:
            report["plugins_error"] = str(ex)

    # ---- 图片引用缺失
    missing = 0
    missing_sample: list[str] = []
    srcs = list(iter_files(root, {".json"}))
    for f in srcs:
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for ref in re.findall(r'"img/[^"]+\.(?:png|jpg|jpeg|webp)"', text):
            rel = ref.strip('"')
            if not (root / rel).is_file():
                missing += 1
                if len(missing_sample) < 8:
                    missing_sample.append(rel)
    report["missing_image_refs"] = missing
    report["missing_image_sample"] = missing_sample

    # ---- DLC 线索
    dlc_markers: list[str] = []
    for f in files:
        low = f.name.lower()
        if any(k in low for k in ("dlc", "append", "extra", "追加")):
            dlc_markers.append(str(f.relative_to(root)))
            if len(dlc_markers) > 20:
                break
    report["dlc_markers"] = dlc_markers[:20]

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- fix-audio


def transcode(ffmpeg: str, src: Path, dst: Path, bitrate: str) -> tuple[bool, str]:
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src),
        "-vn", "-c:a", "aac", "-b:a", bitrate,
        "-movflags", "+faststart",
        str(dst),
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    if r.returncode != 0:
        return False, r.stderr.decode("utf-8", "ignore")[-300:]
    return True, ""


def cmd_fix_audio(args) -> int:
    root = Path(args.www)
    ffmpeg = find_ffmpeg(args.ffmpeg)

    audio = list(iter_files(root, AUDIO_EXT))
    todo: list[tuple[Path, Path, str]] = []

    for f in audio:
        kind = probe_audio_kind(f)
        ext = f.suffix.lower()
        folder = f.parent.name.lower()
        bitrate = "64k" if folder in ("se", "me") else "96k"

        if ext == ".m4a" and kind == "ogg":
            todo.append((f, f, bitrate))          # 原地替换成真 AAC
        elif ext == ".ogg":
            todo.append((f, f.with_suffix(".m4a"), bitrate))
        elif ext == ".m4a" and kind != "mp4":
            todo.append((f, f, bitrate))          # 其它异常格式

    eprint(f"待处理音频：{len(todo)} / 共 {len(audio)}")
    if not todo:
        eprint("无需处理，退出。")
        return 0

    if args.limit:
        todo = todo[: args.limit]
        eprint(f"本次限制处理 {len(todo)} 个")

    ok = fail = 0
    errors: list[str] = []

    def work(item):
        src, dst, br = item
        tmp = dst.with_name(dst.name + ".tmp.m4a")
        success, err = transcode(ffmpeg, src, tmp, br)
        if success and tmp.is_file() and tmp.stat().st_size > 0:
            if src != dst:
                try:
                    src.unlink()
                except OSError:
                    pass
            tmp.replace(dst)
            return True, ""
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, err

    t0 = time.time()
    with futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for i, (success, err) in enumerate(pool.map(work, todo), 1):
            if success:
                ok += 1
            else:
                fail += 1
                if len(errors) < 10:
                    errors.append(err)
            if i % 50 == 0:
                eprint(f"  {i}/{len(todo)}  ok={ok} fail={fail}  {time.time()-t0:.0f}s")

    eprint(f"完成：成功 {ok}，失败 {fail}，耗时 {time.time()-t0:.0f}s")
    for e in errors:
        eprint("  错误样例：", e)

    # 复查
    still_fake = sum(1 for f in iter_files(root, {".m4a"}) if probe_audio_kind(f) != "mp4")
    still_ogg = len(list(iter_files(root, {".ogg"})))
    eprint(f"复查：非真 AAC 的 .m4a = {still_fake}，剩余 .ogg = {still_ogg}")
    return 0 if fail == 0 else 1


# ---------------------------------------------------------------- clean-ads


def cmd_clean_ads(args) -> int:
    root = Path(args.www)
    changed = 0

    title = args.title
    sysjson = root / "data" / "System.json"
    if title and sysjson.is_file():
        raw = sysjson.read_text(encoding="utf-8-sig")
        d = json.loads(raw)
        old = d.get("gameTitle")
        if old != title:
            d["gameTitle"] = title
            sysjson.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            eprint(f"标题：{old!r} → {title!r}")
            changed += 1

    # 文本类文件做替换
    replacements = [
        ("感谢加群954179510！", ""),
        ("输入错误！请前往群954179510寻找作弊码！", ""),
        ("欢迎进滑稽酱的群↓ 954179510", ""),
        ("954179510", ""),
        ("滑稽酱", ""),
    ]

    for f in iter_files(root, {".json", ".js", ".html"}):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not any(sig in text for sig in AD_SIGNATURES):
            continue
        new = text
        for old, rep in replacements:
            new = new.replace(old, rep)
        if new != text:
            f.write_text(new, encoding="utf-8")
            changed += 1
            eprint(f"清理：{f.relative_to(root)}")

    eprint(f"共修改 {changed} 个文件")

    # 复查
    remain = []
    for f in iter_files(root, {".json", ".js", ".html"}):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for sig in AD_SIGNATURES:
            if sig in text:
                remain.append(f"{f.relative_to(root)} :: {sig}")
    if remain:
        eprint(f"仍有 {len(remain)} 处残留：")
        for r in remain[:20]:
            eprint("   ", r)
    else:
        eprint("复查：广告签名 0 命中")
    return 0


# ---------------------------------------------------------------- merge (DLC)


def find_www_root(p: Path) -> Path:
    """DLC 包可能是 zip 解出的目录，里面可能还套了一层。自动对齐到 www。"""
    if (p / "index.html").is_file() and (p / "data").is_dir():
        return p
    for cand in ("www", "game", "assets/www"):
        c = p / cand
        if (c / "index.html").is_file():
            return c
    # 只要找到 data 目录就当根
    for c in p.rglob("data"):
        if c.is_dir() and (c / "System.json").is_file():
            return c.parent
    return p


def cmd_merge(args) -> int:
    dlc_root = find_www_root(Path(args.dlc))
    www = Path(args.into)
    if not dlc_root.is_dir():
        eprint(f"DLC 目录不存在：{dlc_root}")
        return 2

    files = [p for p in dlc_root.rglob("*") if p.is_file()]
    eprint(f"DLC 根：{dlc_root}  文件数：{len(files)}")

    added = replaced = same = 0
    replaced_list: list[str] = []
    invalid_json: list[str] = []

    for src in files:
        rel = src.relative_to(dlc_root)
        dst = www / rel
        dst.parent.mkdir(parents=True, exist_ok=True)

        existed = dst.is_file()
        if existed and dst.stat().st_size == src.stat().st_size:
            a = hashlib.sha256(dst.read_bytes()).hexdigest()
            b = hashlib.sha256(src.read_bytes()).hexdigest()
            if a == b:
                same += 1
                continue

        shutil.copy2(src, dst)

        if existed:
            replaced += 1
            if len(replaced_list) < 40:
                replaced_list.append(rel.as_posix())
        else:
            added += 1

        # 覆盖后立刻验证 JSON，DLC 半截拷贝是常见事故
        if dst.suffix.lower() == ".json":
            try:
                json.loads(dst.read_text(encoding="utf-8-sig"))
            except Exception as ex:
                invalid_json.append(f"{rel.as_posix()} :: {ex}")

    eprint(f"新增 {added}，覆盖 {replaced}，相同跳过 {same}")

    if replaced_list:
        eprint("被覆盖的文件（前 40 个）：")
        for r in replaced_list:
            eprint("   ", r)

    if invalid_json:
        eprint(f"✗ {len(invalid_json)} 个 JSON 无效，请检查 DLC 来源：")
        for r in invalid_json[:20]:
            eprint("   ", r)
        return 1

    eprint("✓ 所有 JSON 校验通过")

    # 合并后再体检一遍关键索引
    sysjson = www / "data" / "System.json"
    if sysjson.is_file():
        d = json.loads(sysjson.read_text(encoding="utf-8-sig"))
        eprint(f"合并后：物品 {len(d.get('items', []))}，"
               f"护甲 {len(d.get('armors', []))}，"
               f"开关 {len(d.get('switches', []))}，"
               f"变量 {len(d.get('variables', []))}，"
               f"startMapId={d.get('startMapId')}")
    return 0


# ---------------------------------------------------------------- PC 版

RPGMV_MAGIC = b"RPGMV"

# MV 的加密资源扩展名 → 解密后的真实扩展名
ENC_EXT = {".rpgmvp": ".png", ".rpgmvo": ".ogg", ".rpgmvm": ".m4a"}

# 解密用的固定假头（16 字节）。前 5 字节是 "RPGMV" 标记。
FAKE_HEADER_LEN = 16
HEAD_LEN = 16


def cmd_check_pc(args) -> int:
    """体检 PC 版目录：判断引擎、是否加密、能否直接用于 iOS 移植。"""
    src = Path(args.path)
    if not src.exists():
        eprint(f"路径不存在：{src}")
        return 2

    report: dict = {"input": str(src)}

    www = find_www_root(src)
    report["www_root"] = str(www)
    report["www_found"] = (www / "index.html").is_file()

    # 引擎识别
    report["engine_mv"] = (www / "js" / "rpg_core.js").is_file()
    # MV 用 nw.js 打包时主程序也叫 Game.exe，不能单凭它判成 VX Ace；
    # 真正的 RGSS 证据是 RGSS*.dll 或 Game.ini，且已有 MV 核时一律按 MV 算。
    rgss = any((src / n).is_file()
               for n in ("RGSS300.dll", "RGSS202E.dll", "RGSS104E.dll", "Game.ini"))
    report["engine_vxace"] = rgss and not report["engine_mv"]

    # 启动器
    launchers = []
    for pat in ("nw.exe", "Game.exe", "nw.dll", "package.nw"):
        for hit in list(src.rglob(pat))[:3]:
            launchers.append(str(hit.relative_to(src)))
    report["launcher"] = launchers[:6]

    # 是否是单文件封装（Enigma / nw 打包成 exe，www 在 exe 里）
    if not report["www_found"] and not report["engine_mv"]:
        big_exe = [p for p in src.rglob("*.exe")
                   if p.stat().st_size > 40 * 1024 * 1024]
        if big_exe:
            report["packed_exe"] = [
                {"path": str(p.relative_to(src)), "size": human(p.stat().st_size)}
                for p in big_exe[:5]
            ]
            report["hint"] = ("像是把 www 塞进 exe 的单文件封装（Enigma Virtual Box 之类）。"
                              "需要先用解包工具把 www 抽出来，不能直接处理。")

    # 加密资源比例
    enc_counts: dict[str, int] = {}
    for ext in ENC_EXT:
        n = sum(1 for _ in www.rglob("*" + ext)) if www.is_dir() else 0
        if n:
            enc_counts[ext] = n
    report["encrypted"] = enc_counts
    report["encrypted_total"] = sum(enc_counts.values())
    report["need_decrypt"] = sum(enc_counts.values()) > 0

    # 加密密钥
    sysjson = www / "data" / "System.json"
    if sysjson.is_file():
        try:
            d = json.loads(sysjson.read_text(encoding="utf-8-sig"))
            key = d.get("encryptionKey") or ""
            report["encryption_key"] = (key[:8] + "…") if key else None
            report["encryption_key_valid"] = len(key) == 32
            report["game_title"] = d.get("gameTitle")

            # MV 1.6+ / 部分工程把数据库拆成独立文件，System.json 里就没有
            # items/armors 了，要先看 data/Items.json、data/Armors.json。
            def _db_count(fname: str, sys_key: str) -> int:
                p = www / "data" / fname
                if p.is_file():
                    try:
                        arr = json.loads(p.read_text(encoding="utf-8-sig"))
                        return max(0, len(arr) - (1 if arr and arr[0] is None else 0))
                    except Exception:
                        pass
                arr = d.get(sys_key) or []
                return max(0, len(arr) - (1 if arr and arr[0] is None else 0))

            report["items"] = _db_count("Items.json", "items")
            report["armors"] = _db_count("Armors.json", "armors")
            report["switches"] = len(d.get("switches", []))
            report["variables"] = len(d.get("variables", []))
        except Exception as ex:
            report["system_error"] = str(ex)

    # 内容规模 + 追加剧情识别（判断是不是含 DLC / 追加剧本的完整版）
    content: dict = {}
    mapinfos = www / "data" / "MapInfos.json"
    if mapinfos.is_file():
        try:
            arr = json.loads(mapinfos.read_text(encoding="utf-8-sig"))
            content["maps"] = sum(1 for m in arr if m)
        except Exception:
            pass
    common = www / "data" / "CommonEvents.json"
    if common.is_file():
        try:
            arr = json.loads(common.read_text(encoding="utf-8-sig"))
            names = [c.get("name") or "" for c in arr if c]
            content["common_events"] = len(names)
            ex_names = [n for n in names if "EX" in n or "追加" in n]
            content["ex_event_count"] = len(ex_names)
            content["ex_events"] = ex_names[:12]
        except Exception:
            pass
    if content:
        report["content"] = content

    # 窗口尺寸（注意：只作参考，APK 版实测可能被改过）
    pkg = www / "package.json"
    if pkg.is_file():
        try:
            d = json.loads(pkg.read_text(encoding="utf-8-sig"))
            win = d.get("window", {})
            report["package_window"] = f'{win.get("width")}x{win.get("height")}'
            report["package_version"] = d.get("version")
        except Exception as ex:
            report["package_error"] = str(ex)

    # 结论
    verdict = []
    if report["engine_vxace"]:
        verdict.append("✗ 这是 RPG Maker VX Ace / XP 项目（RGSS），不是 MV，本工具链不适用。")
    if not report["www_found"]:
        verdict.append("✗ 没找到 www/index.html，可能结构不同或需要先解包。")
    if report["need_decrypt"]:
        ok = report.get("encryption_key_valid")
        verdict.append(
            f"! 资源已加密（{report['encrypted_total']} 个），"
            + ("System.json 里有有效 encryptionKey，可以解密。" if ok
               else "但 System.json 里没有有效 encryptionKey，无法解密。")
        )
    if report["www_found"] and not report["need_decrypt"]:
        verdict.append("✓ www 是明文，可以直接走移植流程。")
    exn = report.get("content", {}).get("ex_event_count") or 0
    if exn:
        verdict.append(
            f"✓ 检测到 EX/追加 剧情事件 {exn} 个、地图 {report['content'].get('maps')} 张，"
            "像是含追加内容（DLC）的完整版。"
        )

    report["verdict"] = verdict

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_decrypt(args) -> int:
    """解密 RPG Maker MV 的 .rpgmvp / .rpgmvo / .rpgmvm。

    算法：文件前 16 字节是固定假头 "RPGMV"+padding，
    紧跟的 16 字节是「原文件前 16 字节 XOR key」，
    再往后是原文件从偏移 16 开始的原样内容。
    """
    www = find_www_root(Path(args.www))
    sysjson = www / "data" / "System.json"
    if not sysjson.is_file():
        eprint(f"找不到 {sysjson}")
        return 2

    targets: list[Path] = []
    for ext in ENC_EXT:
        targets.extend(www.rglob("*" + ext))
    eprint(f"待解密：{len(targets)} 个文件")

    # 没有加密文件时仍要校正开关：可能上次已解密但忘了关 hasEncrypted*，
    # 那种状态下 MV 会去二次解密明文，表现为整包白屏。
    if not targets:
        eprint("没有加密资源，无需解密。")
        return 0 if _fix_encryption_flags(sysjson) else 1

    d = json.loads(sysjson.read_text(encoding="utf-8-sig"))
    key_hex = (d.get("encryptionKey") or "").strip()
    if len(key_hex) != 32:
        eprint(f"encryptionKey 无效（长度 {len(key_hex)}，应为 32）：{key_hex!r}")
        eprint("说明这份资源没有用 MV 内置加密，或者密钥被移除了。")
        return 3

    try:
        key = bytes.fromhex(key_hex)
    except ValueError as ex:
        eprint(f"encryptionKey 不是合法十六进制：{ex}")
        return 3
    if len(key) != HEAD_LEN:
        eprint(f"密钥应为 {HEAD_LEN} 字节，实际 {len(key)} 字节")
        return 3

    if args.limit:
        targets = targets[: args.limit]
        eprint(f"本次限制处理 {len(targets)} 个")

    ok = skip = fail = 0
    errors: list[str] = []
    t0 = time.time()

    for i, src in enumerate(targets, 1):
        dst = src.with_suffix(ENC_EXT[src.suffix.lower()])
        if dst.exists() and not args.overwrite:
            skip += 1
            continue
        try:
            data = src.read_bytes()
        except OSError as ex:
            fail += 1
            if len(errors) < 10:
                errors.append(f"{src.name}: 读取失败 {ex}")
            continue

        if len(data) < FAKE_HEADER_LEN + HEAD_LEN:
            fail += 1
            if len(errors) < 10:
                errors.append(f"{src.name}: 文件太短（{len(data)} 字节）")
            continue

        if not data.startswith(RPGMV_MAGIC):
            fail += 1
            if len(errors) < 10:
                errors.append(f"{src.name}: 没有 RPGMV 假头，可能已经是明文")
            continue

        head = bytes(b ^ k for b, k in zip(data[FAKE_HEADER_LEN:FAKE_HEADER_LEN + HEAD_LEN], key))
        out = head + data[FAKE_HEADER_LEN + HEAD_LEN:]

        # 校验解密结果的头是否像真文件
        if not _looks_like_real(out[:12], dst.suffix.lower()):
            fail += 1
            if len(errors) < 10:
                errors.append(f"{src.name}: 解密后头不对 {out[:8].hex()}")
            continue

        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(out)
        ok += 1

        if args.delete_source:
            try:
                src.unlink()
            except OSError:
                pass

        if i % 500 == 0:
            eprint(f"  {i}/{len(targets)}  ok={ok} skip={skip} fail={fail}  {time.time()-t0:.0f}s")

    eprint(f"完成：解密 {ok}，跳过 {skip}，失败 {fail}，耗时 {time.time()-t0:.0f}s")
    for e in errors:
        eprint("   ", e)

    remain = sum(sum(1 for _ in www.rglob("*" + ext)) for ext in ENC_EXT)
    eprint(f"复查：剩余加密文件 {remain}")

    # 关键：解密完必须关掉 MV 的解密开关，否则 rpg_managers 会按 System.json
    # 的 hasEncryptedImages/Audio 去二次解密已经是明文的文件，整包白屏。
    if remain == 0 and fail == 0:
        if not _fix_encryption_flags(sysjson):
            return 1
    else:
        eprint("! 仍有加密文件或存在失败，未改动 System.json 的加密开关")

    return 0 if fail == 0 else 1


def _fix_encryption_flags(sysjson: Path) -> bool:
    """把 System.json 的 hasEncryptedImages/hasEncryptedAudio 置 false 并去掉密钥。"""
    try:
        d = json.loads(sysjson.read_text(encoding="utf-8-sig"))
    except Exception as ex:
        eprint(f"! 读 {sysjson} 失败：{ex}")
        return False
    before = (d.get("hasEncryptedImages"), d.get("hasEncryptedAudio"))
    if before == (False, False) and "encryptionKey" not in d:
        eprint("System.json 的加密开关已经正确（无需改动）。")
        return True
    d["hasEncryptedImages"] = False
    d["hasEncryptedAudio"] = False
    d.pop("encryptionKey", None)
    try:
        sysjson.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception as ex:
        eprint(f"! 写回 {sysjson} 失败：{ex}（需要手动把 hasEncrypted* 改成 false）")
        return False
    eprint(f"已写回 System.json：hasEncryptedImages {before[0]}->False、"
           f"hasEncryptedAudio {before[1]}->False、已移除 encryptionKey")
    return True


def _looks_like_real(head: bytes, ext: str) -> bool:
    """按扩展名校验解密后的文件头，防止密钥错误导致静默产出坏文件。"""
    if ext in (".png",):
        return head.startswith(b"\x89PNG")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".ogg":
        return head.startswith(b"OggS")
    if ext == ".m4a":
        return len(head) >= 8 and head[4:8] == b"ftyp"
    return True


def cmd_serve(args) -> int:
    """起一个和 iOS 壳行为一致的本地 HTTP 服务，供 PC 端浏览器实测。"""
    import http.server
    import webbrowser

    root = Path(args.www).resolve()
    if not (root / "index.html").is_file():
        eprint(f"警告：{root}/index.html 不存在，可能打不开")

    mime_override = {
        ".html": "text/html; charset=utf-8",
        ".htm": "text/html; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".wav": "audio/wav",
        ".webm": "video/webm",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
        ".ttf": "font/ttf",
        ".otf": "font/otf",
    }
    root_str = str(root)

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "WMServe/1.0"

        def log_message(self, fmt, *a):
            if args.verbose:
                eprint(f"  {self.address_string()} {fmt % a}")

        def do_HEAD(self):
            self._handle(False)

        def do_GET(self):
            self._handle(True)

        def _handle(self, send_body: bool):
            try:
                parsed = urllib.parse.urlsplit(self.path)
                rel = urllib.parse.unquote(parsed.path).lstrip("/") or "index.html"
                target = (root / rel).resolve()

                if not (target == root or str(target).startswith(root_str + os.sep)):
                    self._plain(403, b"Forbidden")
                    return
                if target.is_dir():
                    target = target / "index.html"
                if not target.is_file():
                    self._plain(404, b"Not Found")
                    return

                size = target.stat().st_size
                ext = target.suffix.lower()
                ctype = (mime_override.get(ext)
                         or mimetypes.guess_type(str(target))[0]
                         or "application/octet-stream")

                start, end, status = 0, max(size - 1, 0), 200
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes=") and size > 0:
                    spec = rng[len("bytes="):].split(",")[0]
                    a, _, b = spec.partition("-")
                    if a == "" and b.strip():
                        start = max(size - int(b), 0)
                    else:
                        start = int(a) if a.strip() else 0
                        if b.strip():
                            end = min(int(b), size - 1)
                    status = 206
                if start > end:
                    self._plain(416, b"Range Not Satisfiable")
                    return

                length = 0 if size == 0 else end - start + 1
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header(
                    "Cache-Control",
                    "no-cache" if ext in (".json", ".js") else "public, max-age=600",
                )
                self.end_headers()

                if not send_body or length == 0:
                    return

                with open(target, "rb") as f:
                    f.seek(start)
                    left = length
                    while left > 0:
                        chunk = f.read(min(262144, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _plain(self, code: int, body: bytes):
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    url = f"http://127.0.0.1:{args.port}/"
    try:
        httpd = http.server.ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as ex:
        eprint(f"端口 {args.port} 起不来：{ex}\n换个端口：--port 8081")
        return 2

    eprint("=" * 56)
    eprint(f"  地址：{url}")
    eprint(f"  根目录：{root}")
    eprint("  这是和 iOS 壳完全一致的加载方式（本地 HTTP + Range + no-cache for json）")
    eprint("  Ctrl+C 停止")
    eprint("=" * 56)

    if args.open:
        webbrowser.open(url)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        eprint("\n已停止")
    finally:
        httpd.server_close()
    return 0


# ---------------------------------------------------------------- zip


def cmd_zip(args) -> int:
    root = Path(args.www)
    out = Path(args.out)
    if out.exists() and not args.force:
        eprint(f"{out} 已存在，加 --force 覆盖")
        return 2

    files = [p for p in root.rglob("*") if p.is_file()]
    eprint(f"打包 {len(files)} 个文件 → {out}")

    # level 0 必须用 ZIP_STORED 才是真正的 method 0；ZIP_DEFLATED+level0 仍会写出
    # method 8 的空压缩块，解包端得走 deflate 分支。
    if args.level == 0:
        mode, kws = zipfile.ZIP_STORED, {}
    else:
        mode, kws = zipfile.ZIP_DEFLATED, {"compresslevel": args.level}

    t0 = time.time()
    with zipfile.ZipFile(out, "w", mode, **kws) as z:
        for i, p in enumerate(files, 1):
            arc = Path("www") / p.relative_to(root)
            z.write(p, arc.as_posix())
            if i % 5000 == 0:
                eprint(f"  {i}/{len(files)}  {time.time()-t0:.0f}s")

    eprint(f"完成：{human(out.stat().st_size)}，耗时 {time.time()-t0:.0f}s")
    return 0


# ---------------------------------------------------------------- verify-ipa


def cmd_verify_ipa(args) -> int:
    ipa = Path(args.ipa)
    if not ipa.is_file():
        eprint(f"IPA 不存在：{ipa}")
        return 2

    eprint(f"文件：{ipa}  大小：{human(ipa.stat().st_size)}")

    with zipfile.ZipFile(ipa) as z:
        names = z.namelist()
        apps = sorted({n.split("/")[1] for n in names if n.startswith("Payload/") and "/" in n[8:]})
        eprint(f"Payload 内的 .app：{apps}")

        exe_name = None
        for n in names:
            # Payload/Xxx.app/Xxx （可执行文件在 app 根目录，与 app 同名）
            parts = n.split("/")
            if len(parts) == 3 and parts[0] == "Payload" and parts[1].endswith(".app"):
                if parts[2] == parts[1][:-4]:
                    exe_name = n
                    break
        if not exe_name:
            eprint("找不到主可执行文件")
            return 3

        eprint(f"主可执行文件：{exe_name}")
        data = z.read(exe_name)

    eprint(f"可执行文件大小：{human(len(data))}")

    import struct

    magic = struct.unpack("<I", data[:4])[0]
    if magic not in (0xFEEDFACE, 0xFEEDFACF):
        eprint(f"不是 Mach-O（magic={magic:#x}）")
        return 4
    is64 = magic == 0xFEEDFACF

    ncmds = struct.unpack("<I", data[16:20])[0]
    off = 32
    sig_off = None
    cmds_found = []
    for _ in range(ncmds):
        cmd, size = struct.unpack("<II", data[off:off + 8])
        base = cmd & 0x7FFFFFFF
        cmds_found.append(base)
        if base == 0x1D:
            sig_off = struct.unpack("<I", data[off + 8:off + 12])[0]
        off += size

    eprint(f"架构：{'arm64/64-bit' if is64 else '32-bit'}，加载命令 {ncmds} 条")

    if sig_off is None:
        eprint("✗ 没有 LC_CODE_SIGNATURE —— 全能签这类工具会签名失败")
        return 5

    smagic = struct.unpack("<I", data[sig_off:sig_off + 4])[0]
    if smagic != 0xFADE0CC0:
        eprint(f"✗ 签名段魔数不对：{smagic:#x}（应为 0xfade0cc0）")
        return 6

    eprint(f"✓ LC_CODE_SIGNATURE @ {sig_off:#x}，魔数 0xfade0cc0")
    eprint("✓ IPA 可以拿去自签")
    return 0


# ---------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser(prog="wm", description="冬日狂想曲 iOS 资源工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract", help="从 APK 抽出 assets/www")
    p.add_argument("apk")
    p.add_argument("-o", "--out", required=True)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("audit", help="体检 www")
    p.add_argument("www")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("fix-audio", help="修正音频格式")
    p.add_argument("www")
    p.add_argument("--ffmpeg")
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--limit", type=int, default=0, help="只处理前 N 个（试跑用）")
    p.set_defaults(func=cmd_fix_audio)

    p = sub.add_parser("clean-ads", help="清理广告文本")
    p.add_argument("www")
    p.add_argument("--title", default="冬日狂想曲")
    p.set_defaults(func=cmd_clean_ads)

    p = sub.add_parser("check-pc", help="体检 PC 版目录（引擎/加密/结构）")
    p.add_argument("path")
    p.set_defaults(func=cmd_check_pc)

    p = sub.add_parser("decrypt", help="解密 .rpgmvp/.rpgmvo/.rpgmvm")
    p.add_argument("www")
    p.add_argument("--delete-source", action="store_true", help="解密成功后删掉原加密文件")
    p.add_argument("--overwrite", action="store_true", help="覆盖已存在的解密结果")
    p.add_argument("--limit", type=int, default=0, help="只处理前 N 个（试跑用）")
    p.set_defaults(func=cmd_decrypt)

    p = sub.add_parser("serve", help="本地起服务，用浏览器实测（等同 iOS 壳加载方式）")
    p.add_argument("www")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--open", action="store_true", help="自动打开浏览器")
    p.add_argument("--verbose", action="store_true", help="打印每个请求")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("merge", help="把 DLC 目录覆盖合并进 www")
    p.add_argument("--dlc", required=True)
    p.add_argument("--into", required=True)
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("zip", help="打包 www.zip")
    p.add_argument("www")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--level", type=int, default=0,
                   help="0=不压缩(STORED，推荐，图片音频本已压缩)；1-9=deflate")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_zip)

    p = sub.add_parser("verify-ipa", help="校验 IPA 签名段")
    p.add_argument("ipa")
    p.set_defaults(func=cmd_verify_ipa)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
