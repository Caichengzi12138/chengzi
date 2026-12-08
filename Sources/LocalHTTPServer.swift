import Foundation
import Network

/// 极简本地 HTTP/1.1 服务器。
///
/// 为什么不用 WKURLSchemeHandler：
///   1. 自定义 scheme 下 localStorage 行为不确定，而 RPG Maker MV 的 ConfigManager 依赖它；
///   2. Range / MIME / 缓存语义要自己补全，音频与字体容易出问题；
///   3. 自建 scheme 的 origin 是 `game://local`，部分 Web API 受限。
/// 起一个 127.0.0.1 上的真 HTTP 服务，网页侧完全感知不到差异。
final class LocalHTTPServer {

    private let root: URL
    private let queue = DispatchQueue(label: "wm.http", qos: .userInitiated, attributes: .concurrent)
    private var listener: NWListener?
    private(set) var port: UInt16 = 0

    init(root: URL) {
        self.root = root.standardizedFileURL
    }

    // MARK: - Lifecycle

    func start() throws {
        let params = NWParameters.tcp
        params.allowLocalEndpointReuse = true
        params.requiredInterfaceType = .loopback

        let listener = try NWListener(using: params, on: .any)
        self.listener = listener

        let ready = DispatchSemaphore(value: 0)
        listener.stateUpdateHandler = { state in
            switch state {
            case .ready:
                self.port = listener.port?.rawValue ?? 0
                ready.signal()
            case .failed, .cancelled:
                ready.signal()
            default:
                break
            }
        }
        listener.newConnectionHandler = { [weak self] conn in
            guard let self = self else { conn.cancel(); return }
            conn.start(queue: self.queue)
            self.readRequest(conn: conn, buffer: Data())
        }
        listener.start(queue: queue)

        if ready.wait(timeout: .now() + 5) == .timedOut || port == 0 {
            listener.cancel()
            self.listener = nil
            throw NSError(domain: "LocalHTTPServer", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "本地服务器启动失败（端口未就绪）"])
        }
    }

    func stop() {
        listener?.cancel()
        listener = nil
    }

    // MARK: - Request reading

    private func readRequest(conn: NWConnection, buffer: Data) {
        conn.receive(minimumIncompleteLength: 1, maximumLength: 64 * 1024) { [weak self] data, _, isComplete, error in
            guard let self = self else { conn.cancel(); return }
            var buf = buffer
            if let d = data, !d.isEmpty { buf.append(d) }

            if let sep = buf.range(of: Data("\r\n\r\n".utf8)) {
                let head = buf.subdata(in: 0..<sep.lowerBound)
                self.respond(conn: conn, head: head)
                return
            }
            if error != nil || isComplete || buf.count > 1 << 20 {
                conn.cancel()
                return
            }
            self.readRequest(conn: conn, buffer: buf)
        }
    }

    // MARK: - Response

    private func respond(conn: NWConnection, head: Data) {
        guard let text = String(data: head, encoding: .utf8) else { conn.cancel(); return }
        let lines = text.components(separatedBy: "\r\n")
        guard let requestLine = lines.first else { conn.cancel(); return }

        let parts = requestLine.split(separator: " ", omittingEmptySubsequences: true)
        guard parts.count >= 2 else { conn.cancel(); return }

        let method = String(parts[0]).uppercased()
        var rawPath = String(parts[1])
        if let q = rawPath.firstIndex(of: "?") { rawPath = String(rawPath[..<q]) }

        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let key = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            headers[key] = value
        }

        let keepAlive = !((headers["connection"] ?? "").lowercased().contains("close"))

        // 解析目标文件
        let decoded = rawPath.removingPercentEncoding ?? rawPath
        var relative = decoded
        while relative.hasPrefix("/") { relative.removeFirst() }
        if relative.isEmpty { relative = "index.html" }

        var target = root.appendingPathComponent(relative).standardizedFileURL
        let rootPath = root.path
        guard target.path == rootPath || target.path.hasPrefix(rootPath + "/") else {
            sendSimple(conn: conn, status: "403 Forbidden", body: Data("Forbidden".utf8), keepAlive: keepAlive)
            return
        }

        var isDir: ObjCBool = false
        if FileManager.default.fileExists(atPath: target.path, isDirectory: &isDir), isDir.boolValue {
            target = target.appendingPathComponent("index.html")
        }

        guard FileManager.default.fileExists(atPath: target.path) else {
            sendSimple(conn: conn, status: "404 Not Found",
                       body: Data("Not Found: \(relative)".utf8), keepAlive: keepAlive)
            return
        }

        guard let attrs = try? FileManager.default.attributesOfItem(atPath: target.path),
              let total = (attrs[.size] as? NSNumber)?.intValue else {
            sendSimple(conn: conn, status: "500 Internal Server Error", body: Data(), keepAlive: keepAlive)
            return
        }

        // Range 支持（音频 / 视频 / 字体）
        var start = 0
        var end = max(total - 1, 0)
        var partial = false
        if total > 0, let rangeHeader = headers["range"], rangeHeader.hasPrefix("bytes=") {
            let spec = rangeHeader.dropFirst("bytes=".count).split(separator: ",")[0]
            let comps = spec.split(separator: "-", omittingEmptySubsequences: false)
            if comps.count == 2 {
                let a = String(comps[0]).trimmingCharacters(in: .whitespaces)
                let b = String(comps[1]).trimmingCharacters(in: .whitespaces)
                if a.isEmpty, let suffix = Int(b) {
                    start = max(total - suffix, 0); end = total - 1; partial = true
                } else if let s = Int(a) {
                    start = s
                    end = b.isEmpty ? total - 1 : min(Int(b) ?? (total - 1), total - 1)
                    partial = true
                }
            }
            if start > end || start >= total {
                var h = "HTTP/1.1 416 Range Not Satisfiable\r\n"
                h += "Content-Range: bytes */\(total)\r\n"
                h += "Content-Length: 0\r\nConnection: close\r\n\r\n"
                conn.send(content: Data(h.utf8), completion: .contentProcessed { _ in conn.cancel() })
                return
            }
        }

        let length = total == 0 ? 0 : (end - start + 1)
        let mime = LocalHTTPServer.mimeType(for: target.pathExtension)
        let bodyAllowed = method != "HEAD"

        var header = partial ? "HTTP/1.1 206 Partial Content\r\n" : "HTTP/1.1 200 OK\r\n"
        header += "Content-Type: \(mime)\r\n"
        header += "Content-Length: \(length)\r\n"
        header += "Accept-Ranges: bytes\r\n"
        if partial { header += "Content-Range: bytes \(start)-\(end)/\(total)\r\n" }
        header += "Cache-Control: \(LocalHTTPServer.cacheControl(for: target.pathExtension))\r\n"
        header += "Access-Control-Allow-Origin: *\r\n"
        header += "Connection: \(keepAlive ? "keep-alive" : "close")\r\n"
        header += "\r\n"

        conn.send(content: Data(header.utf8), completion: .contentProcessed { [weak self] error in
            guard let self = self else { conn.cancel(); return }
            if error != nil { conn.cancel(); return }
            if !bodyAllowed || length == 0 {
                self.finish(conn: conn, keepAlive: keepAlive)
                return
            }
            self.streamFile(conn: conn, url: target, offset: start, length: length, keepAlive: keepAlive)
        })
    }

    private func finish(conn: NWConnection, keepAlive: Bool) {
        if keepAlive {
            readRequest(conn: conn, buffer: Data())
        } else {
            conn.cancel()
        }
    }

    private func sendSimple(conn: NWConnection, status: String, body: Data, keepAlive: Bool) {
        var header = "HTTP/1.1 \(status)\r\n"
        header += "Content-Type: text/plain; charset=utf-8\r\n"
        header += "Content-Length: \(body.count)\r\n"
        header += "Connection: \(keepAlive ? "keep-alive" : "close")\r\n\r\n"
        var payload = Data(header.utf8)
        payload.append(body)
        conn.send(content: payload, completion: .contentProcessed { [weak self] _ in
            self?.finish(conn: conn, keepAlive: keepAlive)
        })
    }

    /// 分块发送，避免把大文件整体读进内存（1GB 资源下这是生死线）。
    private func streamFile(conn: NWConnection, url: URL, offset: Int, length: Int, keepAlive: Bool) {
        guard let handle = try? FileHandle(forReadingFrom: url) else {
            conn.cancel(); return
        }
        do { try handle.seek(toOffset: UInt64(offset)) } catch { handle.closeFile(); conn.cancel(); return }

        let chunkSize = 256 * 1024
        var remaining = length

        func pump() {
            if remaining <= 0 {
                try? handle.close()
                self.finish(conn: conn, keepAlive: keepAlive)
                return
            }
            let want = min(chunkSize, remaining)
            let data: Data?
            do { data = try handle.read(upToCount: want) } catch { data = nil }
            guard let chunk = data, !chunk.isEmpty else {
                try? handle.close()
                conn.cancel()
                return
            }
            remaining -= chunk.count
            let last = remaining <= 0
            conn.send(content: chunk, isComplete: false, completion: .contentProcessed { error in
                if error != nil {
                    try? handle.close(); conn.cancel(); return
                }
                if last {
                    try? handle.close()
                    self.finish(conn: conn, keepAlive: keepAlive)
                } else {
                    self.queue.async { pump() }
                }
            })
        }
        pump()
    }

    // MARK: - Metadata

    private static func cacheControl(for ext: String) -> String {
        switch ext.lowercased() {
        case "json", "js":
            // 这两个是我们会反复改的，禁止缓存，方便迭代
            return "no-cache"
        default:
            return "public, max-age=604800"
        }
    }

    static func mimeType(for ext: String) -> String {
        switch ext.lowercased() {
        case "html", "htm": return "text/html; charset=utf-8"
        case "js", "mjs":   return "application/javascript; charset=utf-8"
        case "json":        return "application/json; charset=utf-8"
        case "css":         return "text/css; charset=utf-8"
        case "txt", "log":  return "text/plain; charset=utf-8"
        case "xml":         return "application/xml; charset=utf-8"
        case "png":         return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "gif":         return "image/gif"
        case "webp":        return "image/webp"
        case "svg":         return "image/svg+xml"
        case "ico":         return "image/x-icon"
        case "bmp":         return "image/bmp"
        case "m4a", "mp4":  return "audio/mp4"
        case "aac":         return "audio/aac"
        case "mp3":         return "audio/mpeg"
        case "ogg", "oga":  return "audio/ogg"
        case "wav":         return "audio/wav"
        case "webm":        return "video/webm"
        case "woff":        return "font/woff"
        case "woff2":       return "font/woff2"
        case "ttf":         return "font/ttf"
        case "otf":         return "font/otf"
        case "wasm":        return "application/wasm"
        case "eff":         return "application/octet-stream"
        case "rpgmvp", "rpgmvo", "rpgmvm", "png_", "ogg_", "m4a_":
            return "application/octet-stream"
        default:            return "application/octet-stream"
        }
    }
}
