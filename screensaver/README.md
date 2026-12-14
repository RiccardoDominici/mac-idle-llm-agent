# Idle Agent — the app: one window, the menu bar and the screen saver

Native macOS app (Swift + AppKit, no dependencies). Its window manages everything: the queue, the
model, the schedule, Notion, the freezing of apps, the lessons and the journal. For all of that it
talks to the agent only through its JSON interface, `idle-agent api …` (one JSON object in, one
out). The menu bar and the screen saver read `status.json` written by the agent in the data
directory and create or remove control files there, and the app keeps the list of apps that must
never be paused (`freeze-never.json`). It talks to nothing else.
The shared contract (status keys, control files, phases, colours, and the JSON API) is in
`docs/contract.md` at the repository root.

## What it does

- **Menu bar**: a crescent moon, with a small dot while the agent is busy — blue (starting or
  stopping), green (working) — and a menu with a status line,
  **Start now** (checkmark while `START_NOW` exists; removes `STOP_NOW`), **Stop now** (creates `STOP_NOW`,
  removes `START_NOW`), **Don't start tonight** (checkmark; creates or removes `DONT_START`),
  **New Task…** (⌘N — opens the window on Queue and starts the guided set-up described below),
  **Open queue** (opens the `queue_url` from the status file; hidden when it is empty),
  **Apps that are never frozen…** (opens the window on Freezing), **Open Idle Agent…** (⌘, — opens
  the window described below), and **Quit**. While the agent
  has paused some apps, a grey line under the status says "N apps frozen while the agent works".
