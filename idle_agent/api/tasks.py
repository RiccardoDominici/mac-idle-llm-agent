"""The queue for the app: list, read, add, cancel, review, and what each task type needs.

The queue is opened with wiring.open_queue, as every `idle-agent` command does, so a task added or
closed here is mirrored to Notion in the same way."""
from __future__ import annotations

from pathlib import Path

from idle_agent import actions, wiring
from idle_agent.api.main import ApiError, load_config
from idle_agent.journal import Journal, default_folder, format_event
from idle_agent.model import PRIORITIES, PRIORITY_NAME, State, Task, TaskType
from idle_agent.queue.base import LIST_LIMIT
from idle_agent.queue.notion import page_url
from idle_agent.tasks.base import handler_for

ACTIVE = (State.QUEUED, State.RUNNING, State.NEEDS_REVIEW)
FINISHED = (State.DONE, State.FAILED, State.CANCELLED)
FINISHED_SHOWN = 50
RESULT_CHARS = 20000
LOG_LINES = 30

# What the app's "new task" wizard says about each type (docs/usage.md, "Task types"). Output, final
# state and the need for a git repository are read from the type's handler; a test checks every
# TaskType has an entry here, and that what is declared required is what the handler refuses.
#   folder: "none" (not used) | "optional" | "required"; folder_file: one Markdown file will do too
#   instructions_min_words: 0 = the instructions may be left empty
TYPE_INFO: dict[TaskType, dict] = {
    TaskType.RESEARCH: {
        "label": "Research a question",
        "folder": "none", "folder_help": "Not used.",
        "description": "Answers the question in the instructions using the web, with the sources used.",
        "instructions_min_words": 3,
        "instructions_help": "Write the question to answer, with the context that matters: what you already "
                             "know, what to compare, how detailed the answer should be.",
        "instructions_example": "Which static site generators support incremental builds? Compare three of "
                                "them on build time, theming and Markdown extensions. One page, with sources."},
    TaskType.GENERIC: {
        "label": "Build something",
        "folder": "optional",
        "folder_help": "Optional: a folder to start from. It is copied; the original is never modified.",
        "description": "Builds what the instructions ask for, with full freedom inside its own workspace: it "
                       "may install dependencies, build, run and test for as long as it takes. Only the "
                       "sandbox limits it; the result is not verified, read its REPORT.md.",
        "instructions_min_words": 3,
        "instructions_help": "Say what to build, when it counts as finished (acceptance criteria) and how it "
                             "must be tested. Nobody checks the result but you: the clearer the criteria, the "
                             "better the outcome.",
        "instructions_example": "Build a command-line tool that checks the links of every Markdown file in a "
                                "folder.\n\nDone when:\n- `linkcheck DIR` lists each broken link with file and "
                                "line;\n- it exits 1 when a link is broken, 0 otherwise.\n\nHow to test: unit "
                                "tests with pytest on a sample folder; run them and report the result."},
    TaskType.TESTS: {
        "label": "Write missing tests",
        "folder": "required", "folder_help": "A git repository.",
        "description": "Writes missing tests for a module of a git repository, on a branch to review. Say which "
                       "module in the instructions.",
        "instructions_min_words": 1,
        "instructions_help": "Say which module to write tests for and what matters most. Optionally add a line "
                             "`test_command: …` with the command that runs the tests (default: pytest).",
        "instructions_example": "Cover add, cancel and review in queue/local.py, including the error cases.\n"
                                "test_command: python3 -m pytest -q tests"},
    TaskType.DOCS: {
        "label": "Write missing documentation",
        "folder": "required", "folder_help": "A git repository.",
        "description": "Adds missing docstrings and README sections in a git repository, on a branch to review. "
                       "Say which module or folder in the instructions.",
        "instructions_min_words": 1,
        "instructions_help": "Say which module or folder to document, and whether the README is included. "
                             "Only comments, docstrings and Markdown files are changed.",
        "instructions_example": "Add the missing docstrings to the public functions of utils/. Add a \"Usage\" "
                                "section to the README."},
    TaskType.MEMORY: {
        "label": "Check and tidy notes",
        "folder": "required", "folder_file": True,
        "folder_help": "A folder of Markdown notes, or one Markdown file.",
        "description": "Reads Markdown notes, checks what they claim and proposes what to merge, what looks "
                       "outdated and which links are missing. A proposal only: the notes are never modified.",
        "instructions_min_words": 0,
        "instructions_help": "Optional: what to look at more closely, or what to leave alone.",
        "instructions_example": "Pay attention to the deployment notes: the paths and commands they name may be "
                                "outdated."},
    TaskType.CLEANUP: {
        "label": "Report what to clean up in a folder",
        "folder": "required", "folder_help": "The folder to inspect.",
        "description": "Reports what could be cleaned up in a folder, as a prioritised list. A list only: nothing "
                       "is moved or deleted.",
        "instructions_min_words": 0,
        "instructions_help": "Optional: what to look for, or what must not be proposed for removal.",
        "instructions_example": "Look for installers, duplicates and archives already unpacked. Leave the "
                                "Invoices folder out."},
    TaskType.SELF_IMPROVEMENT: {
        "label": "Learn from failures",
        "folder": "required", "folder_file": True,
        "folder_help": "Created by the agent only: the failures file it prepares.",
        "description": "Created only by the agent: rereads the recent failures and proposes better instructions "
                       "or limits. Accepting it turns each proposal into a lesson.",
        "instructions_min_words": 0,
        "instructions_help": "Optional notes for the agent.",
        "instructions_example": ""},
}


