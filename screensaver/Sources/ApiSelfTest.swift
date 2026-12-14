import Foundation

/// `--selftest-api SCRIPT`: exercises the plumbing of ProcessApiBackend against a stand-in command
/// (stdin reaches it, every way of failing is told apart, a hung command is killed at the timeout).
/// The stand-in must answer: `api echo` → its stdin; `api refuse` → exit 1 with error and field;
/// `api old` → exit 2, usage on stderr; `api garbage` → text that is not JSON; `api hang` → never ends;
/// `api flood` → a large object. Prints one line per check; exits 0 if all pass.
enum ApiSelfTest {
    static func run(script: String) -> Bool {
        var failures = 0
        func check(_ name: String, _ ok: Bool) {
            print((ok ? "ok    " : "FAIL  ") + name)
            if !ok { failures += 1 }
        }
        func call(_ command: String, input: JSONObject? = nil, timeout: TimeInterval = 10, backend: ApiBackend) -> Result<JSONObject, ApiFailure> {
            let stdin = input.flatMap { JSONValue.data($0) }
            return ApiClient.interpret(backend.run(arguments: [command], stdin: stdin, timeout: timeout), command: command, timeout: timeout)
        }
        func failure(_ result: Result<JSONObject, ApiFailure>) -> ApiFailure? {
            if case .failure(let failure) = result { return failure }
            return nil
        }
        let backend = ProcessApiBackend(executable: script)

        if case .success(let answer) = call("echo", input: ["changes": ["model.thinking": "low", "idle_min": 5, "on": true]], backend: backend) {
            let changes = answer.object("changes")
            check("stdin JSON reaches the command and its answer is parsed",
                  changes.string("model.thinking") == "low" && changes.int("idle_min") == 5 && JSONValue.bool(changes["on"]) == true)
        } else {
            check("stdin JSON reaches the command and its answer is parsed", false)
        }
        let refused = failure(call("refuse", backend: backend))
        check("exit 1 with error and field is a refusal naming the field",
              refused?.kind == .rejected && refused?.field == "model.context_window" && refused?.message.isEmpty == false)
        check("exit 2 with a usage on stderr means the agent is too old", failure(call("old", backend: backend))?.kind == .unsupported)
        check("output that is not JSON is reported, not parsed", failure(call("garbage", backend: backend))?.kind == .garbled)
        let started = Date()
        let hung = failure(call("hang", timeout: 2, backend: backend))
        check("a command that never ends is given up at the timeout", hung?.kind == .timeout && Date().timeIntervalSince(started) < 8)
        if case .success(let answer) = call("flood", backend: backend) {
            check("an answer larger than a pipe buffer arrives whole", answer.string("text").count == 300_000)
        } else {
            check("an answer larger than a pipe buffer arrives whole", false)
        }
        let missing = failure(call("status", backend: ProcessApiBackend(executable: "/nonexistent/idle-agent")))
        check("a missing command is reported as not installed", missing?.kind == .notInstalled)

        let demo = DemoApiBackend()
        for command in ["status", "tasks", "types", "config", "lessons", "freeze-plan", "journal"] {
            if case .success = call(command, backend: demo) { continue }
            check("demo backend answers \(command)", false)
        }
        check("demo backend answers the read-only commands", true)
        check("demo backend refuses an impossible value with its field",
              failure(call("config-set", input: ["changes": ["model.context_window": 1000]], backend: demo))?.field == "model.context_window")

        print(failures == 0 ? "api self-test: all checks passed" : "api self-test: \(failures) check(s) FAILED")
        return failures == 0
    }
}
