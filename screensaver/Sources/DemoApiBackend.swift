import Foundation

/// `--demo-api`: answers the `api` commands from canned data kept in memory, so the whole window can
/// be tried (and photographed) without an agent. Changes last until the app quits; nothing is written.
final class DemoApiBackend: ApiBackend, @unchecked Sendable {
    private let lock = NSLock()
    private var tasks: [JSONObject]
    private var lessons: [JSONObject]
    private var config: JSONObject
    private let fields: [JSONObject]
    private var agentRunning: Bool
    private var nextID = 107

    var summary: String { "demo backend" }

    init(agentRunning: Bool = true) {
        tasks = Self.object(DemoApiData.tasks).objects("tasks")
        lessons = Self.object(DemoApiData.lessons).objects("lessons")
        config = Self.object(DemoApiData.config)
        fields = (Self.parse(DemoApiData.fields) as? [Any] ?? []).compactMap { $0 as? JSONObject }
        self.agentRunning = agentRunning
    }

    func run(arguments: [String], stdin: Data?, timeout: TimeInterval) -> ApiRawResult {
        lock.lock(); defer { lock.unlock() }
        Thread.sleep(forTimeInterval: 0.05)
        let input = stdin.flatMap(JSONValue.object(from:)) ?? [:]
        var result = ApiRawResult()
        do {
            let answer = try answer(command: arguments.first ?? "", arguments: Array(arguments.dropFirst()), input: input)
            result.stdout = JSONValue.data(answer) ?? Data()
        } catch let rejection as Rejection {
            var body: JSONObject = ["error": rejection.message]
            if let field = rejection.field { body["field"] = field }
            result.stdout = JSONValue.data(body) ?? Data()
            result.exitCode = 1
        } catch {
            result.exitCode = 1
        }
        return result
    }

    private struct Rejection: Error {
        var message: String
        var field: String?
    }

    private func answer(command: String, arguments: [String], input: JSONObject) throws -> JSONObject {
        switch command {
        case "status":
            var answer = Self.object(DemoApiData.status)
            answer["agent_running"] = agentRunning
            if !agentRunning {
                answer["agent_pid"] = NSNull()
                answer["status"] = NSNull()
            }
            return answer
        case "tasks":
            let finished: Set<String> = ["Done", "Failed", "Cancelled"]
            return ["tasks": arguments.contains("--all") ? tasks : tasks.filter { !finished.contains($0.string("state")) || $0.string("id") > "t-099" }]
        case "task":
            let task = try find(arguments.first, in: tasks, what: "task")
            let hasFile = !task.string("result").isEmpty
            return ["task": task, "result_text": hasFile ? DemoApiData.resultText as Any : NSNull(),
                    "log_tail": task.string("state") == "Queued" ? [] : Self.parse(DemoApiData.logTail) ?? []]
        case "add":
            guard !input.string("title").trimmingCharacters(in: .whitespaces).isEmpty else { throw Rejection(message: "'title' is required", field: "title") }
            try checkCanStart(input)
            let id = "t-\(nextID)"
            nextID += 1
            let now = ISODate.write(Date())
            tasks.insert(["id": id, "title": input.string("title"), "type": input.string("type"), "state": "Queued",
                          "priority": input["priority"] as? String ?? "normal", "instructions": input.string("instructions"),
                          "folder": input.string("folder"), "outcome": "", "result": "", "attempts": 0, "duration_min": 0,
                          "created": now, "modified": now, "proactive": false, "requested_by": "user", "notion_url": NSNull()], at: 0)
            return ["id": id]
        case "cancel":
            let task = try find(arguments.first, in: tasks, what: "task")
            guard task.string("state") == "Queued" else { throw Rejection(message: "Only a queued task can be cancelled.") }
            set(state: "Cancelled", ofTask: task.string("id"))
            return ["ok": true]
        case "review":
            let task = try find(arguments.first, in: tasks, what: "task")
            guard task.string("state") == "Needs review" else { throw Rejection(message: "This task is not waiting for a review.") }
            let accepted = input.string("verdict") == "accept"
            set(state: accepted ? "Done" : "Queued", ofTask: task.string("id"))
            return ["ok": true, "lessons_created": accepted && task.string("type") == "self_improvement" ? 2 : 0]
        case "types": return Self.object(DemoApiData.types)
        case "config": return ["config": config, "fields": fields, "path": "~/.config/mac-idle-llm-agent/config.json", "config_error": NSNull()]
        case "config-set": return try setConfig(input.object("changes"))
        case "notion-token-set":
            guard !input.string("token").isEmpty else { throw Rejection(message: "The token is empty.") }
            return ["ok": true]
        case "notion-test":
            Thread.sleep(forTimeInterval: 0.6)
            return ["ok": false, "token_present": true, "database_title": "Agent queue", "missing_columns": ["Priority", "Outcome"],
                    "message": "The database answers, but two columns the agent writes are missing."]
        case "lessons": return ["lessons": lessons]
        case "lessons-remove":
            let lesson = try find(arguments.first, in: lessons, what: "lesson")
            lessons.removeAll { $0.string("id") == lesson.string("id") }
            return ["ok": true]
        case "freeze-plan": return Self.object(DemoApiData.freezePlan)
        case "thaw": return ["ok": true, "thawed": 3, "still_stopped": 0]
        case "restart":
            if !agentRunning || input.bool("force") {
                agentRunning = true
                return ["ok": true, "message": "Agent restarted."]
            }
            return ["ok": false, "message": "The agent is working on a task (phase: working)."]
        case "journal": return Self.object(DemoApiData.journal)
        default: throw Rejection(message: "Unknown command: \(command)")
        }
    }