- **The window** ("Idle Agent"): opened from the menu, or by launching the app again from Finder or
  Spotlight. A sidebar with eight sections; it follows light and dark mode. Nothing is polled while
  the window is closed.
  - **Overview**: the phase with its coloured dot, the current task, speed, free memory, swap and the
    session's counts, refreshed every 2 s; **Start Now**, **Stop Now**, **Don't start tonight** (the
    same control files as the menu, written by the same code); a link
    to the queue in Notion; and an "agent is not running" notice with **Restart Agent**.
  - **Queue**: the tasks (state, type, title, priority, modified), a filter (Active / Needs Review /
    All), and below the list the selected task: instructions, outcome, a preview of the result file,
    **Open Result File**, **Reveal in Finder**, **Open in Notion**. **New Task…** (also ⌘N and in the
    menu bar) sets a task up step by step, see below.
    **Cancel Task** for a queued task; **Accept…** / **Reject…** with an optional note for a task that
    needs review ("N lessons created" after accepting a self-improvement task). Refreshed every 4 s.
  - **Model**, **Schedule & Limits**, **Notion**: forms generated from the fields the agent describes
    (`api config`), so a key added to the agent appears without changing the app. One kind of row per
    type: switch, pop-up, number (checked against the field's minimum and maximum), text, path with
    **Choose…**, list and command (one item per row, + − and, for the command, ↑ ↓), key → value table,
    and a small sub-form for `model.sampling`. A key that is not in the configuration file shows its
    default as a placeholder; **Reset** removes the key so that the default applies again. The less
    used keys are folded under **Advanced**. **Apply** sends only what changed; a refusal is shown next
    to its field; when the change needs it the form offers **Restart Agent Now** (and asks before
    interrupting a running task). Sections of the configuration that no pane claims (today "General")
    are shown in Schedule & Limits.
  - **Notion** also has **Replace Token…** (a secure field; the current token is never read or shown)
    and **Test Connection** (database title, missing columns). The test runs only when asked.
  - **Freezing**: the `freeze_apps` switch (saved at once), and three tabs: **Never Freeze** (below),
    **Would Be Frozen Now** (what `api freeze-plan` would pause and what it would leave running, and
    why; **Thaw Everything Now**), **More Settings** (the other freeze keys).
  - **Lessons**: type, text, date, how many tasks passed before and after, the verdict; **Remove…**.
  - **Journal**: the last 200 events, newest first; select one to see all of it. Refreshed every 5 s.
- **New Task…**: a guided sheet that asks for everything a task needs, one page at a time. **Next** stays
  off until the page is complete and the line beside it says what is missing; **Back** returns to any
  page with what was entered; Return is Next (⌘Return in the instructions, where Return is a new line),
  Esc is Cancel. What each kind of task needs comes from the agent (`api types`), so the sheet asks for
  what `api add` would otherwise refuse.
  1. **Kind**: one card per kind of task you may add, with its name, what it does, what you get (a file
     or a git branch) and whether you will have to review it. One must be picked.
  2. **Folder**, for the kinds that use one: type the path, **Choose…** or drop it on the sheet. It must
     exist; for the kinds that work on a branch it must be inside a git repository; notes may be one
     Markdown file. Where the folder is optional (`generic`) you say outright whether the task starts
     from an empty folder or from a copy of a project, and only the second asks for a folder. The page
     is left out for a kind that uses no folder (`research`).
  3. **Instructions**: what to write is explained for the kind chosen, with an example shown while the
     field is empty (**Start From the Example** copies it in). Required, at least three words, for the
     kinds that cannot start without them; for `generic` a tip reminds you to say how the result must
     be tested.
  4. **Title and priority**: the title is suggested from the instructions or from the kind and the
     folder's name, and stays yours once you change it; each priority says what it means.
  5. **Summary**: everything that will be sent, each line with **Edit**, and **Add Task**. If the agent
     refuses the task, its reason is shown there with a button to the page at fault.
- **Never Freeze** (a tab of Freezing): while the agent works it pauses the other apps to free memory
  and resumes them afterwards; the apps listed here are never paused.
  - **Your apps**: icon, name and bundle id. **+** opens a sheet with the apps open right now (search,
    multiple selection, **Add**; double-click adds too) and a **Choose from Applications…** button for
    apps that are not running. **−** or the Delete key removes the selected ones, without asking.
  - **Always protected (built in / configuration)**: a read-only, greyed list of what the agent never
    pauses anyway (`freeze.builtin_never` and `freeze.config_never` in the status file); hidden when the
    agent reports none.
  - A note says so when app freezing is off in the configuration (`freeze_apps`); the list can be
    edited all the same, also while the agent is working.
  - Every change is saved at once to `<data dir>/freeze-never.json` (a short "Saved" appears), written
    atomically: `{"apps": [{"name": "Spotify", "bundle_id": "com.spotify.client", "path": "/Applications/Spotify.app"}]}`.
    Only this app writes the file; the agent only reads it. Duplicates are recognised by bundle id, else
    by path, else by name. The file is created the first time the list changes, never at launch.
- **Screen saver**: when the phase is `working` or `starting` and you have not touched the mouse or
  keyboard for at least 60 s, it covers all screens with "Idle agent at work", the current task,
  session counts (done and failed), memory, speed (tokens per second of the running task; "—" until the first message of a task ends),
  and the agent's message. The text drifts slowly and
  a dot pulses (anti burn-in).
- **When you return** (mouse or keyboard): for 4 s it shows "Stopping the agent and freeing memory…",
  creates `STOP_NOW`, and disappears. It reappears only after another 60 s of inactivity.
  If the status has `manual: true` (started with **Start now**), it disappears without creating
  `STOP_NOW`, and the agent keeps running. If the agent finishes or stops on its own, the screen saver
  disappears silently, without creating `STOP_NOW`.

No permissions are needed (neither Accessibility nor Input Monitoring): the user's return is detected from
the system's idle time, checked every 0.5 s while the screen saver is visible.

## Building

The icon (`icon/AppIcon.icns`) is drawn by `icon/make_icon.swift`: `swift icon/make_icon.swift icon.png`, then
`iconutil` on an iconset of its sizes, only when the design changes. `build.sh` copies it into the app.

Only the command-line toolchain (`swiftc`) is needed, no Xcode:

```sh
./build.sh          # builds build.noindex/IdleAgent.app (ad hoc signed)
```

## Languages

The app is in English, Italian, Spanish and German. It follows the Mac's language (System Settings ›
General › Language & Region, where it can also be set per app); **Language** at the bottom of Overview
overrides it for this app only and applies after **Relaunch Idle Agent**. To see a language once without
changing anything, pass it on the command line: `…/IdleAgent -AppleLanguages '(it)' --preview-wizard DIR`.
The selftests always run in English. The journal, the agent's messages, task titles and everything
written in Notion stay in the language they were written in.

