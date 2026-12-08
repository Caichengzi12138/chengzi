# 冬日狂想曲 · iOS 移植（含 DLC）

薄壳 + 外部资源架构：IPA 只有 2~3MB，1.7GB 游戏资源通过 App 内导入，避免自签工具
因为包体过大在启动时被系统杀掉（HANDOFF 记录过 1.16GB 包 38 秒闪退）。

## 构建

推送到 main 后由 GitHub Actions 产出 `WinterMemories.ipa`：

1. `macos-latest` 上 `xcodegen generate`
2. `xcodebuild` 完全关闭签名编译
3. `ldid -S` 注入 ad-hoc 签名段（否则全能签找不到 `LC_CODE_SIGNATURE`）
4. 校验签名魔数 `fade0cc0` 后打包 IPA

本地需要 macOS：`brew install xcodegen ldid && xcodegen generate && xcodebuild ...`

## 装完怎么玩

1. 全能签安装 IPA
2. 首次启动是引导页，三种导入方式，推荐「选择 www.zip 导入」（只传一个文件）
3. 也可以把 `www.zip` 丢进「我的 iPhone → 冬日狂想曲」，下次启动自动解包
4. 游戏内左上角齿轮 = 作弊面板；黑边里的 MENU 按钮 = 原版右键菜单（好感度/成就面板）

## 目录

| 路径 | 作用 |
| --- | --- |
| `Sources/LocalHTTPServer.swift` | 127.0.0.1 本地 HTTP 服务（Network.framework），给 WKWebView 提供资源 |
| `Sources/GameViewController.swift` | WKWebView 容器、ZIP 导入、看门狗、日志 |
| `Sources/ZipExtractor.swift` | 最小 ZIP 解包（中央目录 + STORED/deflate） |
| `Web/setup.html` | 资源导入引导页 |
| `tools/` | 资源处理与端到端验证（解密、音频转码、CDP 自动试玩） |

## 资源包

`tools/wm.py` 提供 `decrypt` / `fix-audio` / `clean-ads` / `zip` / `verify-ipa`。
`zip` 默认 STORED（图片音频本已压缩，deflate 没收益）。
