import UIKit
import AVFoundation

extension Notification.Name {
    /// App 回到前台；WebView 侧挂载 `wm-resume` 事件来恢复音频
    static let wmAppBecameActive = Notification.Name("wm.app.becameActive")
}

/// AVAudioSession 管理。
///
/// HANDOFF 里"切后台回来没声音"只靠 JS 侧 resume() 修不好，因为
/// 系统在 App 进入后台时会 deactivate 会话，而 `visibilitychange`
/// 不构成 iOS 要求的用户手势。原生侧在回到前台时重新 setActive 才是正解。
final class AudioSession {

    static let shared = AudioSession()
    private var observing = false

    private init() {}

    func configure() {
        let session = AVAudioSession.sharedInstance()
        do {
            // .playback：静音键拨到静音也要能出声（游戏必需）
            try session.setCategory(.playback, mode: .default, options: [])
            try session.setActive(true)
        } catch {
            NSLog("[WM] audio session configure failed: \(error)")
        }
        observeInterruption()
    }

    /// 回到前台后重新激活。稍微延迟，等系统把后台的清理做完。
    func reactivate() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) {
            do {
                try AVAudioSession.sharedInstance().setActive(true)
                NSLog("[WM] audio session reactivated")
            } catch {
                NSLog("[WM] audio session reactivate failed: \(error)")
            }
        }
    }

    private func observeInterruption() {
        guard !observing else { return }
        observing = true
        NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: nil,
            queue: .main
        ) { note in
            guard let info = note.userInfo,
                  let raw = info[AVAudioSessionInterruptionTypeKey] as? UInt,
                  let type = AVAudioSession.InterruptionType(rawValue: raw) else { return }
            if type == .ended {
                AudioSession.shared.reactivate()
                NotificationCenter.default.post(name: .wmAppBecameActive, object: nil)
            }
        }
    }
}

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {

    var window: UIWindow?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        AudioSession.shared.configure()

        let window = UIWindow(frame: UIScreen.main.bounds)
        window.backgroundColor = .black
        window.rootViewController = GameViewController()
        self.window = window
        window.makeKeyAndVisible()
        return true
    }

    func applicationDidBecomeActive(_ application: UIApplication) {
        AudioSession.shared.reactivate()
        NotificationCenter.default.post(name: .wmAppBecameActive, object: nil)
    }

    func applicationWillEnterForeground(_ application: UIApplication) {
        NotificationCenter.default.post(name: .wmAppBecameActive, object: nil)
    }
}
