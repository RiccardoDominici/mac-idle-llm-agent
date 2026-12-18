# Setup

A complete walk-through from a clean Mac to a first night of work. Allow half an hour plus the time
to download a model.

Contents: [1. Tools](#1-command-line-tools-and-python) ·
[2. llama.cpp](#2-llamacpp) · [3. A model](#3-choose-and-download-a-model) ·
[4. The server command](#4-write-and-test-the-server-command) · [5. The harness](#5-the-harness-openhands-sdk) ·
[6. Install the agent](#6-clone-and-install) · [7. Configure](#7-edit-the-configuration) ·
[8. Doctor](#8-run-the-doctor) · [9. Power settings](#9-power-settings) ·
[10. Notion queue (optional)](#10-optional-the-queue-in-notion) ·
[11. Report to Notion (optional)](#11-optional-the-morning-report-in-notion) ·
[12. First task](#12-first-task) · [13. Rehearsal](#13-rehearsal-with-start-now)

## What you need

| | |
|---|---|
| Mac | Apple Silicon, macOS 13 (Ventura) or newer |
| RAM | 16 GB is the practical minimum; more RAM means a better model |
| Python | 3.10 or newer for the agent (standard library only, nothing to `pip install`); 3.12 or newer for the harness, see [step 5](#5-the-harness-openhands-sdk) |
| Disk | about 530 MB for the harness's private environment, plus the model |
| llama.cpp | `llama-server` |
| A model | one GGUF file that supports tool calling |
| Xcode Command Line Tools | `swiftc` to build the menu bar app, and `git` |

## 1. Command line tools and Python

```sh
xcode-select --install          # git and swiftc; skip if already installed
```

If you do not have [Homebrew](https://brew.sh), install it, then:

```sh
brew install python
python3 --version               # must be 3.10 or newer
```

The harness needs Python 3.12 as well; step 5 explains how `install.sh` gets it.

The Python that ships with the Command Line Tools is 3.9 on some macOS versions, which is too old;
the Homebrew one is fine.

## 2. llama.cpp

The simple way:

```sh
brew install llama.cpp
which llama-server              # e.g. /opt/homebrew/bin/llama-server
```

Or build it from source, if you want the newest version or special build options:

```sh
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
cmake -B build
cmake --build build --config Release -j
ls build/bin/llama-server       # use this full path in the configuration
```

Metal (GPU) support is on by default on Apple Silicon.

## 3. Choose and download a model

You need **one GGUF file** of a chat model that supports **tool calling** (the agent works by
calling tools: read a file, write a file, run a command). Recent instruction-tuned coding or
general models published with a tool-calling chat template are suitable.

**The model must fit your memory.** Rules of thumb:

- the size of the GGUF file is roughly the memory the weights need; add a few GB for the context;
- ideally file size + context stays below your RAM minus what macOS and your open apps use. On a
  16 GB Mac that means a file of roughly 8–10 GB for comfortable speed;
- a file larger than the free RAM can still run (llama.cpp maps it from disk), but slowly and with
  heavy swap. As an example, a ~35B mixture-of-experts model quantised very aggressively, with a
  64K context on a 16 GB M1, writes about 9–11 tokens per second. That is usable for night work and
  for nothing else;
- prefer a smaller quantisation of a better model over a large quantisation of a weak one, but
  below about 3 bits per weight quality falls quickly.

Download it into a folder of your choice, for example `~/models`:

```sh
mkdir -p ~/models

# with the Hugging Face CLI
pip3 install -U "huggingface_hub[cli]"
huggingface-cli download <org>/<repo>-GGUF <file>.gguf --local-dir ~/models

# or with curl
curl -L -o ~/models/<file>.gguf \
  "https://huggingface.co/<org>/<repo>-GGUF/resolve/main/<file>.gguf"
```

Replace `<org>`, `<repo>` and `<file>` with the model you chose.

## 4. Write and test the server command

The agent starts and stops the model server itself. You tell it how with `model.server_cmd`: the
full command line as a JSON list, one argument per element. First get it working by hand:

```sh
llama-server -m ~/models/<file>.gguf -c 65536 --port 8099 -ngl 99 -fa on -np 1 -cram 0 --jinja
```

| Flag | Meaning |
|---|---|
| `-m FILE` | the GGUF file |
| `-c 65536` | context size in tokens. It **must equal** `model.context_window` in the agent's configuration (default 65536) |
| `--port 8099` | must be the port of `model.server_url` (default `http://127.0.0.1:8099`). The sandbox lets the model's tools reach this localhost port and no other |
| `-ngl 99` | layers to run on the GPU; a number larger than the model's layer count means "all". Lower it if the model does not fit in memory |
| `-fa on` | flash attention: faster and lighter on memory. Older llama.cpp builds take `-fa` without a value |
| `-np 1` | one server slot. The agent sends one request at a time, and with more slots some llama.cpp versions divide the context between them |
| `-cram 0` | no host-memory prompt cache. The default (8192 MiB) lets llama-server keep copies of past prompts in RAM; on a 16 GB Mac that made swap grow by 1.5–2 GB within minutes and slowed both reading and writing, while with `-cram 0` swap stayed flat. The cache only helps when several conversations alternate; the agent runs one at a time. Older builds do not have the flag: drop it there |
| `--jinja` | use the chat template embedded in the model, which is what makes tool calling work. Newer builds enable it by default; passing it is harmless |

The agent adds one more flag by itself when it starts a `llama-server`, `--slot-save-path <data_dir>/kv`,
for the KV checkpoints that make a resumed task start quickly
([configuration.md](configuration.md#kv-checkpoints)); you do not need to write it.

Run `llama-server --help` to see what your build accepts. A smaller context (`-c 32768`) saves
memory; see [configuration.md](configuration.md#compaction) for what to adjust in that case.

With the server running, test it from a second terminal:

```sh
curl http://127.0.0.1:8099/health
# {"status":"ok"}    (while loading it answers 503: wait and retry)

curl http://127.0.0.1:8099/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model": "local-model", "messages": [{"role": "user", "content": "Say hello in five words."}], "max_tokens": 64}'
```

The agent needs exactly these two things from the server: `GET /health` answering 200 and an
OpenAI-compatible API under `/v1`, with tool calling. Any other server that offers them will work
(llama.cpp is the path documented and tested here) and needs no extra configuration: the KV
checkpoints, a llama.cpp feature, are only switched on for an executable called `llama-server`. What is specific to
llama.cpp is listed in [performance.md](performance.md#other-model-servers), together with measured
speeds and the reasons behind the flags above.

Note how long the model takes to load and how fast it writes. Then **stop the server** (Ctrl+C).
This matters: the agent refuses to start while any other `llama-server` process is running.

## 5. The harness (OpenHands SDK)

The harness is the [OpenHands Software Agent SDK](https://docs.openhands.dev/sdk), pinned to one
version in `idle_agent/runner/requirements.txt`. You do not install it by hand: `install.sh` (step 6)
creates a private Python environment for it, `<data_dir>/openhands/venv`, which takes about 530 MB.
The SDK needs Python 3.12 or newer, so the environment is made:

- with [uv](https://docs.astral.sh/uv/) when it is installed; uv also downloads a Python 3.12 if none
  is there, or
- otherwise with a Python 3.12 (or newer) found on your `PATH`.

`install.sh` leaves the environment alone when the requirements have not changed since the last
install, so running it again is quick.

You do not need to configure the harness. On every run the agent writes the model settings into the
request it gives the harness, and the harness keeps its own files in `<data_dir>/openhands/home`. Your
own `~/.openhands`, if you use the SDK yourself, is neither read nor changed.

## 6. Clone and install

```sh
git clone <repository-url> mac-idle-llm-agent
cd mac-idle-llm-agent
./install.sh
```

Keep the clone where it is: the installed command runs the code from this folder.

`install.sh` is re-runnable and does this, for the current user only (no `sudo`):

- writes the command `~/.local/bin/idle-agent`, a small wrapper that runs this checkout with the
  Python it found;
- creates the harness's environment, `<data_dir>/openhands/venv`, with the OpenHands SDK in it, unless
  the requirements have not changed since the last install (step 5);
- copies `config.example.json` to `~/.config/mac-idle-llm-agent/config.json`, **only if that file
  does not exist yet**;
- builds the menu bar app with `swiftc` and copies it to `/Applications/IdleAgent.app` (`~/Applications` if `/Applications` is not writable, or the folder in `IDLE_AGENT_APP_DIR`), with its icon;
- installs and loads two LaunchAgents in `~/Library/LaunchAgents`:
  `io.github.mac-idle-llm-agent.agent` (the main loop, `idle-agent run`, kept alive) and
  `io.github.mac-idle-llm-agent.app` (the menu bar app, started at login).

Options:

| | |
|---|---|
| `./install.sh --remove` | unload the LaunchAgents, remove the command, the app and the plists. Configuration, queue and journal are kept |
| `PYTHON=/path/to/python3 ./install.sh` | choose the interpreter (3.10 or newer) |
| `IDLE_AGENT_SKIP_APP=1 ./install.sh` | install the command and the agent only, without the app |
| `IDLE_AGENT_APP=/path/to/IdleAgent.app ./install.sh` | install an already built app instead of building it |
| `IDLE_AGENT_SKIP_HARNESS=1 ./install.sh` | do not create the harness environment (on purpose; `doctor` then reports the SDK as missing) |

If `~/.local/bin` is not on your `PATH`, add it (`export PATH="$HOME/.local/bin:$PATH"` in
`~/.zshrc`) or call the command by its full path.

Installs made before the switch to the OpenHands SDK left `pi-agent/` and `pi-sessions/` in the data
directory; nothing reads them any more, so you can delete them.

Some values are fixed at install time: the path of the clone, the Python interpreter, the data
directory, and the harness environment in `<data_dir>/openhands/venv`. **Run `./install.sh` again**
after you move the clone, change `data_dir`, or reinstall Python somewhere else.

Right after installation the agent is already running, but it does nothing: `model.server_cmd` is
empty, so the model cannot start.

## 7. Edit the configuration

Open `~/.config/mac-idle-llm-agent/config.json`. The only key you must set is `model.server_cmd`:
the command you tested in step 4, as a list.

```json
{
  "model": {
    "server_cmd": ["/opt/homebrew/bin/llama-server",
                   "-m", "/absolute/path/to/models/model.gguf",
                   "-c", "65536", "--port", "8099",
                   "-ngl", "99", "-fa", "on", "-np", "1", "-cram", "0", "--jinja"],
    "server_url": "http://127.0.0.1:8099",
    "context_window": 65536
  }
}
```

- **Give the executable by full path** unless it is in `/opt/homebrew/bin`, `/usr/local/bin` or a
  system folder: the LaunchAgent has its own short `PATH`. The command is executed directly, without
  a shell; a leading `~` and `$HOME` in an element are expanded (`"~/models/<file>.gguf"` works),
  quotes and wildcards are not.
- Every element is a string, numbers included.
- `-c` must equal `context_window`, and `--port` must be the port in `server_url`.
- The file created by `install.sh` already lists every other key with its default; change what you
  need. Unknown keys are rejected, so a typo is reported instead of being ignored. All keys are
  explained in [configuration.md](configuration.md).

The agent reads the configuration when it starts. After editing it, restart the agent:

```sh
launchctl kickstart -k gui/$(id -u)/io.github.mac-idle-llm-agent.agent
```

## 8. Run the doctor

```sh
idle-agent doctor
```

It prints one line per check, `✓` or `✗`, and a `fix:` hint under each failed one:

```
✓ Python: 3.12.7
✓ configuration: ~/.config/mac-idle-llm-agent/config.json
✓ OpenHands SDK: 1.73.1
✓ sandbox-exec: /usr/bin/sandbox-exec
✓ model server command: /opt/homebrew/bin/llama-server
✓ model server port: 127.0.0.1:8099 is free
✓ compaction: starts at 45875 tokens of a 65536 window
✓ KV checkpoints: on (llama.cpp only): the agent adds --slot-save-path ~/.local/share/mac-idle-llm-agent/kv to the server command; saved at most every 300 s while a task runs, when the conversation grew by 8000 tokens, at most 8000 MB on disk
✓ Notion: not configured: local queue only
✓ menu bar app: /Applications/IdleAgent.app
✓ LaunchAgent io.github.mac-idle-llm-agent.agent: loaded
✓ LaunchAgent io.github.mac-idle-llm-agent.app: loaded

12 of 12 checks passed.
```

(Paths are printed in full on your Mac.) Repeat until everything is green. The doctor does not start
the model; that is tested in step 12. Each failure is explained in
[troubleshooting.md](troubleshooting.md).

Then see what the guard sees right now:

```sh
idle-agent sensors
```

It lists the sensor values and ends with `Could start now: yes` or `no — <reasons>`. While you are
typing, "user active" is the expected reason.

## 9. Power settings

The agent works only on AC power, and it can only decide to start if the Mac is awake. The lid
does not matter: with the lid closed it works as long as the Mac stays awake (clamshell mode with an
external display, or an app such as Amphetamine set to keep the Mac awake with the display closed). While the model is loaded the agent keeps the Mac awake by itself; the problem is the time
before that.

- **System Settings → Battery → Options → "Prevent automatic sleeping on power adapter when the
  display is off"**: turn it on. (On a desktop Mac: System Settings → Energy.) The display can still
  turn off and the screen can lock; neither stops the agent.
- Leave the Mac plugged in, with the lid open or closed as long as it stays awake.
- Low Power Mode on power adapter must be off, otherwise the guard refuses to start.

## 10. Optional: the queue in Notion

Without Notion everything works with the local queue; skip this section if that is enough.

With Notion, the queue is also a database you can open from anywhere: add a row to add a task, read
outcomes in the morning. Because a task is just a row, anything else that can write to Notion —
another AI agent through the Notion API or a Notion MCP server, a script, an automation — can give
the agent work and read the result back from the same row. The local queue stays the source of
truth, so a Notion outage only delays the copy.

1. **Create an integration.** Go to <https://www.notion.so/my-integrations>, create a new *internal*
   integration in your workspace, with the capabilities to read, update and insert content. Copy its
   token (it starts with `ntn_`).

2. **Save the token** in the token file, readable only by you:

   ```sh
   mkdir -p ~/.config/mac-idle-llm-agent
   pbpaste > ~/.config/mac-idle-llm-agent/notion_token      # with the token in the clipboard
   chmod 600 ~/.config/mac-idle-llm-agent/notion_token
   ```

3. **Share a page with the integration.** Choose (or create) the Notion page under which the queue
   will live. On that page: **•••** (top right) → **Connections** → add your integration. An
   integration can only see pages that were shared with it this way.

4. **Create the database:**

   ```sh
   idle-agent notion-setup --parent-page "https://www.notion.so/My-page-0123456789abcdef0123456789abcdef"
   ```

   `--parent-page` takes the page URL or its id (the 32 hexadecimal digits at the end of the URL).
   `--title` sets the database title (default "Idle agent queue"). The command prints something
   like:

   ```
   Created the database 'Idle agent queue': https://www.notion.so/…
   Put these in the "notion" section of your configuration:
     "database_id": "…",
     "data_source_id": "…"
   ```

5. **Paste the two ids** into the `notion` section of the configuration, restart the agent (the
   `launchctl kickstart` command of step 7) and run `idle-agent doctor`: the line must read
   `✓ Notion queue: reachable, schema matches the mapping`.

`data_source_id` is what turns the Notion queue on. `database_id` is only used for the **Open
task queue in Notion** item of the menu.

To add a task from Notion, create a row with **Title**, **Type** (one of the seven types),
**Instructions**, **Folder** where the type needs one, and **State** = `Queued`. Rows with an empty
Type, or an empty or unknown State, are skipped until you complete them; a row whose Type is not one
of the types ends as `Failed`, with an outcome that says so. The agent picks new rows up when it next looks for work, at
most once a minute.

### A database with other column names or another language

If you already have a database, or want the columns in your language, keep the agent's English
values and describe your names in `notion.mapping`. Anything you leave out keeps its English
default. An illustration with Italian names:

```json
{
  "notion": {
    "data_source_id": "…",
    "mapping": {
      "properties": {
        "title": "Titolo", "type": "Tipo", "instructions": "Istruzioni", "folder": "Cartella",
        "priority": "Priorità", "state": "Stato", "requested_by": "Richiesto da",
        "outcome": "Esito", "result": "Risultato", "duration_min": "Durata (min)",
        "attempts": "Tentativi", "proactive": "Proattivo", "local_id": "ID locale", "code": "Codice"
      },
      "states": {
        "Queued": "In attesa", "Running": "In corso", "Done": "Fatto", "Failed": "Fallito",
        "Needs review": "Da approvare", "Cancelled": "Annullato"
      },
      "types": {
        "research": "ricerca", "tests": "test", "docs": "documentazione",
        "memory": "memoria", "cleanup": "pulizia", "self_improvement": "automiglioramento",
        "generic": "generico"
      },
      "priorities": {"high": "Alta", "normal": "Normale", "low": "Bassa"}
    }
  }
}
```

The keys on the left are fixed; the values on the right are the names in your database. Set the
mapping **before** running `notion-setup` and the new database is created with those names. For an
existing database, `idle-agent doctor` lists every property or select option that is missing or of
the wrong type. The property types are listed in
[configuration.md](configuration.md#notion).

## 11. Optional: the morning report in Notion

The morning report is always saved on the Mac, under `<data_dir>/journal/tasks/reports/`. To also
receive it as a row of a Notion database (a board, an inbox, a task list):

1. share that database with the same integration (**•••** → **Connections**);
2. put the id of its data source in `report.notion_data_source_id` (in Notion: open the database,
   **•••** → **Manage data sources** → copy the data source id);
3. say in `report.mapping` which columns to fill. Only the title is required:

```json
{
  "report": {
    "notion_data_source_id": "…",
    "sender": "mac-idle-llm-agent",
    "mapping": {
      "title": "Name",
      "due": "Due",
      "sender": "From",
      "select": {"Kind": "Info"},
      "text": {"Notes": "Automatic report"}
    }
  }
}
```

`idle-agent doctor` then checks that the data source is reachable and that the named columns exist.
Details are in [configuration.md](configuration.md#report).

## 12. First task

Add a small cleanup task and run it by hand. It needs no network and changes nothing: the model
reads an inventory of the folder and writes suggestions. Any folder with a few files will do; the
project's own clone works:

```sh
idle-agent add "What can be tidied here" --type cleanup \
    --folder "$PWD" \
    --instructions "Report what looks old, duplicated or temporary."
# prints the task id, e.g. 3f9a1c2e

idle-agent list
idle-agent run-task 3f9a1c2e
```

`run-task` ignores the guard completely (presence, power, swap), starts the model, runs that one
task in the sandbox, runs the automatic check, stops the model, and prints:

```
State: Done
Outcome: 5 suggestions; inspected folder intact (148 files compared).
Result: ~/idle-agent-work/3f9a1c2e/work/CLEANUP.md
```

Read the result file. If the state is `Queued` ("Check failed … Will retry") or `Failed`, the
outcome says why; `idle-agent journal --task 3f9a1c2e` shows every step, and
[troubleshooting.md](troubleshooting.md) covers the usual causes.

While `run-task` is running you can keep using the Mac; your activity does not stop it. To stop it
early choose **Stop working** in the menu: the task goes back to the queue and will resume. The dot and
the screen saver show the manual run (green, with the task and the model's speed): while it lasts
the background agent stands aside. The rehearsal in the next step shows the unattended behaviour.

## 13. Rehearsal with "Start working now"

Now the full loop, without waiting for the night.

1. Add one or two more tasks (`idle-agent add …`).
2. Click the moon in the menu bar → **Start working now**. Within a minute the dot turns blue (the model is
   starting), then green (working), and the first line of the menu shows the task.
3. Stop touching the Mac for a minute: the screen saver covers the screen with the task in progress.
   Move the mouse: in "Start working now" mode it just disappears and the work goes on.
4. When the queue is empty the agent stops the model and the dot turns grey. To stop earlier, choose
   **Stop working**.
5. Look at what happened: `idle-agent journal`, `idle-agent list --all`.

From here on there is nothing to do: leave the Mac plugged in and awake, and the agent works
when you are away. Day-to-day use is described in [usage.md](usage.md).
