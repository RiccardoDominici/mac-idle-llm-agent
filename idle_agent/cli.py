"""The `idle-agent` command: add, list, show and cancel the tasks of the queue, read the journal,
run the main loop or one task, show the sensors (docs/design.md §3, §6).

The queue is opened by wiring.open_queue(): the local SQLite queue alone, or Notion with its local mirror.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from idle_agent.queue.base import LIST_LIMIT, Queue
from idle_agent.config import Config, ConfigError
from idle_agent.journal import Journal, default_folder, folder as journal_folder, format_event
from idle_agent.model import PRIORITIES, PRIORITY_NAME, Task, State, TaskType


def _state(text: str) -> State:
    for s in State:
        if s.value.lower() == text.strip().lower():
            return s
    values = ", ".join(s.value for s in State)
    raise argparse.ArgumentTypeError(f"invalid state '{text}' (values: {values})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="idle-agent", description="Task queue of the idle-time agent.")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    a = sub.add_parser("add", help="add a task to the queue and print its id")
    a.add_argument("title", help="short title of the task")
    a.add_argument("--type", required=True, choices=[t.value for t in TaskType],
                   help="task type")
    a.add_argument("--instructions", required=True, help="detailed instructions for the agent")
    a.add_argument("--folder", default="", help="project folder or input path (generic: optional, copied as the starting point)")
    a.add_argument("--priority", choices=list(PRIORITIES), default="normal", help="priority (default: normal)")
    a.add_argument("--by", default="user", dest="requested_by", metavar="NAME",
                   help="who asks for the task (default: user)")

    ls = sub.add_parser("list", help="list the tasks")
    ls.add_argument("--state", type=_state, nargs="+", metavar="STATE",
                    help="filter by state (e.g. 'Queued' 'Done'); default: Queued and Running")
    ls.add_argument("--all", action="store_true", help="show every state")

    sh = sub.add_parser("show", help="show every field of a task")
    sh.add_argument("id", help="task id")

    ca = sub.add_parser("cancel", help="cancel a task that is still 'Queued'")
    ca.add_argument("id", help="task id")

    rv = sub.add_parser("review", help="close a task that is 'Needs review': accept it (Done) or reject it (Cancelled)")
    rv.add_argument("id", help="task id")
    verdict = rv.add_mutually_exclusive_group(required=True)
    verdict.add_argument("--accept", action="store_true", help="the result is good: the task becomes Done")
    verdict.add_argument("--reject", action="store_true", help="the result is not wanted: the task becomes Cancelled")
    rv.add_argument("--note", default="", help="a note kept in the task's outcome")

    sub.add_parser("run", help="run the main loop (used by launchd; it keeps running)")
    rt = sub.add_parser("run-task", help="run one task now, ignoring the presence rules (rehearsal)")
    rt.add_argument("id", help="task id")
    sub.add_parser("sensors", help="show what the guard sees and whether the agent could start now")

    sub.add_parser("doctor", help="check the installation and the configuration, with hints for what is wrong")
    ns = sub.add_parser("notion-setup", help="create the queue database in Notion and print the ids for the configuration")
    ns.add_argument("--parent-page", required=True, metavar="PAGE_ID",
                    help="id or URL of the Notion page (shared with the integration) under which to create it")
    ns.add_argument("--title", default="Idle agent queue", help="title of the new database")

    fr = sub.add_parser("freeze", help="list the apps the agent would freeze while it works, and why the others are left alone")
    fr.add_argument("--dry-run", action="store_true",
                    help="required: only the agent freezes, right before it loads the model")
    sub.add_parser("thaw", help="start every app the agent left frozen again (safe at any time)")

    le = sub.add_parser("lessons", help="the agent's own memory: list the lessons (with whether they helped) or remove one")
    le.add_argument("action", nargs="?", choices=["list", "remove"], default="list", help="default: list")
    le.add_argument("id", nargs="?", help="id of the lesson to remove")

    ap = sub.add_parser("api", help="JSON interface for the menu bar app: one JSON object out (docs/contract.md)")
    ap.add_argument("rest", nargs=argparse.REMAINDER, help="the api command and its arguments")

    jo = sub.add_parser("journal", help="read the agent's journal back (what it did and why)")
    jo.add_argument("--day", help="day YYYY-MM-DD (default: today)")
    jo.add_argument("--task", help="only the events of this task")
    return parser


def _cmd_journal(args: argparse.Namespace) -> int:
    import datetime as dt
    folder = default_folder(Config.load())
    day = dt.date.fromisoformat(args.day) if args.day else None
    rows = Journal(folder).read(day, args.task)
    if not rows:
        print("No journal events for this day.")
        return 0
    for r in rows:
        print(format_event(r))
    if args.task:
        print(f"\nAll the material of the task: {folder / 'tasks' / args.task}")
    return 0


def _cmd_lessons(args: argparse.Namespace, cfg: Config) -> int:
    """Lessons are created by `review --accept` of a self_improvement task; here the user reads them,
    sees from the journal whether they helped, and removes the ones that did not."""
    from idle_agent import lessons
    if args.action == "remove":
        if not args.id:
            print("Which lesson? Usage: idle-agent lessons remove ID", file=sys.stderr)
            return 1
        if not lessons.remove(cfg, args.id):
            print(f"Lesson not found: {args.id}", file=sys.stderr)
            return 1
        print(f"Lesson {args.id} removed.")
        return 0
    rows = lessons.summary(cfg, default_folder(cfg))
    if not rows:
        print(f"No lessons yet. They are created when you accept a self_improvement task "
              f"(idle-agent review ID --accept) and kept in {lessons.folder(cfg)}.")
        return 0
    for r in rows:
        print(f"{r['id']}  [{r['type']}{'' if r['active'] else ', inactive'}]  created {r['created'][:10]}"
              f"{', from task ' + r['source_task'] if r['source_task'] else ''}")
        print(f"    {r['text']}")
        print(f"    {r['stats_text']}")
    cap_chars = int(cfg.lessons_max_chars or 0)
    for task_type in sorted({r["type"] for r in rows if r["active"] and r["type"] != lessons.ANY_TYPE}):
        _, left_out = lessons.select(lessons.load(cfg), task_type, cap_chars)
        if left_out:
            print(f"Note: {len(left_out)} lesson(s) of type {task_type} do not fit in lessons_max_chars "
                  f"({cap_chars}) and are left out of the prompts: {', '.join(l.id for l in left_out)}")
    return 0


def _cmd_freeze(args: argparse.Namespace, cfg: Config, out=print, freezer=None) -> int:
    """Read-only: what a freeze would do right now. Nothing is stopped from the command line."""
    if not args.dry_run:
        print("Only `idle-agent freeze --dry-run` exists: the agent freezes by itself, right before it loads the "
              "model, and thaws when it stops or you come back. To undo a freeze: idle-agent thaw.", file=sys.stderr)
        return 2
    from idle_agent.freeze import never, state
    from idle_agent.freeze.freezer import Freezer
    freezer = freezer or Freezer(cfg)
    plan = freezer.plan()
    out(f"freeze_apps is {'on' if cfg.freeze_apps else 'off (nothing is frozen until it is true in the configuration)'}.")
    frozen = state.app_names(state.read(cfg.data_dir))
    if frozen:
        out(f"Frozen right now: {', '.join(frozen)}")
    if plan.blocked:
        out(f"\nNothing would be frozen: {plan.blocked}.")
    out(f"\nWould be frozen ({len(plan.freeze)} apps, {len(plan.procs)} processes, "
        f"{round(sum(a.rss_kb for a in plan.freeze) / 1024)} MB resident):")
    for a in plan.freeze:
        out(f"  {a.name:<28} {len(a.procs):>3} processes {round(a.rss_kb / 1024):>6} MB  {a.bundle_id}")
        if a.spared:
            out(f"      except {', '.join(sorted({p.name for p in a.spared}))}: helper of a never-freeze program, left running")
    if not plan.freeze:
        out("  (none)")
    out(f"\nLeft running ({len(plan.excluded)} apps):")
    for a in plan.excluded:
        out(f"  {a.name:<28} {len(a.procs):>3} processes {round(a.rss_kb / 1024):>6} MB  {a.reason}")
    out("  everything outside /Applications, ~/Applications and /System/Applications is never a candidate")
    out("\nNever-freeze list:")
    rules = never.all_rules(cfg)
    for source, title in (("builtin", "built in"), ("config", "configuration (freeze_never)"),
                          ("app list", f"menu bar app ({never.APP_LIST_FILE})")):
        entries = [r.label for r in rules if r.source == source]
        out(f"  {title}:" + ("" if entries else " (empty)"))
        for e in entries:
            out(f"    {e}")
    if cfg.freeze_also:
        out(f"  menu bar / background apps frozen as well (freeze_also): {', '.join(map(str, cfg.freeze_also))}")
    return 0


def _cmd_thaw(data_dir: Path, out=print, **kw) -> int:
    from idle_agent.freeze.freezer import thaw
    done = thaw(data_dir, "idle-agent thaw", Journal(journal_folder(data_dir)), **kw)
    if done is None:
        out("Nothing is frozen.")
        return 0
    out(f"Thawed {done['count']} processes" + (f" ({', '.join(done['apps'])})" if done["apps"] else "") + ".")
    if done["still_stopped"]:
        out(f"{done['still_stopped']} did not start again: quit and reopen those apps.")
        return 1
    return 0


def _format_table(tasks: list[Task]) -> str:
    header = ("ID", "STATE", "TYPE", "PRIORITY", "TITLE")
    rows = [
        (c.id, c.state.value, c.type.value, PRIORITY_NAME.get(c.priority, str(c.priority)), c.title)
        for c in tasks
    ]
    widths = [max(len(r[i]) for r in [header] + rows) for i in range(4)]

    def row(values) -> str:
        parts = [values[i].ljust(widths[i]) for i in range(4)]
        return "  ".join(parts + [values[4]]).rstrip()

    return "\n".join([row(header)] + [row(r) for r in rows])


def _cmd_add(args: argparse.Namespace, queue: Queue) -> int:
    c = Task(
        title=args.title,
        type=TaskType(args.type),
        instructions=args.instructions,
        folder=args.folder,
        priority=PRIORITIES[args.priority],
        requested_by=args.requested_by,
    )
    print(queue.add(c).id)
    return 0


def _cmd_list(args: argparse.Namespace, queue: Queue) -> int:
    if args.all:
        states = None
    elif args.state:
        states = args.state
    else:
        states = [State.QUEUED, State.RUNNING]
    tasks = queue.list_tasks(states, limit=LIST_LIMIT)
    if not tasks:
        print("No tasks.")
        return 0
    print(_format_table(tasks))
    return 0


def _cmd_show(args: argparse.Namespace, queue: Queue) -> int:
    from idle_agent import actions
    try:
        c = actions.find(queue, args.id)
    except actions.ActionError as e:
        print(e, file=sys.stderr)
        return 1
    for field, value in c.to_dict().items():
        print(f"{field}: {value}")
    return 0


def _cmd_cancel(args: argparse.Namespace, queue: Queue) -> int:
    from idle_agent import actions
    try:
        c = actions.cancel(queue, Config.load(), args.id)
    except actions.ActionError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"Task {c.id} cancelled.")
    return 0


def notion_setup(cfg: Config, parent_page: str, title: str = "Idle agent queue", transport=None, out=print) -> int:
    """Create the queue database under `parent_page` with the schema the configured mapping expects."""
    import re
    from idle_agent.queue import notion
    token = notion.load_token(cfg.notion.token_file)
    if not token:
        print(f"No Notion token in {cfg.notion.token_file}: create an internal integration, save its token "
              f"there (chmod 600) and share the parent page with it.", file=sys.stderr)
        return 1
    hexa = "[0-9a-fA-F]"       # a bare 32-digit id (as in a page URL) or a dashed UUID
    found = re.findall(rf"(?<!{hexa})({hexa}{{32}}|{hexa}{{8}}(?:-{hexa}{{4}}){{3}}-{hexa}{{12}})(?!{hexa})", parent_page)
    if not found:
        print(f"'{parent_page}' does not contain a Notion page id (32 hexadecimal digits).", file=sys.stderr)
        return 1
    page_id = found[-1].replace("-", "").lower()
    try:
        mapping = notion.NotionMapping.from_dict(cfg.notion.mapping)
        client = notion.NotionClient(token, transport=transport, sleep=lambda s: None)
        schema = notion.database_schema(mapping)
        code = mapping.prop("code")
        without_code = False
        try:
            db = client.create_database(page_id, title, schema)
        except notion.NotionError as e:
            if e.status != 400:
                raise
            # the unique-id column is the one property Notion may refuse to create through the API
            db = client.create_database(page_id, title, {k: v for k, v in schema.items() if k != code})
            without_code = True
    except (notion.NotionError, ValueError) as e:
        print(f"Notion refused: {e}", file=sys.stderr)
        return 1
    sources = db.get("data_sources") or []
    data_source_id = sources[0].get("id", "") if sources else ""
    out(f"Created the database '{title}'" + (f": {db['url']}" if db.get("url") else "."))
    out("Put these in the \"notion\" section of your configuration:")
    out(f'  "database_id": "{db.get("id", "")}",')
    out(f'  "data_source_id": "{data_source_id}"')
    if without_code:
        out(f"Notion did not accept the unique-id column: add an ID property named '{code}' to the database by hand, "
            "otherwise tasks typed directly in Notion (which have no local id) are skipped.")
    if not data_source_id:
        out("(Notion did not return a data source id: open the database, copy the id of its data source "
            "from the ⋯ menu > Manage data sources.)")
    return 0


def _cmd_review(args: argparse.Namespace, queue: Queue) -> int:
    """Only the task's state changes (idle_agent/actions.py); an accepted self_improvement task becomes lessons."""
    from idle_agent import actions, lessons
    cfg = Config.load()
    try:
        r = actions.review(queue, cfg, args.id, args.accept, args.note)
    except actions.ActionError as e:
        print(e, file=sys.stderr)
        return 1
    c = r.task
    print(f"Task {c.id} {r.verdict.lower()}: now '{c.state.value}'." + (f" Result kept: {c.result}" if c.result else ""))
    for lesson in r.lessons:
        print(f"Lesson {lesson.id} saved for the type '{lesson.type}': it will be added to the prompts of that type.")
    for reason in r.skipped:
        print(f"Not saved as a lesson — {reason}.")
    if r.lessons:
        print(f"Lessons are kept in {lessons.folder(cfg)}; see them with `idle-agent lessons`.")
    return 0


