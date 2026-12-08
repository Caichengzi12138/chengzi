import Foundation
import Compression

/// 最小可用的 ZIP 读取器。
///
/// 只做一件事：把 `www.zip` 解到目标目录。自己写而不引第三方包，是因为这台机器
/// 上没有 SPM 源，而 ZIP 的 STORED / Deflate 两种方式用系统 Compression 框架就能
/// 覆盖——`COMPRESSION_ZLIB` 对应 ZIP method 8 的裸 Deflate 流。
///
/// 两个必须自己处理的坑：
///
/// 1. **ZIP64**。游戏有 6.9 万个文件，超过经典 EOCD 的 16 位条目上限（65535）。
///    打包端会补一条 ZIP64 EOCD 记录，真正的条目数、目录大小、目录偏移都在那里。
///    只读经典 EOCD 会静默少解 4000 多个文件。
///
/// 2. **不能用 `Data(contentsOf:)` 整个映射**。包体 1.5GB，iOS 上会被整体载入内存，
///    直接被 jetsam 杀掉（历史记录里 1.16GB 的包启动 38 秒就闪退）。所以全程用
///    FileHandle 按需 seek + 读：中央目录 7MB 常驻，单个条目最大 21MB，峰值约 30MB。
enum ZipExtractor {

    struct ZipProgress {
        let done: Int
        let total: Int
        let current: String
    }

    enum Failure: LocalizedError {
        case notAZip
        case truncated(String)
        case unsupported(String)
        case inflateFailed(String, Int)

        var errorDescription: String? {
            switch self {
            case .notAZip:
                return "这不是一个有效的 zip 文件（找不到中央目录）"
            case .truncated(let detail):
                return "文件不完整：\(detail)"
            case .unsupported(let detail):
                return "不支持的压缩方式：\(detail)"
            case .inflateFailed(let detail, let code):
                return "解压失败：\(detail)（返回 \(code)）"
            }
        }
    }

    private static let eocdSig: UInt32 = 0x0605_4b50
    private static let cenSig: UInt32 = 0x0201_4b50
    private static let locSig: UInt32 = 0x0403_4b50
    private static let zip64EocdSig: UInt32 = 0x0606_4b50
    private static let zip64LocatorSig: UInt32 = 0x0706_4b50

    /// 中央目录尾部搜索范围：EOCD 22 字节 + 注释 65535 + ZIP64 记录 56 + 定位器 20。
    private static let tailWindow = 22 + 65_535 + 56 + 20

    static func extract(_ zipURL: URL,
                        to destination: URL,
                        progress: @escaping (ZipProgress) -> Void) throws {
        let fm = FileManager.default
        guard let handle = try? FileHandle(forReadingFrom: zipURL) else {
            throw Failure.notAZip
        }
        defer { try? handle.close() }

        let fileSize = Int(try handle.seekToEnd())
        guard fileSize > 22 else { throw Failure.notAZip }

        // ── 1. 尾部窗口里找 EOCD ────────────────────────────────────────────
        let tailStart = max(0, fileSize - tailWindow)
        try handle.seek(toOffset: UInt64(tailStart))
        guard let tail = try handle.read(upToCount: fileSize - tailStart) else {
            throw Failure.notAZip
        }

        var eocd = -1
        var i = tail.count - 22
        while i >= 0 {
            if tail.u32(at: i) == eocdSig { eocd = i; break }
            i -= 1
        }
        guard eocd >= 0 else { throw Failure.notAZip }

        var entryCount = Int(tail.u16(at: eocd + 10))
        var cenSize = Int(tail.u32(at: eocd + 12))
        var cenOffset = Int(tail.u32(at: eocd + 16))

        // ── 2. ZIP64：条目数溢出时以扩展记录为准 ────────────────────────────
        if eocd >= 20, tail.u32(at: eocd - 20) == zip64LocatorSig {
            let zip64Eocd = Int(tail.u64(at: eocd - 20 + 8))
            if zip64Eocd > 0, zip64Eocd + 56 <= fileSize {
                try handle.seek(toOffset: UInt64(zip64Eocd))
                if let rec = try handle.read(upToCount: 56), rec.count >= 56,
                   rec.u32(at: 0) == zip64EocdSig {
                    entryCount = Int(rec.u64(at: 32))
                    cenSize = Int(rec.u64(at: 40))
                    cenOffset = Int(rec.u64(at: 48))
                }
            }
        }

        guard entryCount > 0 else { throw Failure.notAZip }
        guard cenOffset > 0, cenOffset + cenSize <= fileSize else {
            throw Failure.truncated("中央目录越界")
        }

        // ── 3. 中央目录一次性读入（约 7MB）─────────────────────────────────
        try handle.seek(toOffset: UInt64(cenOffset))
        guard let cen = try handle.read(upToCount: cenSize), cen.count == cenSize else {
            throw Failure.truncated("读不到中央目录")
        }

        try? fm.createDirectory(at: destination, withIntermediateDirectories: true)

        var cursor = 0
        for index in 0..<entryCount {
            guard cursor + 46 <= cen.count, cen.u32(at: cursor) == cenSig else {
                throw Failure.truncated("第 \(index) 条中央目录头无效")
            }
            let method = cen.u16(at: cursor + 10)
            var compSize = Int(cen.u32(at: cursor + 20))
            var uncompSize = Int(cen.u32(at: cursor + 24))
            let nameLen = Int(cen.u16(at: cursor + 28))
            let extraLen = Int(cen.u16(at: cursor + 30))
            let commentLen = Int(cen.u16(at: cursor + 32))
            var localOffset = Int(cen.u32(at: cursor + 42))

            guard cursor + 46 + nameLen <= cen.count else {
                throw Failure.truncated("第 \(index) 条名字越界")
            }
            let name = String(decoding: cen.subdata(in: (cursor + 46)..<(cursor + 46 + nameLen)),
                              as: UTF8.self)

            // 单条超 4GB 时字段是 0xFFFFFFFF，真值在 ZIP64 扩展字段里。
            if compSize == 0xFFFF_FFFF || uncompSize == 0xFFFF_FFFF || localOffset == 0xFFFF_FFFF {
                let extraStart = cursor + 46 + nameLen
                applyZip64Sizes(&compSize, &uncompSize, &localOffset,
                        extra: cen.subdata(in: extraStart..<min(extraStart + extraLen, cen.count)))
            }

            cursor += 46 + nameLen + extraLen + commentLen

            if name.hasSuffix("/") {
                try? fm.createDirectory(at: destination.appendingPathComponent(name, isDirectory: true),
                                        withIntermediateDirectories: true)
                progress(ZipProgress(done: index + 1, total: entryCount, current: name))
                continue
            }

            // ── 4. 本地头：数据起点要按本地头自己的 name/extra 长度算 ──────
            guard localOffset >= 0, localOffset + 30 <= fileSize else {
                throw Failure.truncated(name)
            }
            try handle.seek(toOffset: UInt64(localOffset))
            guard let loc = try handle.read(upToCount: 30), loc.count == 30,
                  loc.u32(at: 0) == locSig else {
                throw Failure.truncated("\(name) 的本地头无效")
            }
            let dataStart = localOffset + 30 + Int(loc.u16(at: 26)) + Int(loc.u16(at: 28))
            guard dataStart + compSize <= fileSize else {
                throw Failure.truncated(name)
            }

            try handle.seek(toOffset: UInt64(dataStart))
            guard let raw = try handle.read(upToCount: compSize), raw.count == compSize else {
                throw Failure.truncated("\(name) 数据读取不完整")
            }

            let payload: Data
            switch method {
            case 0:
                payload = raw
            case 8:
                payload = try inflate(raw, expected: uncompSize, name: name)
            default:
                throw Failure.unsupported("\(name) method=\(method)")
            }

            let outURL = destination.appendingPathComponent(name)
            try? fm.createDirectory(at: outURL.deletingLastPathComponent(),
                                    withIntermediateDirectories: true)
            try payload.write(to: outURL, options: .atomic)
            progress(ZipProgress(done: index + 1, total: entryCount, current: name))
        }
    }