How the texts work:

- Every on-screen text goes through `L("English text")` (`Sources/Localization.swift`); the English text
  is the key, so English needs no table. Texts with values are format strings with positional
  placeholders: `L("Step %1$ld of %2$ld", n, total)` (`%ld` Int, `%@` String, `%.1f` Double). Never
  translate a string the code compares, sends to the agent or matches against what the agent writes.
- Texts that come from the agent (task types from `api types`, settings labels and help from
  `api config`) are looked up under ids such as `type.generic.label`, `config.model.thinking.doc` or
  `section.Model`, and shown in English when the id is missing.
- `Resources/<lang>.lproj/Localizable.strings` hold the translations. `build.sh` runs `l10n_check.py`
  first: a text without a translation in some language, or a translation whose placeholders differ,
  stops the build.

To add a language, or translate texts that changed:

```sh
python3 l10n_check.py --keys > ui-keys.json          # every L() text
python3 l10n/agent_texts.py > agent-texts.json       # the agent's texts (needs idle-agent installed)
# translate both into {key: translation} JSON files, then:
python3 l10n/write_strings.py fr ui.fr.json agent-texts.fr.json
./build.sh                                           # checks and lists the language in Info.plist
```

## Running

```sh
open build.noindex/IdleAgent.app                                 # normal use
build.noindex/IdleAgent.app/Contents/MacOS/IdleAgent --demo      # fake status, writes nothing
./try.sh                                                         # sample status in a temporary folder, 15 s
```

Running the binary from a terminal shows the transitions on stderr, prefixed with `[idle-agent]`:
`overlay shown`, `input detected`, `created STOP_NOW`, `overlay closed`.

To see the screen saver with `--demo` or `try.sh`, you have to stay still. `try.sh` uses a 5 s threshold
(`INACTIVITY=3 DURATION=40 ./try.sh` to change it); with `--demo`, use
`IDLE_AGENT_INACTIVITY_S=5 …/IdleAgent --demo`.

### Options