_COMMANDS = {
    "review": _cmd_review,
    "add": _cmd_add,
    "list": _cmd_list,
    "show": _cmd_show,
    "cancel": _cmd_cancel,
}


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except ConfigError as e:
        print(f"Configuration error: {e}\nRun `idle-agent doctor` for details.", file=sys.stderr)
        return 2


def _main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["api"]:                 # its own parser: always JSON on stdout, exit 0 or 1
        from idle_agent import api
        return api.main(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 1
    if args.command == "journal":
        return _cmd_journal(args)
    if args.command == "thaw":          # a broken configuration must not keep the apps frozen
        return _cmd_thaw(Config.load_or_defaults()[0].data_dir)
    if args.command == "freeze":
        return _cmd_freeze(args, Config.load())
    if args.command == "lessons":
        return _cmd_lessons(args, Config.load())
    if args.command == "doctor":
        from idle_agent import doctor
        cfg, problem = Config.load_or_defaults()
        return doctor.main(cfg, config_error=problem or "")
    if args.command == "notion-setup":
        return notion_setup(Config.load(), args.parent_page, args.title)
    if args.command in ("run", "run-task", "sensors"):
        from idle_agent import wiring
        cfg = Config.load()
        wiring.configure_logging(cfg)
        if args.command == "run":
            wiring.real_agent(cfg).run()
            return 0
        if args.command == "run-task":
            return wiring.run_now(cfg, args.id)
        import datetime as dt
        from idle_agent.guard import can_start
        from idle_agent.presence import read_sensors
        from idle_agent import status as st
        s = read_sensors(cfg)
        for k, v in vars(s).items():
            print(f"{k:<22} {v}")
        ok, reasons = can_start(s, cfg, dt.datetime.now(), st.dont_start_file(cfg.data_dir).exists())
        print("\nCould start now:", "yes" if ok else "no — " + "; ".join(reasons))
        return 0
    from idle_agent import wiring
    return _COMMANDS[args.command](args, wiring.open_queue(Config.load()))


if __name__ == "__main__":
    raise SystemExit(main())
