import SwiftUI
import WebKit

/// Auto Rotation Global - iOS companion app.
/// It is a lightweight WebView client for the Auto Rotation dashboard running on a PC
/// (start it with:  AutoRotationGlobal.exe --host 0.0.0.0 --port 8765).
@main
struct AutoRotationApp: App {
    var body: some Scene {
        WindowGroup { ContentView() }
    }
}

struct ContentView: View {
    @State private var urlText: String = UserDefaults.standard.string(forKey: "serverURL") ?? "http://192.168.1.10:8765/"
    @State private var target: URL? = nil
    @State private var loaded: String = ""

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                TextField("http://<PC-IP>:8765/", text: $urlText)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled(true)
                    .keyboardType(.URL)
                    .font(.system(size: 15))
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { connect() }
                Button("Connect") { connect() }
                    .font(.system(size: 15, weight: .semibold))
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(Color(.systemBackground))
            WebView(url: target)
        }
        .onAppear { if target == nil { connect() } }
    }

    private func connect() {
        var s = urlText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !s.hasPrefix("http://") && !s.hasPrefix("https://") { s = "http://" + s }
        if !s.hasSuffix("/") { s += "/" }
        guard let u = URL(string: s) else { return }
        urlText = s
        UserDefaults.standard.set(s, forKey: "serverURL")
        target = u
    }
}

struct WebView: UIViewRepresentable {
    let url: URL?
    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.defaultWebpagePreferences.allowsContentJavaScript = true
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.navigationDelegate = context.coordinator
        wv.allowsBackForwardNavigationGestures = true
        return wv
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        guard let u = url else { return }
        if context.coordinator.last != u.absoluteString {
            context.coordinator.last = u.absoluteString
            webView.load(URLRequest(url: u))
        }
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        var last: String = ""
    }
}