| Setting | Default | Meaning |
|---|---|---|
| `IDLE_AGENT_DATA_DIR` | `~/.local/share/mac-idle-llm-agent` | Data directory: holds `status.json`, the control files `STOP_NOW`, `DONT_START`, `START_NOW`, and `freeze-never.json` |
| `IDLE_AGENT_INACTIVITY_S` | `60` | Seconds of inactivity before the screen is covered (minimum 1) |
| `IDLE_AGENT_CLI` | `~/.local/bin/idle-agent` | The agent's command, run as `<command> api …` by the window |
| `IDLE_AGENT_EXPIRY_S` | `180` | A status not updated for more than this many seconds counts as "agent not running"; `0` disables the check |
| `--demo` | | Fake status in phase `working`; no file is created or removed (the never-freeze list lives in memory) |
| `--demo-api` | | The window gets canned answers instead of running the agent's command (sample tasks, configuration, lessons; changes last until the app quits). Implies `--demo`; the screen saver stays off |
| `--open SECTION` | | Opens the window at launch on `overview`, `queue`, `model`, `schedule`, `notion`, `freezing`, `lessons` or `journal` |
| `--ui-state A,B=C` | | With `--open`: states reached without clicking, for screenshots. `task=ID`, `filter=active\|review\|all`, `new-task`, `type=NAME` (Queue); `advanced`, `bottom`, `edited` (forms; `validation` and `apply` also press Apply, and only with `--demo-api` or `IDLE_AGENT_UI_WRITES=1`); `test`, `token-sheet` (Notion); `tab=never\|plan\|settings`, `picker` (Freezing: the "add" sheet of Never Freeze); `not-running` (with `--demo-api`: the agent is not running) |
| `--selftest-api SCRIPT` | | Tests the API client against a stand-in command (`fake-api.sh`): stdin, refusals, an agent too old, garbage, a hung command, a large answer; exits 0 or 1 |
| `--snapshot FILE.png` | | Renders the screen saver to a 1440×900 PNG (2880×1800 on Retina) and exits. Uses the demo status, or the data directory's status if `IDLE_AGENT_DATA_DIR` is set |
| `--farewell` | | With `--snapshot`: renders the farewell message instead |
| `--selftest-wizard` | | Walks the New Task wizard on the demo answers, through the methods its buttons call: every page stops an incomplete task, the folder checks run on real temporary folders, Add Task sends all five fields; exits 0 or 1. Shows no window |
| `--preview-wizard DIR` | | Writes every page of the New Task wizard to `DIR` as PNG files, light and dark, in the states worth looking at (nothing picked, a wrong folder, the agent's refusal), plus the Queue with its New Task… button. Shows no window |
| `--selftest-never-freeze DIR` | | Tests the never-freeze list in `DIR` (add, duplicates, remove, reload, shape of the JSON, atomic write) and exits 0 or 1 |
| `--appearance dark\|light` | | Forces the appearance of this app only |

`open` does not pass environment variables: to use them, run the binary directly, or use
`open --env IDLE_AGENT_DATA_DIR=/path/to/data build.noindex/IdleAgent.app`.

## Starting at login

The project's install script (`install.sh` at the repository root) runs `build.sh`, copies the app to
`/Applications/` (`~/Applications/` when `/Applications` is not writable), and loads the LaunchAgents that start it at login.

To do it by hand:

1. Copy the app to a stable location: `cp -R build.noindex/IdleAgent.app /Applications/`
2. System Settings → General → Login Items & Extensions → "Open at Login" → **+** → choose
   `/Applications/IdleAgent.app`.

Alternatively, from the terminal:

```sh
osascript -e 'tell application "System Events" to make login item at end with properties {path:"/Applications/IdleAgent.app", hidden:true}'
```

After every rebuild, copy the app again and restart it (Quit from the menu, then `open`).

## Structure

| File | Responsibility |
|---|---|
| `Sources/Status.swift` | Phases, status model (with the `freeze` key) and tolerant JSON reading, ISO-8601 dates |
| `Sources/StatusSource.swift` | Status source: real file (with expiry) or demo |
| `Sources/ControlFiles.swift` | Control files `STOP_NOW`, `DONT_START`, `START_NOW`: the one writer, for the menu, the Overview and the screen saver |
| `Sources/NeverFreezeStore.swift` | `freeze-never.json`: entries, duplicates, atomic write |
| `Sources/NeverFreezeSelfTest.swift` | `--selftest-never-freeze` |
| `Sources/NeverFreezePane.swift` | The Never Freeze pane and the user's list |
| `Sources/RunningAppsPicker.swift` | Sheet with the open apps: search, multiple selection |
| `Sources/ProtectedAppsList.swift` | Read-only list of the apps protected by the agent itself |
| `Sources/AppEntries.swift` | Entries from running apps and `.app` bundles, icons, the open panel |
| `Sources/AppTable.swift` | Table, cell and placeholder shared by the app lists |
| `Sources/ApiClient.swift` | `idle-agent api …` off the main thread: timeout, failures told apart; the backend protocol |
| `Sources/DemoApiBackend.swift`, `DemoApiData.swift` | `--demo-api`: canned answers, as the JSON text the command would print |
| `Sources/ApiSelfTest.swift`, `fake-api.sh` | `--selftest-api` and its stand-in command |
| `Sources/JSONSupport.swift` | The one reader and writer of JSON objects (files and API), tolerant readers of their keys, dotted keys, short dates |
| `Sources/MainWindow.swift` | The window, the sidebar, switching sections |
| `Sources/Section.swift` | Section list, what sections share, base class with error bar and refresh timer |
| `Sources/UIKit.swift` | Building blocks: stacks, tables, badge, dot, message bar, the main-run-loop timer |
| `Sources/OverviewSection.swift` | Overview |
| `Sources/QueueSection.swift`, `TaskDetailView.swift` | Queue: list and filter, the selected task and its actions |
| `Sources/NewTaskWizard.swift`, `NewTaskWizardChrome.swift` | The New Task wizard: moving between pages, loading the kinds, adding the task; the frame every page shares (step count, heading, hint, Cancel / Back / Next) |
| `Sources/TaskTypeInfo.swift`, `NewTaskDraft.swift`, `NewTaskValidation.swift` | The wizard without views: a kind of task as `api types` describes it, what has been entered so far (with the suggested title and the input of `api add`), and what each page still misses |
| `Sources/NewTaskTypeStep.swift`, `NewTaskFolderStep.swift`, `NewTaskInstructionsStep.swift`, `NewTaskDetailsStep.swift`, `NewTaskReviewStep.swift` | One page of the wizard each |
| `Sources/TaskTypeCard.swift`, `FolderDropZone.swift`, `PlaceholderTextView.swift` | The pages' own controls: the card of a kind, the box a folder is dropped on, a text view with a placeholder |
| `Sources/NewTaskText.swift` | The wizard's texts |
| `Sources/NewTaskWizardSelfTest.swift`, `NewTaskWizardPreview.swift` | `--selftest-wizard`, `--preview-wizard` |
| `Sources/ConfigForm.swift` | Form generated from `fields`: grouping, Advanced, Apply, validation errors, restart; the section made of one form |
| `Sources/FieldRow.swift`, `FieldRowsComposite.swift` | One row per field type: switch, pop-up, number, text, path; list, command, mapping, object |
| `Sources/EditableTable.swift` | Editable rows with + − ↑ ↓, behind list, command and mapping |
| `Sources/NotionSection.swift` | Notion: token, connection test, its form |
| `Sources/FreezingSection.swift` | Freezing: switch, tabs, "would be frozen now", thaw |
| `Sources/LessonsSection.swift`, `JournalSection.swift` | Lessons, Journal |
| `Sources/AgentRestart.swift` | Restart, asking before interrupting a running task |
| `Sources/MainMenu.swift` | Invisible main menu that gives the windows ⌘W, ⌘V, ⌘A |
| `Sources/Environment.swift` | Arguments and environment variables, idle time, log |
| `Sources/Strings.swift` | Texts shared between the screen saver and the menu |
| `Sources/Localization.swift` | `L()` and the lookup of the agent's texts; English when a translation is missing |
| `Sources/LanguageSetting.swift` | The app's language (the Mac's or a pick), the Overview picker, the relaunch |
| `Resources/*.lproj`, `l10n_check.py`, `l10n/` | Translations, the build check, the export and merge scripts |
| `Sources/ScreenSaverView.swift` | Drawing of the screen saver |
| `Sources/ScreenSaverController.swift` | States hidden → visible → farewell, windows, input detection |
| `Sources/MenuBar.swift` | Menu bar icon and menu |
| `Sources/AppDelegate.swift` | 2 s timer that connects everything |
| `Sources/Preview.swift` | Rendering a view to a PNG without showing it: `--snapshot`, and the pages of `--preview-wizard` |
| `Sources/main.swift` | Entry point |