def task_dict(c: Task) -> dict:
    """The `Task` object of the contract. Priority is "high" | "normal" | "low", as in `api add`."""
    return {"id": c.id, "title": c.title, "type": c.type.value, "state": c.state.value,
            "priority": PRIORITY_NAME.get(c.priority, "normal"), "instructions": c.instructions,
            "folder": c.folder, "outcome": c.outcome, "result": c.result, "attempts": c.attempts,
            "duration_min": c.duration_min, "created": c.created, "modified": c.modified,
            "proactive": bool(c.proactive), "requested_by": c.requested_by,
            "notion_url": page_url(c.notion_id) or None}


def list_tasks(args, payload) -> dict:
    """Default: what is waiting, running or to review, then the last 50 finished; newest first in both."""
    queue = wiring.open_queue(load_config())
    if args.all:
        tasks = queue.list_tasks(None, limit=LIST_LIMIT)
    else:
        tasks = queue.list_tasks(list(ACTIVE), limit=LIST_LIMIT) + queue.list_tasks(list(FINISHED), limit=FINISHED_SHOWN)
    return {"tasks": [task_dict(c) for c in tasks]}


def _result_text(c: Task, cfg) -> str | None:
    """The beginning of the result when it is a file. Never the Notion token file: `result` is a
    field of the queue, and no command may print the token."""
    if not c.result or "\n" in c.result:
        return None
    f = Path(c.result).expanduser()
    try:
        if not f.is_absolute() or not f.is_file():
            return None
        if f.resolve() == Path(cfg.notion.token_file).expanduser().resolve():
            return None
        with open(f, encoding="utf-8", errors="replace") as fh:
            return fh.read(RESULT_CHARS)
    except OSError:
        return None


def show(args, payload) -> dict:
    cfg = load_config()
    try:
        c = actions.find(wiring.open_queue(cfg), args.id)
    except actions.ActionError as e:
        raise ApiError(str(e)) from e
    events = Journal(default_folder(cfg)).read_range(task=c.id, limit=LOG_LINES)
    return {"task": task_dict(c), "result_text": _result_text(c, cfg), "log_tail": [format_event(r) for r in events]}


def _text(payload: dict, key: str, required: bool = False) -> str:
    value = payload.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(f"'{key}' must be a string", field=key)
    if required and not value.strip():
        raise ApiError(f"'{key}' is required", field=key)
    return value


def add(args, payload) -> dict:
    """A task that could not even start (no folder for a type that needs one, no question…) is
    refused here, with the reason the agent itself would give when its turn came."""
    title = _text(payload, "title", required=True).strip()
    kind = _text(payload, "type", required=True).strip()
    if kind not in {t.value for t in TaskType}:
        raise ApiError(f"unknown task type '{kind}' (one of: {', '.join(t.value for t in TaskType)})", field="type")
    priority = _text(payload, "priority").strip() or "normal"
    if priority not in PRIORITIES:
        raise ApiError(f"'priority' must be one of: {', '.join(PRIORITIES)}", field="priority")
    c = Task(title=title, type=TaskType(kind), instructions=_text(payload, "instructions"),
             folder=_text(payload, "folder").strip(), priority=PRIORITIES[priority], requested_by="user")
    handler = handler_for(c.type)
    problem = handler.problems(c) if handler is not None else ""
    if problem:
        raise ApiError(f"This task could not start: {problem}.",
                       field="folder" if "folder" in problem or "file" in problem else "instructions")
    return {"id": wiring.open_queue(load_config()).add(c).id}


def cancel(args, payload) -> dict:
    cfg = load_config()
    try:
        actions.cancel(wiring.open_queue(cfg), cfg, args.id)
    except actions.ActionError as e:
        raise ApiError(str(e)) from e
    return {"ok": True}


def review(args, payload) -> dict:
    verdict = payload.get("verdict")
    if verdict not in ("accept", "reject"):
        raise ApiError('\'verdict\' must be "accept" or "reject"', field="verdict")
    cfg = load_config()
    try:
        r = actions.review(wiring.open_queue(cfg), cfg, args.id, verdict == "accept", _text(payload, "note"))
    except actions.ActionError as e:
        raise ApiError(str(e)) from e
    return {"ok": True, "lessons_created": len(r.lessons)}


def type_dict(t: TaskType) -> dict:
    """One entry of `api types`: what the type does and everything the app must ask for before `api add`
    can accept the task. `folder_required` is kept for apps older than `folder`."""
    info, handler = TYPE_INFO[t], handler_for(t)
    words = info["instructions_min_words"]
    return {"name": t.value, "label": info["label"], "description": info["description"],
            "folder": info["folder"], "folder_required": info["folder"] == "required",
            "folder_help": info["folder_help"], "folder_git": bool(handler.on_code),
            "folder_file": bool(info.get("folder_file", False)),
            "instructions_required": words > 0, "instructions_min_words": words,
            "instructions_help": info["instructions_help"], "instructions_example": info["instructions_example"],
            "user_can_add": t is not TaskType.SELF_IMPROVEMENT,
            "output": "a git branch" if handler.on_code else handler.file_output,
            "final_state": handler.final_state_ok.value}


def types(args, payload) -> dict:
    return {"types": [type_dict(t) for t in TaskType]}
