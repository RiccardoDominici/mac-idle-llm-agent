import Foundation

/// Canned answers of the demo backend, written as the JSON text the real command would print,
/// so that they go through the same parser. Generic sample data only.
enum DemoApiData {
    static let status = #"""
    {"status": {"phase": "working",
                "task": {"id": "t-104", "title": "Write tests for the queue module", "type": "tests", "started": "__TASK_START__"},
                "session": {"started": "__TASK_START__", "done": 3, "failed": 1},
                "memory": {"free_pct": 36, "swap_mb": 120}, "tokens_per_s": 17.8,
                "message": "Demo backend: no agent is really working.", "manual": false,
                "queue_url": "https://www.notion.so/example/queue", "updated": "__NOW__",
                "freeze": {"enabled": true, "builtin_never": ["Docker", "Terminal emulators and shells", "Code editors", "Password managers", "Finder", "Idle Agent"],
                           "config_never": ["Music"], "frozen": ["Safari", "Mail", "Slack"]}},
     "agent_running": true, "agent_pid": 4242, "app_version": "0.9.0", "config_error": null,
     "config_path": "~/.config/mac-idle-llm-agent/config.json", "data_dir": "~/.local/share/mac-idle-llm-agent"}
    """#

    static let tasks = #"""
    {"tasks": [
      {"id": "t-104", "title": "Write tests for the queue module", "type": "tests", "state": "Running", "priority": "high",
       "instructions": "Cover add, cancel and review in queue/local.py. Use the standard library only.", "folder": "~/code/sample-project",
       "outcome": "", "result": "", "attempts": 1, "duration_min": 23, "created": "2026-12-11T22:10:00+01:00", "modified": "__NOW__",
       "proactive": false, "requested_by": "user", "notion_url": "https://www.notion.so/example/t-104"},
      {"id": "t-103", "title": "Fact-check the notes on deployment", "type": "memory", "state": "Needs review", "priority": "normal",
       "instructions": "Check that the paths, links and commands named in the notes still exist.", "folder": "~/notes/deploy",
       "outcome": "7 claims checked: 5 still true, 2 outdated (the staging URL and the backup script path).",
       "result": "~/idle-agent-work/t-103/report.md", "attempts": 1, "duration_min": 41, "created": "2026-12-11T01:30:00+01:00",
       "modified": "2026-12-11T03:12:00+01:00", "proactive": true, "requested_by": "agent", "notion_url": null},
      {"id": "t-102", "title": "Proposals from last week's failures", "type": "self_improvement", "state": "Needs review", "priority": "low",
       "instructions": "Read the journal of the failed tasks and propose changes to the prompts.", "folder": "",
       "outcome": "2 proposals: check the test command before writing tests; stop after two identical tool errors.",
       "result": "~/idle-agent-work/t-102/proposals.md", "attempts": 1, "duration_min": 18, "created": "2026-12-10T02:00:00+01:00",
       "modified": "2026-12-10T02:20:00+01:00", "proactive": true, "requested_by": "agent", "notion_url": null},
      {"id": "t-105", "title": "Compare three static site generators", "type": "research", "state": "Queued", "priority": "normal",
       "instructions": "Build times, theming, Markdown extensions. One page, with sources.", "folder": "",
       "outcome": "", "result": "", "attempts": 0, "duration_min": 0, "created": "2026-12-12T09:05:00+01:00", "modified": "2026-12-12T09:05:00+01:00",
       "proactive": false, "requested_by": "user", "notion_url": "https://www.notion.so/example/t-105"},
      {"id": "t-106", "title": "Document the public functions of utils/", "type": "docs", "state": "Queued", "priority": "low",
       "instructions": "Docstrings only, no behaviour changes.", "folder": "~/code/sample-project",
       "outcome": "", "result": "", "attempts": 0, "duration_min": 0, "created": "2026-12-12T09:20:00+01:00", "modified": "2026-12-12T09:20:00+01:00",
       "proactive": false, "requested_by": "user", "notion_url": null},
      {"id": "t-101", "title": "Tidy the Downloads folder (report)", "type": "cleanup", "state": "Done", "priority": "normal",
       "instructions": "List what could be deleted or archived. Do not delete anything.", "folder": "~/Downloads",
       "outcome": "Report written: 3.2 GB of installers and duplicates could go.", "result": "~/idle-agent-work/t-101/report.md",
       "attempts": 1, "duration_min": 12, "created": "2026-12-09T01:10:00+01:00", "modified": "2026-12-09T01:25:00+01:00",
       "proactive": true, "requested_by": "agent", "notion_url": null},
      {"id": "t-100", "title": "Summarise the changelog of the last release", "type": "research", "state": "Failed", "priority": "normal",
       "instructions": "Three paragraphs at most.", "folder": "",
       "outcome": "Stopped as a loop: the same tool call five times.", "result": "", "attempts": 2, "duration_min": 9,
       "created": "2026-12-08T02:00:00+01:00", "modified": "2026-12-08T02:31:00+01:00", "proactive": false, "requested_by": "user", "notion_url": null},
      {"id": "t-099", "title": "Old idea, no longer needed", "type": "research", "state": "Cancelled", "priority": "low",
       "instructions": "", "folder": "", "outcome": "", "result": "", "attempts": 0, "duration_min": 0,
       "created": "2026-12-07T10:00:00+01:00", "modified": "2026-12-07T18:00:00+01:00", "proactive": false, "requested_by": "user", "notion_url": null}
    ]}
    """#

    static let resultText = """
    # Report