## Known limits

- During the 4 s farewell message the screen stays covered; the input that dismisses the screen saver is
  consumed (the click does not reach the window below).
- Without Accessibility permission, key presses in other apps do not arrive as events: they are still
  detected through idle time, with a maximum delay of 0.5 s.
- It does not prevent the display from turning off, and does not replace the macOS screen lock: if the
  display turns off or locks, the screen saver is not visible.
- If the agent dies leaving `phase: working` in the file and `IDLE_AGENT_EXPIRY_S` is `0`, the screen saver
  keeps appearing. With the default of 180 s, a status that stops being updated is treated as idle.
- The never-freeze list stores the app's file name ("Terminal"), not its localized name, because that
  is what the agent compares; the open panel starts in `/Applications` but lets you pick an `.app` anywhere.
- There is no single-instance check: two copies started by running the binary twice show two dots
  (opening the app from Finder while it runs only brings up its window).
- The window needs the agent's command (`IDLE_AGENT_CLI`): without it every section says so and
  nothing else works; the menu bar and the screen saver keep working from `status.json`.
- A list field does not say whether it holds paths: every list offers both typing and **Choose…**.
- A form with unsaved edits is not refreshed: a change made meanwhile in the file shows after Apply or Revert.
- The New Task wizard checks that a folder is inside a git repository, not that the repository has a
  commit or no merge in progress: the agent finds that out when the task's turn comes.
- Ad hoc signed, not notarized: fine on the Mac that built it, not for distribution.