    /// 从 ZIP64 扩展字段补出 32 位放不下的三个值。
    /// 字段顺序固定：未压缩大小、压缩大小、本地头偏移，只补那些被置成 0xFFFFFFFF 的。
    private static func applyZip64Sizes(_ compSize: inout Int,
                                _ uncompSize: inout Int,
                                _ localOffset: inout Int,
                                extra: Data) {
        var p = 0
        while p + 4 <= extra.count {
            let tag = extra.u16(at: p)
            let size = Int(extra.u16(at: p + 2))
            let body = p + 4
            guard body + size <= extra.count else { return }
            if tag == 0x0001 {
                var q = body
                if uncompSize == 0xFFFF_FFFF, q + 8 <= body + size {
                    uncompSize = Int(extra.u64(at: q)); q += 8
                }
                if compSize == 0xFFFF_FFFF, q + 8 <= body + size {
                    compSize = Int(extra.u64(at: q)); q += 8
                }
                if localOffset == 0xFFFF_FFFF, q + 8 <= body + size {
                    localOffset = Int(extra.u64(at: q)); q += 8
                }
                return
            }
            p = body + size
        }
    }

    private static func inflate(_ raw: Data, expected: Int, name: String) throws -> Data {
        guard expected > 0 else { return Data() }
        var out = Data(count: expected)
        let decoded: Int = raw.withUnsafeBytes { src -> Int in
            guard let srcBase = src.baseAddress else { return 0 }
            return out.withUnsafeMutableBytes { dst -> Int in
                guard let dstBase = dst.baseAddress else { return 0 }
                return compression_decode_buffer(
                    dstBase.assumingMemoryBound(to: UInt8.self), expected,
                    srcBase.assumingMemoryBound(to: UInt8.self), raw.count,
                    nil, COMPRESSION_ZLIB
                )
            }
        }
        guard decoded == expected else {
            throw Failure.inflateFailed("\(name) 期望 \(expected) 实得 \(decoded)", decoded)
        }
        return out
    }
}

// MARK: - 小端读取

private extension Data {
    func u16(at index: Int) -> UInt16 {
        guard index >= 0, index + 2 <= count else { return 0 }
        return withUnsafeBytes { raw in
            let p = raw.baseAddress!.advanced(by: index).assumingMemoryBound(to: UInt8.self)
            return UInt16(p[0]) | (UInt16(p[1]) << 8)
        }
    }

    func u32(at index: Int) -> UInt32 {
        guard index >= 0, index + 4 <= count else { return 0 }
        return withUnsafeBytes { raw in
            let p = raw.baseAddress!.advanced(by: index).assumingMemoryBound(to: UInt8.self)
            return UInt32(p[0]) | (UInt32(p[1]) << 8)
                | (UInt32(p[2]) << 16) | (UInt32(p[3]) << 24)
        }
    }

    func u64(at index: Int) -> UInt64 {
        guard index >= 0, index + 8 <= count else { return 0 }
        return withUnsafeBytes { raw in
            let p = raw.baseAddress!.advanced(by: index).assumingMemoryBound(to: UInt8.self)
            var v: UInt64 = 0
            for k in 0..<8 { v |= UInt64(p[k]) << (8 * UInt64(k)) }
            return v
        }
    }
}
