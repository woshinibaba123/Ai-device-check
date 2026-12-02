import AppKit
import WebKit

final class Desktop: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    let home = URL(string: "http://127.0.0.1:8765/")!
    var window: NSWindow!
    var web: WKWebView!
    var reports: [NSWindow] = []
    var service: Process?

    func applicationDidFinishLaunching(_ notification: Notification) {
        web = WKWebView()
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.title = "真机巡测"
        window.contentView = web
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        connect()
    }

    @objc func connect() {
        web.loadHTMLString("<meta charset=utf-8><p>正在连接真机巡测…</p>", baseURL: nil)
        probe { ready in
            if ready { self.web.load(URLRequest(url: self.home)); return }
            if self.service?.isRunning != true {
                do { try self.startService() }
                catch { self.show(error.localizedDescription); return }
            }
            self.waitForService(remaining: 40)
        }
    }

    func probe(_ completion: @escaping (Bool) -> Void) {
        var request = URLRequest(url: home, cachePolicy: .reloadIgnoringLocalCacheData)
        request.timeoutInterval = 2
        URLSession.shared.dataTask(with: request) { _, response, _ in
            let ready = (response as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { completion(ready) }
        }.resume()
    }

    func waitForService(remaining: Int) {
        probe { ready in
            if ready { self.web.load(URLRequest(url: self.home)); return }
            guard remaining > 0, self.service?.isRunning == true else {
                self.show("本地服务未启动。请检查项目启动脚本后重试。")
                return
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
                self.waitForService(remaining: remaining - 1)
            }
        }
    }

    func startService() throws {
        let root = Bundle.main.object(forInfoDictionaryKey: "DeviceCheckProject") as? String ?? ""
        let launcher = URL(fileURLWithPath: root).appendingPathComponent("启动工具.command")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/zsh")
        process.arguments = [launcher.path]
        process.environment = ProcessInfo.processInfo.environment.merging(["DEVICECHECK_DESKTOP": "1"]) { _, value in value }
        try process.run()
        service = process
    }

    func show(_ message: String) {
        let alert = NSAlert()
        alert.messageText = "真机巡测"
        alert.informativeText = message
        alert.addButton(withTitle: "关闭")
        alert.addButton(withTitle: "重试连接")
        alert.beginSheetModal(for: window) { response in
            if response == .alertSecondButtonReturn { self.connect() }
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = self
        view.uiDelegate = self
        let report = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1000, height: 720),
                              styleMask: [.titled, .closable, .resizable, .miniaturizable],
                              backing: .buffered, defer: false)
        report.title = "真机巡测报告"
        report.contentView = view
        report.isReleasedWhenClosed = false
        reports.removeAll { !$0.isVisible }
        reports.append(report)
        report.center()
        report.makeKeyAndOrderFront(nil)
        return view
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.shouldPerformDownload ? .download : .allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (response.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition")?.lowercased() ?? ""
        decisionHandler(disposition.hasPrefix("attachment") || !response.canShowMIMEType ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.begin { result in completionHandler(result == .OK ? panel.url : nil) }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { window.makeKeyAndOrderFront(nil) }
        return true
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "确定")
        alert.beginSheetModal(for: webView.window ?? window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: webView.window ?? window) { result in
            completionHandler(result == .alertFirstButtonReturn)
        }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = !parameters.allowsDirectories
        panel.begin { result in completionHandler(result == .OK ? panel.urls : nil) }
    }
}

let app = NSApplication.shared
let desktop = Desktop()
app.delegate = desktop
app.setActivationPolicy(.regular)
let menu = NSMenu()
let first = NSMenuItem()
menu.addItem(first)
let commands = NSMenu()
first.submenu = commands
let reload = NSMenuItem(title: "重新连接", action: #selector(Desktop.connect), keyEquivalent: "r")
reload.target = desktop
commands.addItem(reload)
commands.addItem(NSMenuItem(title: "退出真机巡测", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
app.mainMenu = menu
app.run()
