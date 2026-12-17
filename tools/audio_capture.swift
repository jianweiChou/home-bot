import AppKit
import AVFoundation
import CoreMedia
import Darwin
import Foundation

final class AudioCaptureDelegate: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    private let fd: Int32
    private let onError: () -> Void
    private var failed = false

    init(fd: Int32, onError: @escaping () -> Void) {
        self.fd = fd
        self.onError = onError
        super.init()
    }

    func captureOutput(
        _ output: AVCaptureOutput,
        didOutput sampleBuffer: CMSampleBuffer,
        from connection: AVCaptureConnection
    ) {
        if failed { return }

        var bufferListSize = 0
        let statusSize = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: &bufferListSize,
            bufferListOut: nil,
            bufferListSize: 0,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: 0,
            blockBufferOut: nil
        )
        guard statusSize == noErr, bufferListSize > 0 else { return }

        let rawMem = UnsafeMutableRawPointer.allocate(
            byteCount: bufferListSize,
            alignment: MemoryLayout<AudioBufferList>.alignment
        )
        defer { rawMem.deallocate() }

        let ablPtr = rawMem.assumingMemoryBound(to: AudioBufferList.self)
        var blockBuffer: CMBlockBuffer?
        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: ablPtr,
            bufferListSize: bufferListSize,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment,
            blockBufferOut: &blockBuffer
        )
        guard status == noErr else { return }

        let buffers = UnsafeMutableAudioBufferListPointer(ablPtr)
        for buf in buffers {
            guard let data = buf.mData, buf.mDataByteSize > 0 else { continue }
            var sent = 0
            let total = Int(buf.mDataByteSize)
            while sent < total {
                let n = Darwin.write(fd, data.advanced(by: sent), total - sent)
                if n > 0 {
                    sent += n
                } else if n < 0 && errno == EINTR {
                    continue
                } else {
                    failed = true
                    onError()
                    return
                }
            }
        }
    }
}

private func writeErrorFile(_ path: String, _ message: String) {
    try? message.write(toFile: path, atomically: true, encoding: .utf8)
}

private func connectUnixSocket(_ path: String) -> Int32? {
    let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
    guard fd >= 0 else { return nil }

    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    let pathBytes = Array(path.utf8CString)
    guard pathBytes.count <= MemoryLayout.size(ofValue: addr.sun_path) else {
        Darwin.close(fd)
        return nil
    }
    withUnsafeMutablePointer(to: &addr.sun_path) { ptr in
        ptr.withMemoryRebound(to: CChar.self, capacity: pathBytes.count) { dst in
            for (i, ch) in pathBytes.enumerated() {
                dst[i] = ch
            }
        }
    }

    let addrLen = socklen_t(MemoryLayout<sa_family_t>.size + pathBytes.count)
    let res = withUnsafePointer(to: &addr) { ptr in
        ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
            Darwin.connect(fd, sa, addrLen)
        }
    }
    guard res == 0 else {
        Darwin.close(fd)
        return nil
    }
    var noSigPipe: Int32 = 1
    Darwin.setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
    return fd
}

private func findDevice(_ query: String) -> AVCaptureDevice? {
    let discovery = AVCaptureDevice.DiscoverySession(
        deviceTypes: [.microphone, .external],
        mediaType: .audio,
        position: .unspecified
    )
    let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
    if q.isEmpty {
        return discovery.devices.first { $0.localizedName.lowercased().contains("blackhole") }
            ?? discovery.devices.first
    }
    return discovery.devices.first { $0.uniqueID == q || $0.localizedName == q }
        ?? discovery.devices.first { $0.localizedName.lowercased().contains(q.lowercased()) }
}

final class AppRunner {
    private let sockPath: String
    private let query: String
    private var session: AVCaptureSession?
    private var delegate: AudioCaptureDelegate?
    private var sockFd: Int32 = -1
    private var stopped = false
    private let queue = DispatchQueue(label: "com.homebot.audio.capture")

    init(sockPath: String, query: String) {
        self.sockPath = sockPath
        self.query = query
    }

    func start() {
        signal(SIGPIPE, SIG_IGN)
        let errPath = sockPath + ".err"

        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        switch status {
        case .authorized:
            beginCapture(errPath: errPath)
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .audio) { [weak self] granted in
                DispatchQueue.main.async {
                    guard let self else { return }
                    if granted {
                        self.beginCapture(errPath: errPath)
                    } else {
                        writeErrorFile(
                            errPath,
                            "请在「系统设置 → 隐私与安全性 → 麦克风」允许「HomeBot 音频采集」"
                        )
                        self.shutdown(code: 2)
                    }
                }
            }
        default:
            writeErrorFile(
                errPath,
                "麦克风权限未开启：请在「系统设置 → 隐私与安全性 → 麦克风」允许「HomeBot 音频采集」"
            )
            shutdown(code: 2)
        }
    }

    private func beginCapture(errPath: String) {
        guard let device = findDevice(query) else {
            writeErrorFile(errPath, "未找到音频输入设备：\(query)")
            shutdown(code: 3)
            return
        }
        guard let fd = connectUnixSocket(sockPath) else {
            writeErrorFile(errPath, "无法连接后端音频通道：\(sockPath)")
            shutdown(code: 4)
            return
        }
        sockFd = fd

        do {
            let input = try AVCaptureDeviceInput(device: device)
            let session = AVCaptureSession()
            guard session.canAddInput(input) else {
                writeErrorFile(errPath, "无法打开音频输入设备：\(device.localizedName)")
                shutdown(code: 5)
                return
            }
            session.addInput(input)

            let output = AVCaptureAudioDataOutput()
            output.audioSettings = [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVSampleRateKey: 48000,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsNonInterleaved: false,
            ]

            let del = AudioCaptureDelegate(fd: fd) { [weak self] in
                DispatchQueue.main.async { self?.shutdown(code: 0) }
            }
            output.setSampleBufferDelegate(del, queue: queue)
            guard session.canAddOutput(output) else {
                writeErrorFile(errPath, "无法配置 48kHz PCM 输出")
                shutdown(code: 6)
                return
            }
            session.addOutput(output)

            self.delegate = del
            self.session = session
            session.startRunning()

            // Exit promptly when Python closes the Unix socket on stop().
            DispatchQueue.global(qos: .utility).async { [weak self] in
                var byte: UInt8 = 0
                while Darwin.recv(fd, &byte, 1, 0) > 0 {}
                DispatchQueue.main.async { self?.shutdown(code: 0) }
            }
        } catch {
            writeErrorFile(errPath, "采集启动失败：\(error.localizedDescription)")
            shutdown(code: 7)
        }
    }

    func shutdown(code: Int32) {
        if stopped { return }
        stopped = true
        session?.stopRunning()
        session = nil
        if sockFd >= 0 {
            Darwin.close(sockFd)
            sockFd = -1
        }
        exit(code)
    }
}

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("usage: homebot-audio <unix_socket_path> [device_name_or_uid]\n", stderr)
    exit(1)
}
let sockPath = args[1]
let query = args.count >= 3 ? args[2] : "BlackHole 2ch"

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let runner = AppRunner(sockPath: sockPath, query: query)
DispatchQueue.main.async {
    runner.start()
}
app.run()
