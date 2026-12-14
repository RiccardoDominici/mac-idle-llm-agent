import Foundation

/// Why a call to `idle-agent api …` did not give a result.
struct ApiFailure: Error {
    enum Kind { case notInstalled, rejected, unsupported, timeout, garbled }
    var kind: Kind
    var message: String
    var field: String?      // config-set: the dotted key the message is about
}

/// What a backend hands back: plain bytes and numbers, so it can cross threads freely.
struct ApiRawResult: Sendable {
    var stdout = Data()
    var stderr = ""
    var exitCode: Int32 = 0
    var launchError: String?
    var timedOut = false
}

/// Runs one `api` command and blocks until it ends. Called off the main thread.
protocol ApiBackend: Sendable {
    var summary: String { get }
    func run(arguments: [String], stdin: Data?, timeout: TimeInterval) -> ApiRawResult
}

/// The app's only door to the agent: `idle-agent api <command>`, one JSON object in, one out
/// (contract: docs/contract.md). Calls run on a background queue; completions arrive on the main thread.
@MainActor
final class ApiClient {
    typealias Completion = @MainActor (Result<JSONObject, ApiFailure>) -> Void

    nonisolated static let defaultTimeoutS: TimeInterval = 15
    nonisolated static let networkTimeoutS: TimeInterval = 60   // notion-test talks to the network

    let backend: ApiBackend
    private let queue = DispatchQueue(label: "idle-agent.api", qos: .userInitiated, attributes: .concurrent)

    init(backend: ApiBackend) { self.backend = backend }

    func call(_ command: String, _ arguments: [String] = [], input: JSONObject? = nil,
              timeout: TimeInterval = ApiClient.defaultTimeoutS, completion: @escaping Completion) {
        let stdin = input.flatMap { JSONValue.data($0) }
        let backend = self.backend
        let all = [command] + arguments
        queue.async {
            let raw = backend.run(arguments: all, stdin: stdin, timeout: timeout)
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    let result = Self.interpret(raw, command: command, timeout: timeout)
                    if case .failure(let failure) = result { Log.write("api \(command): \(failure.message)") }
                    completion(result)
                }
            }
        }
    }

    /// Exit 0 with a JSON object is a result; everything else is a failure with a message a person can read.
    nonisolated static func interpret(_ raw: ApiRawResult, command: String, timeout: TimeInterval) -> Result<JSONObject, ApiFailure> {
        if let launchError = raw.launchError {
            return .failure(ApiFailure(kind: .notInstalled, message: launchError))
        }
        if raw.timedOut {
            return .failure(ApiFailure(kind: .timeout, message: L("No answer from the agent's command after %1$ld s (api %2$@).", Int(timeout), command)))
        }
        let object = JSONValue.object(from: raw.stdout)
        if raw.exitCode == 0, let object {
            if let error = object["error"] as? String {
                return .failure(ApiFailure(kind: .rejected, message: error, field: object["field"] as? String))
            }
            return .success(object)
        }
        if let error = object?["error"] as? String {
            return .failure(ApiFailure(kind: .rejected, message: error, field: object?["field"] as? String))
        }
        let stderr = raw.stderr.trimmingCharacters(in: .whitespacesAndNewlines)
        if raw.exitCode == 2, raw.stdout.isEmpty {
            // argparse's "invalid choice": the installed agent is older than this app
            return .failure(ApiFailure(kind: .unsupported,
                message: L("The installed agent does not know “api %1$@”. Update it (run install.sh again).", command)))
        }
        let lastLine = stderr.split(separator: "\n").last.map(String.init) ?? ""
        let detail = lastLine.isEmpty ? L("exit code %1$ld, no readable answer", Int(raw.exitCode)) : lastLine
        return .failure(ApiFailure(kind: .garbled, message: L("api %1$@ failed: %2$@", command, detail)))
    }
}

/// The real thing: runs the `idle-agent` command with `api` and the arguments.
struct ProcessApiBackend: ApiBackend {
    let executable: String

    var summary: String { executable }

    func run(arguments: [String], stdin: Data?, timeout: TimeInterval) -> ApiRawResult {
        var result = ApiRawResult()
        guard FileManager.default.isExecutableFile(atPath: executable) else {
            result.launchError = L("The agent's command was not found at %1$@. Install the agent (install.sh), or set IDLE_AGENT_CLI.", executable)
            return result
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = ["api"] + arguments
        let input = Pipe(), output = Pipe(), errors = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        let exited = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in exited.signal() }
        do {
            try process.run()
        } catch {
            result.launchError = L("Could not run %1$@: %2$@", executable, error.localizedDescription)
            return result
        }

        // Both pipes are drained while the process runs: a full pipe would block it forever.
        let collected = Collected()
        let readers = DispatchGroup()
        for (pipe, isOutput) in [(output, true), (errors, false)] {
            readers.enter()
            DispatchQueue.global(qos: .userInitiated).async {
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                collected.set(data, isOutput: isOutput)
                readers.leave()
            }
        }
        DispatchQueue.global(qos: .userInitiated).async {
            // write(2) errors (the command exited without reading) must not raise: use the throwing API
            if let stdin { try? input.fileHandleForWriting.write(contentsOf: stdin) }
            try? input.fileHandleForWriting.close()
        }

        if exited.wait(timeout: .now() + timeout) == .timedOut {
            result.timedOut = true
            process.terminate()
            if exited.wait(timeout: .now() + 2) == .timedOut {
                kill(process.processIdentifier, SIGKILL)
                _ = exited.wait(timeout: .now() + 2)
            }
            // a grandchild may still hold the pipes open: do not wait for the readers
            _ = readers.wait(timeout: .now() + 1)
        } else {
            _ = readers.wait(timeout: .now() + 5)
        }
        result.exitCode = process.isRunning ? -1 : process.terminationStatus
        (result.stdout, result.stderr) = collected.get()
        return result
    }

    /// Output gathered by the two reader threads.
    private final class Collected: @unchecked Sendable {
        private let lock = NSLock()
        private var output = Data()
        private var errors = Data()

        func set(_ data: Data, isOutput: Bool) {
            lock.lock(); defer { lock.unlock() }
            if isOutput { output = data } else { errors = data }
        }

        func get() -> (Data, String) {
            lock.lock(); defer { lock.unlock() }
            return (output, String(decoding: errors.suffix(4000), as: UTF8.self))
        }
    }
}