    /// Like the real command, a task that could not even start is refused, naming the input at fault
    /// (only what can be told without looking at the disk: the demo never reads it).
    private func checkCanStart(_ input: JSONObject) throws {
        let types = Self.object(DemoApiData.types).objects("types").map(TaskTypeInfo.init(json:))
        guard let type = types.first(where: { $0.name == input.string("type") }) else {
            throw Rejection(message: "unknown task type '\(input.string("type"))'", field: "type")
        }
        if type.folder == .required, input.string("folder").trimmingCharacters(in: .whitespaces).isEmpty {
            throw Rejection(message: "This task could not start: the folder does not exist: (empty).", field: "folder")
        }
        if NewTaskValidation.words(input.string("instructions")) < type.instructionsMinWords {
            throw Rejection(message: "This task could not start: the instructions do not say what to do.", field: "instructions")
        }
    }

    /// Like the real command: unknown keys and a few impossible values are refused, null removes a key.
    private func setConfig(_ changes: JSONObject) throws -> JSONObject {
        var restart = false
        var updated = config
        for (key, value) in changes {
            guard let field = fields.first(where: { $0.string("key") == key }) else {
                throw Rejection(message: "Unknown key: \(key)", field: key)
            }
            if field.string("type") == "int", !(value is NSNull) {
                guard let number = JSONValue.int(value) else { throw Rejection(message: "\(field.string("label")) must be a whole number.", field: key) }
                // the app checks min and max itself; the agent has rules of its own on top
                if key == "model.context_window", number % 256 != 0 {
                    throw Rejection(message: "The context window must be a multiple of 256 tokens.", field: key)
                }
                if number < 0 { throw Rejection(message: "\(field.string("label")) cannot be negative.", field: key) }
            }
            restart = restart || field.bool("restart_needed")
            let parts = key.split(separator: ".").map(String.init)
            if parts.count == 2 {
                var inner = updated.object(parts[0])
                inner[parts[1]] = value is NSNull ? nil : value
                updated[parts[0]] = inner
            } else {
                updated[key] = value is NSNull ? nil : value
            }
        }
        config = updated
        return ["ok": true, "config": config, "restart_needed": restart, "changed": changes.keys.sorted()]
    }

    private func find(_ id: String?, in list: [JSONObject], what: String) throws -> JSONObject {
        guard let found = list.first(where: { $0.string("id") == id }) else { throw Rejection(message: "No \(what) with id \(id ?? "?").") }
        return found
    }

    private func set(state: String, ofTask id: String) {
        guard let index = tasks.firstIndex(where: { $0.string("id") == id }) else { return }
        tasks[index]["state"] = state
        tasks[index]["modified"] = ISODate.write(Date())
    }

    private static func parse(_ text: String) -> Any? {
        let now = Date()
        let filled = text.replacingOccurrences(of: "__NOW__", with: ISODate.write(now))
            .replacingOccurrences(of: "__TASK_START__", with: ISODate.write(now.addingTimeInterval(-23 * 60)))
        return try? JSONSerialization.jsonObject(with: Data(filled.utf8))
    }

    private static func object(_ text: String) -> JSONObject { parse(text) as? JSONObject ?? [:] }
}
