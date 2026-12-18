# Contributing

## Ground rules

- **Python standard library only** for the agent, Python 3.10 or newer. The one exception is the
  runner of the harness, `idle_agent/runner/openhands_runner.py`: it runs in the SDK's own Python 3.12
  environment, and it is the only code that imports the OpenHands SDK. The app is Swift with AppKit only.
- **Small modules with one responsibility.** Whatever touches the outside world (sensors, the model
  server, the harness, Notion, the clock) is injected, so that it can be replaced in tests.
- **A change in behaviour starts in [docs/design.md](docs/design.md).** Its section numbers are
  cited by comments in the code (as `REQUIREMENTS.md §N`, the file's former name); keep them stable.
- **Tests are run, not only read**, and commits explain why.
- **No secrets and no personal data** in the repository: no tokens, no real ids, no home paths.
- The agent and the app communicate only through the files described in
  [docs/contract.md](docs/contract.md). Change that document together with both sides.

## Running the tests

```sh
python3 -m unittest discover -s tests            # the whole suite
python3 -m unittest tests.test_guard             # one module
python3 -m unittest tests.test_guard -v          # with test names
```

Run them from the repository root. The suite needs **no model, no OpenHands SDK and no Notion
account**, and it does not touch your installation: tests use temporary folders, a temporary queue
(`IDLE_AGENT_DB`), fake transports for Notion and a fake harness.

Some tests are skipped automatically where they cannot run (no `sandbox-exec`, no `plutil`: that is,
not on a Mac, or no SDK environment for the test of the real harness, see below).

### The fake harness

`tests/fake_harness.py` stands in for the harness. It prints the same JSON events as
`idle_agent/runner/openhands_runner.py` (the docstring of that file describes them) and behaves as
told by environment variables; the executor is pointed at it with `IDLE_AGENT_HARNESS_CMD`.

| Variable | Effect |
|---|---|
| `HARNESS_FAKE` | `ok` (default), `loop`, `loop_spread`, `slow`, `crawl`, `hang`, `hang_inside`, `error`, `silent` |
| `HARNESS_FAKE_WRITE` | JSON `{relative path: content}`: files to write in the working copy (mode `ok`) |
| `HARNESS_FAKE_COMPACT` | if set, mode `ok` also reports one successful compaction |
| `HARNESS_FAKE_CRAWL` | JSON for mode `crawl`: how many deltas, the seconds between them, the silence before the first |
| `HARNESS_FAKE_REQUESTS` | file to which every run appends its request (the JSON object read on stdin) as one line |
| `HARNESS_FAKE_PID` | file where modes `slow` and `hang` write the pid of the child they start |

`tests/execution_helpers.py` has the shared fixtures: a temporary configuration, the fake harness, a
temporary git repository. When a test needs "what the model wrote", it passes it through
`HARNESS_FAKE_WRITE` and lets the real executor, sandbox and check do the rest.

### The real harness, against a fake model server

`tests/fake_openai.py` is a fake model server that streams answers the way llama-server does.
`tests/test_openhands_runner.py` runs the real SDK, in the real sandbox, against that server. It needs
a Python 3.12+ environment with `openhands-sdk` and `openhands-tools`, given with
`IDLE_AGENT_OPENHANDS_PYTHON` (default: the environment that `install.sh` creates); without one the
test is skipped.

### The live sandbox boundary tests

`tests/test_sandbox_boundaries.py` is different on purpose: it generates a real profile and runs
real commands under `sandbox-exec`, to prove the guarantees given to the user — secrets are
unreadable, writes outside the working copy fail, `launchctl`, `osascript`, `docker` and `security`
do not run, other local services and the Docker socket cannot be reached, the model's port and the
internet can.

- They run only on macOS and are part of the normal suite.
- One of them needs the internet; set `IDLE_AGENT_OFFLINE=1` to skip it.
- They only *try* to read your files and expect to be refused; nothing is changed.
- Run them after a macOS upgrade, and whenever you touch `sandbox/harness.sb.tmpl` or
  `idle_agent/execution/sandbox.py`. If you add a path to the deny list, add a case here.

### The installer test

The freeze tests (`tests/test_freeze_*.py`) use made-up process tables and a fake `kill`
(`tests/freeze_helpers.py`): **no test may ever signal a real process of the person at the Mac.**
`tests/test_freeze_integration.py` is the one place with real signals, and only to `/bin/sleep`
dummies it starts itself through links in a made-up `<tmp>/Applications/FreezeDummy.app`; its `kill`
refuses any other pid. It also kills a stand-in "agent" with SIGKILL and checks that the watchdog
thaws.

`tests/test_install.py` runs `install.sh` against a throw-away `HOME`, with `launchctl` replaced by
a stub and the app build skipped. Nothing of the real user is touched and no service is loaded.

### With a real model

```sh
python3 tests/manual_e2e.py
```

Not part of the suite. It runs one small `cleanup` task through the real harness (the OpenHands SDK),
the real sandbox and your configured model server (which it starts unless one is already answering,
and stops again if it started it). It takes up to about ten minutes and loads the model, so run it
when you can spare the memory.

`IDLE_AGENT_REAL_HARNESS_LOG=/path/to/harness-1.jsonl python3 -m unittest tests.test_execution_stream`
additionally checks the stream parser against a log captured from a real run (any
`journal/tasks/<id>/harness-N.jsonl`).

### The app

```sh
cd screensaver
./build.sh                                   # needs only swiftc
./try.sh                                     # runs it for 15 s against a sample status in a temp folder
build.noindex/IdleAgent.app/Contents/MacOS/IdleAgent --demo
```

See [screensaver/README.md](screensaver/README.md).

## Trying changes without installing

```sh
python3 -m idle_agent.cli --help
IDLE_AGENT_CONFIG=/tmp/test-config.json IDLE_AGENT_DB=/tmp/test-queue.sqlite \
    python3 -m idle_agent.cli list --all
```

`IDLE_AGENT_CONFIG` selects another configuration file (give it its own `data_dir` and `work_dir`)
and `IDLE_AGENT_DB` a throw-away queue. Do not run `idle-agent run` by hand while the installed
LaunchAgent is loaded: two main loops would share the queue.

## Layout

```
idle_agent/
  cli.py  wiring.py          the command; wiring of the real pieces
  api/  actions.py           `idle-agent api`, the JSON interface of the app; the cancel and review rules it shares with the CLI
  agent.py                   main loop
  guard.py  presence.py      the decision; the sensors
  server.py  leftovers.py    model server lifecycle; cleanup after a crash
  queue/                     base.py (interface), local.py (SQLite), notion.py (client + mirror)
  execution/                 run_task.py, workcopy.py, sandbox.py, harness.py, stream.py, toolwatch.py, resume.py, kv.py, processes.py
  runner/                    openhands_runner.py (runs in the SDK's environment), requirements.txt
  tasks/                     one module per task type, plus inventory.py and words.py
  freeze/                    freezing the user's apps while the model works
  proactive.py  sources.py   tasks the agent gives itself; the folders they come from
  lessons.py                 the agent's own memory
  journal.py  report.py  status.py  doctor.py  config.py  model.py  timeutil.py
  atomic.py  launchd.py  lock.py   atomic file writes; launchctl; the run-task lock
sandbox/harness.sb.tmpl      sandbox-exec profile template
launchd/                     LaunchAgent templates
screensaver/                 the menu bar app (Swift)
tests/                       unittest suite, fake harness, fake model server, manual end-to-end script
docs/                        documentation
config.example.json          every configuration key with its default
install.sh                   installer / uninstaller
```

## Adding a task type

1. Add the value to `TaskType` in `idle_agent/model.py`.
2. Write `idle_agent/tasks/<name>.py`: a `TaskHandler` subclass with `prompt()`, a **deterministic**
   `check()`, the final state, and optionally `problems()` for tasks that cannot even
   start. End the module with `register(...)`, and add the module to `_MODULES` in
   `idle_agent/tasks/base.py`.
3. The check must not ask a model anything, and must fail when it cannot verify ("no snapshot" is a
   failure, never a pass). If it executes anything the model wrote, do it with `sandbox.run`.
4. Add tests that drive it through the fake harness, including a result that must be rejected.
5. Document it in [docs/usage.md](docs/usage.md) and in the table of
   [docs/design.md](docs/design.md), and add the select option to your Notion database if you use
   one (`idle-agent doctor` will tell you it is missing).

## License

Contributions are accepted under the [MIT license](LICENSE) of the project.
