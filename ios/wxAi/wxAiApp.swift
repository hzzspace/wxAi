import SwiftUI

@main
struct WxAiApp: App {
    init() {
        SharedConfig.registerDefaults()
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}