    ## Summary
    Seven claims were checked against the files and commands they name.

    | Claim | Still true |
    |---|---|
    | `scripts/backup.sh` exists | no — moved to `tools/backup.sh` |
    | Staging is at staging.example.org | no — the host does not resolve |
    | `make deploy` builds before uploading | yes |

    ## Proposed changes
    1. Update the path of the backup script in `deploy.md`.
    2. Replace the staging URL, or remove the paragraph.
    """

    static let logTail = #"""
    ["01:30:02 task_start attempt=1", "01:30:09 prompt 2 310 tokens", "01:41:55 tool read_file deploy.md",
     "02:58:40 check passed: report has a summary and a table", "03:12:00 task_end state=Needs review"]
    """#

    /// The answer of the real `api types`, copied as it is: the wizard is tried on what the agent says.
    static let types = #"""
    {"types": [
      {"name": "memory", "label": "Check and tidy notes", "description": "Reads Markdown notes, checks what they claim and proposes what to merge, what looks outdated and which links are missing. A proposal only: the notes are never modified.", "folder": "required", "folder_required": true, "folder_help": "A folder of Markdown notes, or one Markdown file.", "folder_git": false, "folder_file": true, "instructions_required": false, "instructions_min_words": 0, "instructions_help": "Optional: what to look at more closely, or what to leave alone.", "instructions_example": "Pay attention to the deployment notes: the paths and commands they name may be outdated.", "user_can_add": true, "output": "MEMORY_PROPOSAL.md", "final_state": "Needs review"},
      {"name": "cleanup", "label": "Report what to clean up in a folder", "description": "Reports what could be cleaned up in a folder, as a prioritised list. A list only: nothing is moved or deleted.", "folder": "required", "folder_required": true, "folder_help": "The folder to inspect.", "folder_git": false, "folder_file": false, "instructions_required": false, "instructions_min_words": 0, "instructions_help": "Optional: what to look for, or what must not be proposed for removal.", "instructions_example": "Look for installers, duplicates and archives already unpacked. Leave the Invoices folder out.", "user_can_add": true, "output": "CLEANUP.md", "final_state": "Done"},
      {"name": "self_improvement", "label": "Learn from failures", "description": "Created only by the agent: rereads the recent failures and proposes better instructions or limits. Accepting it turns each proposal into a lesson.", "folder": "required", "folder_required": true, "folder_help": "Created by the agent only: the failures file it prepares.", "folder_git": false, "folder_file": true, "instructions_required": false, "instructions_min_words": 0, "instructions_help": "Optional notes for the agent.", "instructions_example": "", "user_can_add": false, "output": "PROPOSALS.md", "final_state": "Needs review"},
      {"name": "tests", "label": "Write missing tests", "description": "Writes missing tests for a module of a git repository, on a branch to review. Say which module in the instructions.", "folder": "required", "folder_required": true, "folder_help": "A git repository.", "folder_git": true, "folder_file": false, "instructions_required": true, "instructions_min_words": 1, "instructions_help": "Say which module to write tests for and what matters most. Optionally add a line `test_command: …` with the command that runs the tests (default: pytest).", "instructions_example": "Cover add, cancel and review in queue/local.py, including the error cases.\ntest_command: python3 -m pytest -q tests", "user_can_add": true, "output": "a git branch", "final_state": "Needs review"},
      {"name": "docs", "label": "Write missing documentation", "description": "Adds missing docstrings and README sections in a git repository, on a branch to review. Say which module or folder in the instructions.", "folder": "required", "folder_required": true, "folder_help": "A git repository.", "folder_git": true, "folder_file": false, "instructions_required": true, "instructions_min_words": 1, "instructions_help": "Say which module or folder to document, and whether the README is included. Only comments, docstrings and Markdown files are changed.", "instructions_example": "Add the missing docstrings to the public functions of utils/. Add a \"Usage\" section to the README.", "user_can_add": true, "output": "a git branch", "final_state": "Needs review"},
      {"name": "research", "label": "Research a question", "description": "Answers the question in the instructions using the web, with the sources used.", "folder": "none", "folder_required": false, "folder_help": "Not used.", "folder_git": false, "folder_file": false, "instructions_required": true, "instructions_min_words": 3, "instructions_help": "Write the question to answer, with the context that matters: what you already know, what to compare, how detailed the answer should be.", "instructions_example": "Which static site generators support incremental builds? Compare three of them on build time, theming and Markdown extensions. One page, with sources.", "user_can_add": true, "output": "RESEARCH.md", "final_state": "Done"},
      {"name": "generic", "label": "Build something", "description": "Builds what the instructions ask for, with full freedom inside its own workspace: it may install dependencies, build, run and test for as long as it takes. Only the sandbox limits it; the result is not verified, read its REPORT.md.", "folder": "optional", "folder_required": false, "folder_help": "Optional: a folder to start from. It is copied; the original is never modified.", "folder_git": false, "folder_file": false, "instructions_required": true, "instructions_min_words": 3, "instructions_help": "Say what to build, when it counts as finished (acceptance criteria) and how it must be tested. Nobody checks the result but you: the clearer the criteria, the better the outcome.", "instructions_example": "Build a command-line tool that checks the links of every Markdown file in a folder.\n\nDone when:\n- `linkcheck DIR` lists each broken link with file and line;\n- it exits 1 when a link is broken, 0 otherwise.\n\nHow to test: unit tests with pytest on a sample folder; run them and report the result.", "user_can_add": true, "output": "REPORT.md", "final_state": "Done"}
    ]}
    """#

    static let config = #"""
    {"work_dir": "~/idle-agent-work", "idle_min": 30, "night_start": 1, "night_end": 7, "freeze_apps": true,
     "freeze_never": ["Spotify", "com.example.*"],
     "proactive_memory_dirs": ["~/notes", "~/code/**/AGENTS.md"], "proactive_cleanup_dirs": ["~/Downloads"],
     "model": {"server_cmd": ["llama-server", "-m", "~/models/sample-model-q4.gguf", "--port", "8099", "-c", "65536", "--jinja"],
               "context_window": 65536, "thinking": "low", "sampling": {"temperature": 0.7, "top_p": 0.8}},
     "notion": {"database_id": "0f3c2a1b9d8e4f7a8b6c5d4e3f2a1b0c", "data_source_id": "7a6b5c4d3e2f41a0b9c8d7e6f5a4b3c2",
                "mapping": {"properties": {"title": "Title", "state": "State"}, "states": {"Queued": "Queued"}}},
     "report": {"sender": "mac-idle-llm-agent"}}
    """#

    static let fields = #"""
    [
     {"key": "model.server_cmd", "section": "Model", "label": "Server command", "type": "command", "choices": null, "default": [], "doc": "The full command line of your model server, one argument per row. It must answer GET /health and serve an OpenAI-compatible API under /v1.", "restart_needed": true, "advanced": false},
     {"key": "model.context_window", "section": "Model", "label": "Context window", "type": "int", "choices": null, "default": 65536, "doc": "Tokens of context. It must match what the server is started with.", "restart_needed": true, "advanced": false, "min": 1024, "max": null},
     {"key": "model.thinking", "section": "Model", "label": "Thinking level", "type": "enum", "choices": ["off", "minimal", "low", "medium", "high", "xhigh"], "default": "off", "doc": "How much the model reasons before answering. When it is not off the server must allow thinking.", "restart_needed": false, "advanced": false},
     {"key": "model.max_tokens", "section": "Model", "label": "Max tokens", "type": "int", "choices": null, "default": 4096, "doc": "The longest single answer, in tokens.", "restart_needed": false, "advanced": false},
     {"key": "model.sampling", "section": "Model", "label": "Sampling", "type": "object", "choices": ["temperature", "top_p", "top_k", "min_p", "repeat_penalty"], "default": {}, "doc": "Merged into every request. Leave a value empty to use the server's own.", "restart_needed": false, "advanced": false},
     {"key": "model.server_url", "section": "Model", "label": "Server URL", "type": "string", "choices": null, "default": "http://127.0.0.1:8099", "doc": "Where the server listens.", "restart_needed": true, "advanced": true},
     {"key": "model.start_timeout_s", "section": "Model", "label": "Start timeout (s)", "type": "int", "choices": null, "default": 900, "doc": "How long to wait for the server to answer /health.", "restart_needed": false, "advanced": true},
     {"key": "model.kv_resume", "section": "Model", "label": "Resume from KV cache", "type": "enum", "choices": ["auto", true, false], "default": "auto", "doc": "llama.cpp only: saves the model's KV cache while a task runs and restores it when the task resumes.", "restart_needed": true, "advanced": true},
     {"key": "model.kv_max_disk_mb", "section": "Model", "label": "KV cache on disk (MB)", "type": "int", "choices": null, "default": 8000, "doc": "Cap for the folder of saved KV caches.", "restart_needed": false, "advanced": true},

     {"key": "idle_min", "section": "Schedule", "label": "Idle minutes", "type": "int", "choices": null, "default": 30, "doc": "The agent may start after this many minutes without keyboard or mouse input.", "restart_needed": false, "advanced": false},
     {"key": "night_start", "section": "Schedule", "label": "Night starts at (hour)", "type": "int", "choices": null, "default": 1, "doc": "Local time. Between night start and night end the shorter night threshold applies.", "restart_needed": false, "advanced": false, "min": 0, "max": 23},
     {"key": "night_end", "section": "Schedule", "label": "Night ends at (hour)", "type": "int", "choices": null, "default": 7, "doc": "Local time.", "restart_needed": false, "advanced": false},
     {"key": "idle_night_min", "section": "Schedule", "label": "Idle minutes at night", "type": "int", "choices": null, "default": 5, "doc": "The threshold used during the night.", "restart_needed": false, "advanced": false},
     {"key": "task_limit_min", "section": "Limits", "label": "Minutes per task", "type": "int", "choices": null, "default": 0, "doc": "Minutes of model time per task; 0 = no limit. Some task types set their own.", "restart_needed": false, "advanced": false},
     {"key": "max_attempts", "section": "Limits", "label": "Attempts", "type": "int", "choices": null, "default": 2, "doc": "Attempts before a task is marked Failed.", "restart_needed": false, "advanced": false},
     {"key": "swap_max_mb", "section": "Limits", "label": "Swap limit (MB)", "type": "int", "choices": null, "default": 12000, "doc": "The agent never starts with more swap than this in use.", "restart_needed": false, "advanced": false},
     {"key": "min_generation_tps", "section": "Limits", "label": "Slowest speed (tokens/s)", "type": "float", "choices": null, "default": 1.0, "doc": "A model generating fewer tokens per second than this is thrashing: the task is requeued. 0 disables the check.", "restart_needed": false, "advanced": true},
     {"key": "loop_in_a_row", "section": "Limits", "label": "Identical calls in a row", "type": "int", "choices": null, "default": 3, "doc": "Identical tool calls in a row before the run is stopped as a loop.", "restart_needed": false, "advanced": true},
     {"key": "proactive_max_per_night", "section": "Proactive", "label": "Tasks per night", "type": "int", "choices": null, "default": 0, "doc": "Cap on the tasks the agent gives itself per night; 0 = no cap.", "restart_needed": false, "advanced": false},
     {"key": "proactive_memory_dirs", "section": "Proactive", "label": "Notes to fact-check", "type": "list", "choices": null, "default": [], "doc": "Folders of Markdown notes, or single files. Paths or glob patterns (* ? ** allowed).", "restart_needed": false, "advanced": false},
     {"key": "proactive_cleanup_dirs", "section": "Proactive", "label": "Folders to inspect", "type": "list", "choices": null, "default": [], "doc": "Folders to inspect for clean-up (a report only).", "restart_needed": false, "advanced": false},
     {"key": "work_dir", "section": "General", "label": "Work folder", "type": "path", "choices": null, "default": "~/idle-agent-work", "doc": "Where the agent keeps the copies it works on and its results.", "restart_needed": true, "advanced": false},
     {"key": "output_language", "section": "General", "label": "Output language", "type": "string", "choices": null, "default": "English", "doc": "The language the agent writes its results in.", "restart_needed": false, "advanced": false},

     {"key": "notion.database_id", "section": "Notion", "label": "Database id", "type": "string", "choices": null, "default": "", "doc": "The queue's database. idle-agent notion-setup creates it and prints both ids.", "restart_needed": true, "advanced": false},
     {"key": "notion.data_source_id", "section": "Notion", "label": "Data source id", "type": "string", "choices": null, "default": "", "doc": "Leave empty to use only the local queue.", "restart_needed": true, "advanced": false},
     {"key": "notion.token_file", "section": "Notion", "label": "Token file", "type": "path", "choices": null, "default": "~/.config/mac-idle-llm-agent/notion_token", "doc": "The file that holds the integration token (mode 600).", "restart_needed": true, "advanced": true},
     {"key": "notion.mapping", "section": "Notion", "label": "Column mapping", "type": "mapping", "choices": null, "default": {}, "doc": "Renames properties and select options if your database is not in English.", "restart_needed": true, "advanced": true},
     {"key": "report.notion_data_source_id", "section": "Report", "label": "Report data source id", "type": "string", "choices": null, "default": "", "doc": "Set it to also publish the morning report as a row of a Notion data source.", "restart_needed": false, "advanced": false},
     {"key": "report.sender", "section": "Report", "label": "Sender", "type": "string", "choices": null, "default": "mac-idle-llm-agent", "doc": "The name the report is signed with.", "restart_needed": false, "advanced": false},
     {"key": "report.mapping", "section": "Report", "label": "Report columns", "type": "mapping", "choices": null, "default": {}, "doc": "Which columns of the report data source to fill.", "restart_needed": false, "advanced": true},

     {"key": "freeze_apps", "section": "Freezing", "label": "Freeze apps while working", "type": "bool", "choices": null, "default": false, "doc": "While the model works, pause the other apps so their memory is paged out; they resume exactly as they were.", "restart_needed": false, "advanced": false},
     {"key": "freeze_never", "section": "Freezing", "label": "Never freeze (patterns)", "type": "list", "choices": null, "default": [], "doc": "App names, bundle ids or process names, with * ? wildcards.", "restart_needed": false, "advanced": false},
     {"key": "freeze_also", "section": "Freezing", "label": "Freeze also", "type": "list", "choices": null, "default": [], "doc": "Menu bar or background apps (no Dock icon) to freeze as well.", "restart_needed": false, "advanced": true}
    ]
    """#

    static let lessons = #"""
    {"lessons": [
      {"id": "l-007", "type": "tests", "created": "2026-12-10T08:15:00+01:00", "source_task": "t-090", "text": "Run the project's own test command once before writing new tests, to learn how it is invoked.", "active": true,
       "before": {"passed": 3, "total": 8}, "after": {"passed": 6, "total": 7}, "verdict": "helped"},
      {"id": "l-006", "type": "tests", "created": "2026-12-10T08:15:00+01:00", "source_task": "t-090", "text": "After two identical tool errors, stop and report instead of trying a third time.", "active": true,
       "before": {"passed": 3, "total": 8}, "after": {"passed": 1, "total": 2}, "verdict": "too early to say"},
      {"id": "l-004", "type": "research", "created": "2026-12-02T07:40:00+01:00", "source_task": "t-071", "text": "Name the source next to every figure, not in a list at the end.", "active": true,
       "before": {"passed": 5, "total": 9}, "after": {"passed": 4, "total": 9}, "verdict": "no visible effect"},
      {"id": "l-002", "type": "cleanup", "created": "2026-11-20T07:12:00+01:00", "source_task": "t-040", "text": "Group the report by folder, largest first.", "active": false,
       "before": {"passed": 0, "total": 0}, "after": {"passed": 0, "total": 0}, "verdict": ""}
    ]}
    """#

    static let freezePlan = #"""
    {"enabled": true, "blocked": "",
     "freeze": [{"app": "Safari", "bundle_id": "com.apple.Safari", "processes": 14, "rss_mb": 2310},
                {"app": "Slack", "bundle_id": "com.tinyspeck.slackmacgap", "processes": 6, "rss_mb": 890},
                {"app": "Mail", "bundle_id": "com.apple.mail", "processes": 3, "rss_mb": 412},
                {"app": "Notes", "bundle_id": "com.apple.Notes", "processes": 2, "rss_mb": 180}],
     "keep": [{"app": "Terminal", "bundle_id": "com.apple.Terminal", "processes": 5, "rss_mb": 240, "reason": "terminal emulator", "source": "builtin"},
              {"app": "Music", "bundle_id": "com.apple.Music", "processes": 2, "rss_mb": 310, "reason": "playing audio", "source": "rule"},
              {"app": "Spotify", "bundle_id": "com.spotify.client", "processes": 4, "rss_mb": 520, "reason": "listed in freeze_never", "source": "config"}]}
    """#

    static let journal = #"""
    {"events": [
      {"time": "2026-12-12T01:05:10+01:00", "event": "guard", "can_start": true, "reasons": []},
      {"time": "2026-12-12T01:05:12+01:00", "event": "server_start", "cmd": "llama-server -m sample-model-q4.gguf"},
      {"time": "2026-12-12T01:06:40+01:00", "event": "freeze", "apps": ["Safari", "Mail", "Slack"], "freed_mb": 3612},
      {"time": "2026-12-12T01:06:41+01:00", "event": "task_start", "task": "t-104", "title": "Write tests for the queue module", "attempt": 1},
      {"time": "2026-12-12T01:19:02+01:00", "event": "tool", "task": "t-104", "name": "run_tests", "ok": false},
      {"time": "2026-12-12T01:24:30+01:00", "event": "tool", "task": "t-104", "name": "run_tests", "ok": true},
      {"time": "2026-12-12T01:29:55+01:00", "event": "check", "task": "t-104", "passed": true, "what": "tests run and pass in the sandbox"},
      {"time": "2026-12-12T01:30:01+01:00", "event": "thaw", "apps": 3, "why": "user is back"}
    ]}
    """#
}
