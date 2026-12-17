// Local macOS launcher for yoslo59/TRELLIS-Studio, based on the desktop start/stop workflow.
import AppKit

@main
@MainActor
final class Workshop: NSObject, NSApplicationDelegate {
    // The local build records its checkout in the app, never in the repository.
    private let studio = URL(fileURLWithPath:
        Bundle.main.object(forInfoDictionaryKey: "WorkshopCheckout") as? String ?? "/")
    private var logURL: URL { studio.appendingPathComponent("logs/workshop-macos.log") }
    private let endpoint = URL(string: "http://127.0.0.1:17865/")!
    private let session = URLSession(configuration: .ephemeral)
    private var child: Process?
    private var connecting = false
    private var quitting = false
    private var status = "Starting Workshop…" {
        didSet { NSApp.mainMenu?.items.first?.submenu?.items.first?.title = status }
    }

    private func menu(dock: Bool) -> NSMenu {
        let options = NSMenu(title: "TRELLIS Workshop")
        options.addItem(withTitle: status, action: nil, keyEquivalent: "")
        options.addItem(.separator())
        options.addItem(withTitle: "Open Workshop", action: #selector(openWorkshop), keyEquivalent: dock ? "" : "o").target = self
        options.addItem(withTitle: "Show Log in Finder", action: #selector(showLog), keyEquivalent: "").target = self
        if !dock {
            options.addItem(.separator())
            options.addItem(withTitle: "Hide TRELLIS Workshop", action: #selector(NSApp.hide(_:)), keyEquivalent: "h")
            options.addItem(withTitle: "Quit TRELLIS Workshop", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        }
        return options
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? { menu(dock: true) }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menuBar = NSMenu()
        let root = NSMenuItem()
        menuBar.addItem(root)
        root.submenu = menu(dock: false)
        NSApp.mainMenu = menuBar
        openWorkshop()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        openWorkshop()
        return false
    }

    @objc private func showLog() {
        NSWorkspace.shared.activateFileViewerSelecting([logURL])
    }

    private func alert(_ title: String, _ details: String) {
        let dialog = NSAlert()
        dialog.messageText = title
        dialog.informativeText = details
        dialog.addButton(withTitle: "OK")
        if FileManager.default.fileExists(atPath: logURL.path) { dialog.addButton(withTitle: "Show Log") }
        NSApp.activate(ignoringOtherApps: true)
        if dialog.runModal() == .alertSecondButtonReturn { showLog() }
    }

    // Validate the actual listener. Never send a shutdown request to an inherited or unrelated process.
    private func lsof(_ arguments: [String]) throws -> [String] {
        let command = Process(), pipe = Pipe()
        command.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        command.arguments = ["-nP", "-a"] + arguments
        command.standardOutput = pipe
        command.standardError = FileHandle.nullDevice
        try command.run()
        let bytes = pipe.fileHandleForReading.readDataToEndOfFile()
        command.waitUntilExit()
        return String(decoding: bytes, as: UTF8.self).split(separator: "\n").map(String.init)
    }

    private func listener() throws -> Int32? {
        try lsof(["-iTCP@127.0.0.1:17865", "-sTCP:LISTEN", "-t"]).compactMap(Int32.init).first
    }

    private func spawn() throws {
        let files = FileManager.default
        let python = studio.appendingPathComponent(".venv/bin/python")
        guard files.isExecutableFile(atPath: python.path),
              files.fileExists(atPath: studio.appendingPathComponent("app.py").path) else {
            throw CocoaError(.fileNoSuchFile)
        }
        let process = Process()
        process.executableURL = python
        process.currentDirectoryURL = studio
        process.arguments = ["-u", "app.py"]
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin") + ":/opt/homebrew/bin:/usr/local/bin"
        env["TRELLIS_PORT"] = "17865"
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        try files.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        if !files.fileExists(atPath: logURL.path) { files.createFile(atPath: logURL.path, contents: nil) }
        let log = try FileHandle(forWritingTo: logURL)
        defer { try? log.close() }
        if try log.seekToEnd() > 5_000_000 { try log.truncate(atOffset: 0) }
        try log.write(contentsOf: Data("\n--- Workshop launch \(Date()) ---\n".utf8))
        process.standardOutput = log
        process.standardError = log
        process.terminationHandler = { [weak self] finished in
            Task { @MainActor in
                guard let self, self.child === finished else { return }
                self.child = nil
                self.status = "Workshop stopped"
                if !self.quitting && !self.connecting && finished.terminationStatus != 0 {
                    self.alert("Workshop stopped unexpectedly", "Check the log, then click the Dock icon to restart Workshop.")
                }
            }
        }
        try process.run()
        child = process
    }

    private func api(_ path: String, post: Bool = false) async throws -> (Int, [String: Any]) {
        var request = URLRequest(url: URL(string: path, relativeTo: endpoint)!)
        request.httpMethod = post ? "POST" : "GET"
        request.timeoutInterval = post ? 10 : 4
        request.cachePolicy = .reloadIgnoringLocalCacheData
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse,
              let object = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw URLError(.badServerResponse)
        }
        return (http.statusCode, object)
    }

    @objc private func openWorkshop() {
        guard !connecting, !quitting else { return }
        connecting = true
        status = "Connecting to Workshop…"
        Task {
            defer { connecting = false }
            do {
                let existing = try listener()
                if child?.isRunning != true {
                    if let id = existing {
                        let cwd = try lsof(["-p", String(id), "-d", "cwd", "-Fn"])
                        guard cwd.contains("n" + studio.resolvingSymlinksInPath().path) else {
                            status = "Port 17865 is in use"
                            alert(status, "Another application is using the local port. Close it and click the Workshop Dock icon to retry.")
                            return
                        }
                    } else { try spawn() }
                }
                let owned = child
                let expectedPID = owned?.processIdentifier ?? existing
                let deadline = Date().addingTimeInterval(90)
                while Date() < deadline {
                    if quitting { return }
                    if owned?.isRunning == false { break }
                    // 'ready' describes the separate generation engine. A Workshop-only install reports false.
                    if let (code, info) = try? await api("api/status"), code == 200,
                       info["local"] as? Bool == true, info["edition"] as? String == "desktop",
                       info["studio_version"] is String, let expectedPID, try listener() == expectedPID {
                        guard !quitting else { return }
                        status = owned != nil ? "Running locally on port 17865" : "Connected to an existing Workshop"
                        if !NSWorkspace.shared.open(endpoint) { alert("Open Workshop in your browser", endpoint.absoluteString) }
                        return
                    }
                    try await Task.sleep(nanoseconds: 550_000_000)
                }
                guard !quitting else { return }
                status = "Workshop is unavailable"
                alert(status, "Check the log, then click the Dock icon to retry. No processes were force-quit.")
            } catch {
                status = "Workshop could not start"
                alert(status, error.localizedDescription + "\nCheck the installation at " + studio.path)
            }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let process = child, process.isRunning else { return .terminateNow }
        if quitting { return .terminateLater }
        quitting = true
        status = "Checking active jobs…"
        Task {
            let busy = "Let the current job or export finish, then quit Workshop again."
            var reason = "Workshop did not confirm an idle shutdown. Wait a moment and try again. No processes were force-quit."
            do {
                guard try listener() == process.processIdentifier else { throw URLError(.cannotConnectToHost) }
                let (code, queue) = try await api("api/queue")
                guard code == 200, let items = queue["items"] as? [[String: Any]] else { throw URLError(.badServerResponse) }
                let working = items.contains { item in
                    let state = item["state"] as? String
                    return state == "running" || (state == "queued" && queue["paused"] as? Bool != true && item["cancelled"] as? Bool != true)
                }
                if working {
                    reason = busy
                } else if process.isRunning, try listener() == process.processIdentifier {
                    // The upstream handler checks active generation and exports atomically under its own lock.
                    let (result, body) = try await api("api/shutdown?idle_only=true", post: true)
                    if result == 409 { reason = busy }
                    if result == 200 && body["ok"] as? Bool == true {
                        status = "Stopping Workshop…"
                        for _ in 0..<120 where process.isRunning { try await Task.sleep(nanoseconds: 100_000_000) }
                    }
                }
            } catch { /* Leave a busy or unverified server alone. */ }
            let stopped = !process.isRunning
            sender.reply(toApplicationShouldTerminate: stopped)
            if !stopped {
                quitting = false
                status = "Workshop is still running"
                alert(status, reason)
            }
        }
        return .terminateLater
    }

    static func main() {
        let app = NSApplication.shared
        let delegate = Workshop()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }
}
