import UIKit
import WebKit
import UniformTypeIdentifiers

/// 游戏容器。
///
/// 架构要点：资源有两处来源，运行时按优先级取。
/// ① `<Documents>/www/`：用户在 App 内导入或用「文件」App 拷进去的，可随时替换；
/// ② App bundle 里的 `www/`：成品包内置资源，装上即玩，不需要任何导入步骤。
/// 两处都走本地 HTTP 服务加载（自定义 scheme 下 localStorage 不可靠，
/// 会废掉 MV 的 ConfigManager 存档）。
final class GameViewController: UIViewController {

    private var webView: WKWebView!
    private var server: LocalHTTPServer?

    private let overlayView = UIView()
    private let spinner = UIActivityIndicatorView(style: .large)
    private let statusLabel = UILabel()

    private var logs: [String] = []
    private var readyWatchdog: DispatchWorkItem?

    private var documentRoot: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }
    /// 用户导入 / 更新到「文件」目录的资源。
    private var documentGameRoot: URL {
        documentRoot.appendingPathComponent("www", isDirectory: true)
    }
    /// 打进 App bundle 的资源（成品包用）；没有内置资源时为 nil。
    private var bundleGameRoot: URL? {
        guard let res = Bundle.main.resourceURL else { return nil }
        let dir = res.appendingPathComponent("www", isDirectory: true)
        let entry = dir.appendingPathComponent("index.html")
        return FileManager.default.fileExists(atPath: entry.path) ? dir : nil
    }
    /// 实际加载根：Documents 里导入过就用它（便于整体替换），否则用 bundle 内置资源。
    private var gameRoot: URL {
        if FileManager.default.fileExists(
            atPath: documentGameRoot.appendingPathComponent("index.html").path) {
            return documentGameRoot
        }
        return bundleGameRoot ?? documentGameRoot
    }
    private var gameEntry: URL {
        gameRoot.appendingPathComponent("index.html")
    }

    // MARK: - Lifecycle

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        buildWebView()
        buildOverlay()
        NotificationCenter.default.addObserver(
            self, selector: #selector(appBecameActive),
            name: .wmAppBecameActive, object: nil
        )
        load()
    }

    override var prefersStatusBarHidden: Bool { true }
    override var prefersHomeIndicatorAutoHidden: Bool { true }
    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { .landscape }

    deinit {
        NotificationCenter.default.removeObserver(self)
    }

    @objc private func appBecameActive() {
        // 原生音频会话已由 AppDelegate 重新激活，这里让 WebView 侧的插件跟进
        webView?.evaluateJavaScript("window.dispatchEvent(new Event('wm-resume'));", completionHandler: nil)

        // 用户可能是去「文件」App 里拷资源后切回来，重新检测一次
        if server == nil, FileManager.default.fileExists(atPath: gameEntry.path) {
            load()
        }
    }

    // MARK: - UI

    private func buildWebView() {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        // 关键：允许无手势自动播放，避免切后台回来必须点一下才出声
        config.mediaTypesRequiringUserActionForPlayback = []
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        config.preferences.javaScriptCanOpenWindowsAutomatically = true
        config.suppressesIncrementalRendering = false

        let controller = WKUserContentController()
        controller.add(self, name: "wmLog")
        controller.add(self, name: "wmAction")
        controller.addUserScript(WKUserScript(
            source: GameViewController.consoleBridge,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: false
        ))

        config.userContentController = controller

        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.backgroundColor = .black
        webView.isOpaque = false
        webView.scrollView.bounces = false
        webView.scrollView.isScrollEnabled = false
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        webView.allowsBackForwardNavigationGestures = false
        webView.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(webView)

        NSLayoutConstraint.activate([
            webView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            webView.topAnchor.constraint(equalTo: view.topAnchor),
            webView.bottomAnchor.constraint(equalTo: view.bottomAnchor)
        ])
    }

    private func buildOverlay() {
        overlayView.backgroundColor = UIColor(red: 0.05, green: 0.06, blue: 0.09, alpha: 1)
        overlayView.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(overlayView)

        spinner.color = .white
        spinner.translatesAutoresizingMaskIntoConstraints = false
        overlayView.addSubview(spinner)

        statusLabel.textColor = UIColor(white: 0.75, alpha: 1)
        statusLabel.font = .systemFont(ofSize: 15, weight: .medium)
        statusLabel.textAlignment = .center
        statusLabel.numberOfLines = 0
        statusLabel.text = "正在启动…"
        statusLabel.translatesAutoresizingMaskIntoConstraints = false
        overlayView.addSubview(statusLabel)

        NSLayoutConstraint.activate([
            overlayView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            overlayView.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            overlayView.topAnchor.constraint(equalTo: view.topAnchor),
            overlayView.bottomAnchor.constraint(equalTo: view.bottomAnchor),

            spinner.centerXAnchor.constraint(equalTo: overlayView.centerXAnchor),
            spinner.centerYAnchor.constraint(equalTo: overlayView.centerYAnchor, constant: -20),

            statusLabel.centerXAnchor.constraint(equalTo: overlayView.centerXAnchor),
            statusLabel.topAnchor.constraint(equalTo: spinner.bottomAnchor, constant: 16),
            statusLabel.widthAnchor.constraint(lessThanOrEqualTo: overlayView.widthAnchor, multiplier: 0.7)
        ])

        overlayView.isHidden = true
    }

    private func showOverlay(_ text: String) {
        statusLabel.text = text
        overlayView.isHidden = false
        spinner.startAnimating()
        view.bringSubviewToFront(overlayView)
    }

    private func hideOverlay() {
        overlayView.isHidden = true
        spinner.stopAnimating()
    }

    // MARK: - Loading

    private func load() {
        readyWatchdog?.cancel()
        server?.stop()
        server = nil

        let fm = FileManager.default
        try? fm.createDirectory(at: documentRoot, withIntermediateDirectories: true)

        // 1.1GB 资源不能进 iCloud 备份：会让备份体积爆炸并拖慢/中断备份
        excludeFromBackup(documentRoot)

        // 用户把 www.zip 放进本 App 的「文件」目录时，启动就自动解包，
        // 省掉一遍逐个文件拷贝（6.8 万个小文件在「文件」App 里非常慢）。
        let zipURL = documentRoot.appendingPathComponent("www.zip")
        if fm.fileExists(atPath: zipURL.path),
           !fm.fileExists(atPath: gameEntry.path) {
            importZip(zipURL)
            return
        }

        guard fm.fileExists(atPath: gameEntry.path) else {
            loadSetupPage(reason: nil)
            return
        }

        do {
            let server = LocalHTTPServer(root: gameRoot)
            try server.start()
            self.server = server

            let url = URL(string: "http://127.0.0.1:\(server.port)/index.html")!
            NSLog("[WM] serving \(gameRoot.path) at \(url.absoluteString)")
            showOverlay("正在加载游戏资源…")
            webView.load(URLRequest(url: url))
            armWatchdog()
        } catch {
            loadSetupPage(reason: "本地服务器启动失败：\(error.localizedDescription)")
        }
    }

    // MARK: - ZIP 导入

    /// 解包 `zipURL` 到 `<Documents>/www/`，结束后直接进游戏。
    ///
    /// 先解到暂存目录再归位，是因为 zip 里可能带 `www/` 前缀（打包含前缀时）
    /// 也可能不带（用户自己压的），直接解到 www 会撞出 www/www 这种多套一层。
    private func importZip(_ zipURL: URL) {
        showOverlay("正在解包游戏资源…\n请勿锁屏或退出。")

        let fm = FileManager.default
        let staging = documentRoot.appendingPathComponent(".import", isDirectory: true)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            var lastPercent = -1
            do {
                try? fm.removeItem(at: staging)
                try fm.createDirectory(at: staging, withIntermediateDirectories: true)

                try ZipExtractor.extract(zipURL, to: staging) { p in
                    let percent = p.total > 0 ? p.done * 100 / p.total : 0
                    guard percent != lastPercent else { return }
                    lastPercent = percent
                    DispatchQueue.main.async {
                        self.statusLabel.text =
                            "正在解包游戏资源… \(percent)%\n（\(p.done)/\(p.total)）"
                    }
                }

                // 归位：带前缀 / 不带前缀都认
                let nested = staging.appendingPathComponent("www", isDirectory: true)
                let source: URL
                if fm.fileExists(atPath: nested.appendingPathComponent("index.html").path) {
                    source = nested
                } else if fm.fileExists(atPath: staging.appendingPathComponent("index.html").path) {
                    source = staging
                } else {
                    throw ZipExtractor.Failure.truncated("zip 里找不到 www/index.html")
                }

                // 只能落到 Documents：bundle 是只读的，不能往里搬
                try? fm.removeItem(at: self.documentGameRoot)
                try fm.moveItem(at: source, to: self.documentGameRoot)
                try? fm.removeItem(at: staging)

                DispatchQueue.main.async {
                    try? fm.removeItem(at: zipURL)
                    self.append(log: "[WM] unzip done -> \(self.gameRoot.path)")
                    self.load()
                }
            } catch {
                DispatchQueue.main.async {
                    self.showOverlay("解包失败：\(error.localizedDescription)")
                    self.append(log: "[WM] unzip failed: \(error)")
                    DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) {
                        self.loadSetupPage(reason: error.localizedDescription)
                    }
                }
            }
        }
    }

    private func presentZipPicker() {
        var types: [UTType] = []
        if let z = UTType(filenameExtension: "zip") { types = [z] }
        let picker = UIDocumentPickerViewController(forOpeningContentTypes: types)
        picker.delegate = self
        picker.allowsMultipleSelection = false
        picker.shouldShowFileExtensions = true
        present(picker, animated: true)
    }

    private func loadSetupPage(reason: String?) {
        // Web 是以 folder 形式打进 bundle 的，所以通常在 Web/ 子目录里；
        // 但若以后改成平铺资源，根目录也要能找到。
        let setupURL = Bundle.main.url(forResource: "setup", withExtension: "html", subdirectory: "Web")
            ?? Bundle.main.url(forResource: "setup", withExtension: "html")
        guard let url = setupURL else {
            showOverlay("缺少引导页，请重新打包安装。")
            return
        }
        hideOverlay()
        webView.loadFileURL(url, allowingReadAccessTo: Bundle.main.bundleURL)
        if let reason = reason {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { [weak self] in
                self?.webView.evaluateJavaScript(
                    "window.wmSetError && window.wmSetError(\(GameViewController.jsString(reason)));",
                    completionHandler: nil
                )
            }
        }
    }

    /// 白屏看门狗：MV 起来后 SceneManager / Graphics 一定存在。
    private func armWatchdog() {
        let work = DispatchWorkItem { [weak self] in
            guard let self = self else { return }
            self.webView.evaluateJavaScript(
                "(function(){ try { return !!(window.SceneManager && window.Graphics && Graphics._width); } catch(e) { return false; } })()"
            ) { result, _ in
                let ok = (result as? Bool) ?? false
                if !ok {
                    self.showOverlay("游戏没有启动起来。\n摇一摇手机可查看日志。")
                }
            }
        }
        readyWatchdog = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 25, execute: work)
    }

    // MARK: - Diagnostics

    override func motionEnded(_ motion: UIEvent.EventSubtype, with event: UIEvent?) {
        guard motion == .motionShake else { return }
        presentLogs()
    }

    private func presentLogs() {
        let text = logs.isEmpty ? "(暂无日志)" : logs.joined(separator: "\n")

        let vc = UIViewController()
        vc.view.backgroundColor = UIColor(white: 0.08, alpha: 1)

        let textView = UITextView()
        textView.text = text
        textView.textColor = UIColor(white: 0.9, alpha: 1)
        textView.backgroundColor = .clear
        textView.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        textView.isEditable = false
        textView.translatesAutoresizingMaskIntoConstraints = false
        vc.view.addSubview(textView)

        let close = UIButton(type: .system)
        close.setTitle("关闭", for: .normal)
        close.titleLabel?.font = .systemFont(ofSize: 16, weight: .semibold)
        close.translatesAutoresizingMaskIntoConstraints = false
        close.addAction(UIAction { _ in vc.dismiss(animated: true) }, for: .touchUpInside)
        vc.view.addSubview(close)

        NSLayoutConstraint.activate([
            textView.leadingAnchor.constraint(equalTo: vc.view.safeAreaLayoutGuide.leadingAnchor, constant: 12),
            textView.trailingAnchor.constraint(equalTo: vc.view.safeAreaLayoutGuide.trailingAnchor, constant: -12),
            textView.topAnchor.constraint(equalTo: vc.view.safeAreaLayoutGuide.topAnchor, constant: 8),
            textView.bottomAnchor.constraint(equalTo: close.topAnchor, constant: -8),

            close.centerXAnchor.constraint(equalTo: vc.view.centerXAnchor),
            close.bottomAnchor.constraint(equalTo: vc.view.safeAreaLayoutGuide.bottomAnchor, constant: -10),
            close.heightAnchor.constraint(equalToConstant: 40)
        ])

        vc.modalPresentationStyle = .fullScreen
        present(vc, animated: true)
    }

    private func append(log: String) {
        logs.append(log)
        if logs.count > 400 { logs.removeFirst(logs.count - 400) }
        if !overlayView.isHidden, log.hasPrefix("error") {
            statusLabel.text = log
        }
    }

    // MARK: - Helpers

    private func excludeFromBackup(_ url: URL) {
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var target = url
        do {
            try target.setResourceValues(values)
        } catch {
            NSLog("[WM] 排除备份失败 \(url.path): \(error)")
        }
    }

    private static func jsString(_ value: String) -> String {
        let escaped = value
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "\n", with: "\\n")
        return "\"\(escaped)\""
    }

    /// 注入到文档开始：接管 console 并把错误回传原生。
    /// 自签环境下连不上 Safari 调试器，这是唯一的排错通道。
    private static let consoleBridge = #"""
    (function () {
      if (window.__wmBridgeInstalled) { return; }
      window.__wmBridgeInstalled = true;
      window.__wmLog = [];
      function emit(level, text) {
        try {
          window.__wmLog.push(level + ': ' + text);
          if (window.__wmLog.length > 300) { window.__wmLog.shift(); }
          if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.wmLog) {
            window.webkit.messageHandlers.wmLog.postMessage(level + ': ' + text);
          }
        } catch (e) {}
      }
      function fmt(args) {
        var out = [];
        for (var i = 0; i < args.length; i++) {
          var a = args[i];
          try {
            if (a instanceof Error) { out.push(a.message + ' @ ' + (a.stack || '')); }
            else if (typeof a === 'object' && a !== null) { out.push(JSON.stringify(a)); }
            else { out.push(String(a)); }
          } catch (e) { out.push('[unserializable]'); }
        }
        return out.join(' ');
      }
      ['log', 'warn', 'error'].forEach(function (level) {
        var orig = console[level];
        console[level] = function () {
          emit(level, fmt(arguments));
          if (orig) { try { orig.apply(console, arguments); } catch (e) {} }
        };
      });
      window.addEventListener('error', function (e) {
        emit('error', (e.message || 'error') + ' @ ' + (e.filename || '?') + ':' + (e.lineno || 0));
      }, true);
      window.addEventListener('unhandledrejection', function (e) {
        emit('error', 'unhandledrejection: ' + fmt([e.reason]));
      });
      window.wmBridge = { emit: emit };
    })();
    """#
}

// MARK: - WKScriptMessageHandler

extension GameViewController: WKScriptMessageHandler {

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        if message.name == "wmLog" {
            if let text = message.body as? String { append(log: text) }
            return
        }
        guard message.name == "wmAction", let action = message.body as? String else { return }

        switch action {
        case "reload":
            load()
        case "openFiles":
            // shareddocuments:// 会直接打开「文件」App 中本 App 的文件夹
            if let url = URL(string: "shareddocuments://") {
                UIApplication.shared.open(url, options: [:]) { ok in
                    if !ok {
                        self.webView.evaluateJavaScript(
                            "window.wmSetError && window.wmSetError('无法自动打开「文件」App，请手动打开。');",
                            completionHandler: nil
                        )
                    }
                }
            }
        case "logs":
            presentLogs()
        case "pickZip":
            presentZipPicker()
        default:
            break
        }
    }
}

// MARK: - 选 zip 导入

extension GameViewController: UIDocumentPickerDelegate {

    func documentPicker(_ controller: UIDocumentPickerViewController,
                        didPickDocumentsAt urls: [URL]) {
        guard let src = urls.first else { return }
        // 选择器给的是安全作用域 URL，必须先取得访问权再拷贝到本地。
        let scoped = src.startAccessingSecurityScopedResource()
        defer { if scoped { src.stopAccessingSecurityScopedResource() } }

        let local = documentRoot.appendingPathComponent("www.zip")
        do {
            try? FileManager.default.removeItem(at: local)
            try FileManager.default.copyItem(at: src, to: local)
            importZip(local)
        } catch {
            showOverlay("读取所选文件失败：\(error.localizedDescription)")
        }
    }

    func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
        append(log: "[WM] zip picker cancelled")
    }
}

// MARK: - WKNavigationDelegate

extension GameViewController: WKNavigationDelegate {

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        readyWatchdog?.cancel()
        // 给 MV 一点时间建画布，再撤掉遮罩
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
            self?.hideOverlay()
        }
    }

    func webView(_ webView: WKWebView,
                 didFail navigation: WKNavigation!,
                 withError error: Error) {
        append(log: "error: navigation failed \(error.localizedDescription)")
        showOverlay("加载失败：\(error.localizedDescription)\n摇一摇查看日志")
    }

    func webView(_ webView: WKWebView,
                 didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        append(log: "error: provisional navigation failed \(error.localizedDescription)")
        showOverlay("加载失败：\(error.localizedDescription)\n摇一摇查看日志")
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        // 内存吃紧被杀。记录后自动重试一次，比直接白屏好。
        append(log: "error: WebContent 进程被系统回收（内存不足）")
        showOverlay("内存不足，正在重试…")
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in
            self?.load()
        }
    }
}
