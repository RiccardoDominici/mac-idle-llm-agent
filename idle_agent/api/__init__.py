"""`idle-agent api <command>`: the JSON interface the menu bar app uses to manage everything — the
queue, the configuration, Notion, the freezing of apps, the lessons (contract: docs/contract.md,
"JSON API for the app").

main       parse the command, run it, print exactly one JSON object; exit 0, or 1 with {"error": …}
tasks      the queue: tasks, task, add, cancel, review, types
settings   the configuration: config, config-set, notion-token-set, notion-test
fields     what the app needs to draw a form for every configuration key
configfile the configuration file as raw JSON: read, change by dotted key, write atomically
system     the agent itself: status, restart, control, journal, lessons, freeze-plan, thaw

No rule of the agent lives here: each command calls the code the `idle-agent` commands use."""
from idle_agent.api.main import ApiError, main

__all__ = ["ApiError", "main"]
