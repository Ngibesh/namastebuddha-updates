import SwiftUI
import UIKit

final class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        BackgroundReplayRegistrar.register()
        return true
    }
}

@main
struct NamasteBuddhaApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var model = AppModel()
    @StateObject private var preferences = Preferences()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .environmentObject(preferences)
                .environment(\.locale, Locale(identifier: preferences.language.code))
                .preferredColorScheme(preferences.colorScheme)
                .tint(NativeTheme.accent)
                .task { await model.start() }
                .onReceive(NotificationCenter.default.publisher(for: .erpDataChanged)) { _ in
                    Task { await model.dataChanged() }
                }
                .onChange(of: scenePhase) { phase in
                    if phase == .background {
                        BackgroundReplayRegistrar.schedule()
                        Task { await model.replay?.replayForeground(maxCount: 5) }
                    } else if phase == .active {
                        Task {
                            await model.sessions?.validate()
                            await model.dataChanged()
                            await model.replay?.replayForeground()
                        }
                    }
                }
        }
    }
}
