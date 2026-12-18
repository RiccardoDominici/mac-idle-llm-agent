"""One task from start to end: copy → prompt → the harness in the sandbox → automatic check → new state.

Outcomes (docs/design.md §4, §5):
- stopped from outside (user back, STOP_NOW): state QUEUED again, `attempts` unchanged, no check;
- the model generates too slowly (cfg.min_generation_tps: thrashing under memory pressure): the same,
  QUEUED again without counting an attempt, and `on_slow` tells the caller, who frees the model;
- any other ending (finished, time limit, loop, a tool call that could not be ended, the harness error)
  counts as one attempt and the check runs anyway: the check is deterministic, so a model that wrote a good result and then looped or ran
  out of time still passes; the abnormal ending is noted in `outcome`;
- check passed → DONE or NEEDS_REVIEW (per type); code types get exactly the files the check saw
  committed on the branch (if running the check changed the set of files, the task does not pass);
- check failed → QUEUED again while attempts < cfg.max_attempts, then FAILED with the reason;
  the retry starts on a fresh copy, except for the types with `continue_after_failed_check`
  (generic): there it continues in the same copy with a new session of the harness, whose prompt starts by
  saying why the previous attempt failed (CONTINUE_PROMPT);
- the task cannot start at all (unknown type, missing folder, merge in progress) → FAILED at once.
`duration_min` accumulates over the attempts.
"""
from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import Callable, Sequence

from idle_agent import lessons
from idle_agent.tasks.base import handler_for, tool_rules
from idle_agent.config import Config
from idle_agent.journal import Journal, folder as journal_folder
from idle_agent.execution import harness, kv, resume, sandbox
from idle_agent.execution.toolwatch import GIVE_UP_S
from idle_agent.execution.workcopy import WorkCopyError, prepare
from idle_agent.model import Task, State, now_iso

END_NOTES = {"time": "time limit exceeded", "loop": "stopped because it was looping", "error": "harness error",
             "tool": "stopped because a tool call never returned"}


def resume_limit(limit: float, spent: float) -> float:
    """Time left for this run of an attempt. A resumed run must first re-read (or restore) its
    conversation, so it always gets at least a third of the limit and never less than 5 minutes:
    an interrupted attempt that had almost used its time would otherwise fail at once, counting an
    attempt for an interruption it did not cause."""
    return max(limit - spent, min(limit, max(limit / 3, 300.0)))


def _close(c: Task, state: State, outcome: str, result: str | None = None) -> Task:
    c.state, c.outcome, c.modified = state, outcome[:1900], now_iso()
    if result is not None:
        c.result = result
    return c


RESUME_PROMPT = (
    "Work on this task was interrupted and is now resuming. Do not start over: look in the folder "
    "at what you have already done, then continue from where you left off and complete the task "
    "as asked at the beginning.")


CONTINUE_PROMPT = (
    "IMPORTANT: this is not the first attempt at this task. A previous attempt worked in this folder "
    "and ended without passing the automatic check because: {reason}\n"
    "The folder is not as the task below describes it at the start: it holds everything that attempt "
    "did. Do not start over and do not delete that work. First look at what is there, then continue "
    "from it and complete the task below. If the result file the task asks for at the end already "
    "exists, bring it up to date with the final state before you stop.\n\n")
REASON_MAX = 700


def _forget(cfg: Config, task_id: str) -> None:
    """The attempt is over (counted, or the task cannot run): no resume record, no KV checkpoint."""
    resume.remove(cfg.data_dir, task_id)
    kv.remove(cfg, task_id)


def _lessons(cfg: Config, c: Task, journal: Journal) -> str:
    """The lessons of this task's type, as a block to append to the prompt ("" when there are none).
    What went in and what the size cap left out is written in the journal. Lessons are a help: an
    unreadable lessons folder must never keep a task from running."""
    try:
        text, included, left_out = lessons.prompt_block(cfg, c.type.value)
    except Exception as e:
        journal.error("lessons_error", e, task=c.id)
        return ""
    if included or left_out:
        journal.write("lessons", task=c.id, type=c.type.value, included=[l.id for l in included],
                      left_out=[l.id for l in left_out], chars=len(text), max_chars=cfg.lessons_max_chars)
    return text


def _end_dict(es: harness.HarnessRun) -> dict:
    return {"end_reason": es.end_reason, "detail": es.detail, "steps": es.steps,
            "tok_in": es.tok_in, "tok_out": es.tok_out, "seconds": es.seconds, "log": str(es.log),
            "context": es.context, "compactions": es.compactions,
            "compactions_failed": es.compactions_failed}


def run_task(c: Task, cfg: Config, should_stop: Callable[[], bool] = lambda: False,
             harness_cmd: Sequence[str] | None = None, stop_interval: float = 2.0,
             progress: Callable[[float | None], None] | None = None,
             on_slow: Callable[[float], None] | None = None,
             tool_give_up_s: float = GIVE_UP_S) -> Task:
    """`on_slow`: called with the measured tokens/s when the harness was stopped because the model was too slow.
    `tool_give_up_s`: see harness.run_harness."""
    handler = handler_for(c.type)
    if handler is None:
        _forget(cfg, c.id)
        return _close(c, State.FAILED, f"Task type '{c.type.value}' is no longer supported." if c.type.value
                      else "The task has no type.")
    problem = handler.problems(c)
    if problem:
        _forget(cfg, c.id)
        return _close(c, State.FAILED, f"Cannot run: {problem}.")
    journal = Journal(journal_folder(cfg.data_dir))
    # an interrupted attempt continues on the same copy and the same session of the harness (docs/design.md §5-bis)
    rec = resume.read(cfg.data_dir, c.id)
    workcopy = rec.restore_workcopy() if rec else None
    if workcopy is None:
        try:
            workcopy = prepare(c, cfg, handler.on_code)
            handler.populate(c, cfg, workcopy)
        except WorkCopyError as e:
            _forget(cfg, c.id)
            return _close(c, State.FAILED, f"Cannot run: {e}.")
        kv.remove(cfg, c.id)              # a new attempt is a new conversation
        rec = resume.ResumeRecord.new(c.id, workcopy)
        resume.save(cfg.data_dir, rec)
    elif rec.pending:
        # the previous attempt failed its check: this one continues in its copy, with a new conversation
        rec.pending = False
        resume.save(cfg.data_dir, rec)
        journal.write("continuation", task=c.id, attempt=c.attempts + 1, work=str(workcopy.work),
                      session=rec.session, reason=rec.previous_failure)
    else:
        rec.interruptions += 1
        journal.write("resume", task=c.id, phase=rec.phase, seconds_already_spent=round(rec.seconds),
                      interruptions=rec.interruptions, work=str(workcopy.work), session=rec.session)
    try:
        workcopy.profile = sandbox.write_profile(
            workcopy.root / f"{workcopy.work.name}.sb",
            [workcopy.work, harness.home_dir(cfg), harness.sessions_dir(cfg, c.id)],
            extra_denied=[cfg.notion.token_file.parent, cfg.notion.token_file], model_port=cfg.model.port,
            readable=handler.readable(c))
    except ValueError as e:       # the task is about a path the model must not read: never opened, the task fails
        _forget(cfg, c.id)
        return _close(c, State.FAILED, f"Cannot run: {e}.")
    # no limit by default: a task may take the whole night; loops, slowness, the user and memory still stop it
    limit = cfg.task_limit_min * 60 if cfg.task_limit_min > 0 else math.inf
    if handler.loop_total:
        cfg = dataclasses.replace(cfg, loop_total=handler.loop_total)
    if rec.phase == "check":
        es = harness.HarnessRun(**{**rec.harness_end, "log": Path(rec.harness_end.get("log", "")),
                              "last_text": "", "seconds": 0.0})
    else:
        n = c.attempts + 1
        restored = 0
        if rec.interruptions and harness.session_exists(cfg, c.id, rec.session):
            prompt = RESUME_PROMPT
            journal.save_task_file(c.id, f"prompt-{n}-resume-{rec.interruptions}.txt", prompt)
            # the server is up (the caller started it): give it back the KV cache of this conversation,
            # so the harness's replay only has to process what came after the checkpoint
            restored = kv.restore(cfg, c.id, journal, should_stop, stop_interval=stop_interval)
        else:
            prompt = handler.prompt(c, workcopy.work, output_language=getattr(cfg, "output_language", "English"))
            if rec.previous_failure:
                prompt = CONTINUE_PROMPT.format(reason=rec.previous_failure) + prompt
            prompt += tool_rules(cfg.tool_call_max_min) + _lessons(cfg, c, journal)
            journal.save_task_file(c.id, f"prompt-{n}.txt", prompt)
        # the model is about to work, and then has stopped: the hooks of a type that watches something
        # the model must not touch (memory: its notes) see exactly when it could have (tasks/base.py)
        handler.before_run(c, workcopy.work)
        try:
            es = harness.run_harness(c.id, prompt, workcopy.work, cfg, workcopy.profile,
                           limit_s=resume_limit(limit, rec.seconds), should_stop=should_stop,
                           harness_cmd=harness_cmd, stop_interval=stop_interval, session=rec.session, progress=progress,
                           env_extra=handler.environment(workcopy.work),
                           checkpoint=kv.Checkpointer(cfg, c.id, journal, saved_tokens=restored),
                           on_event=lambda name, **fields: journal.write(name, task=c.id, **fields),
                           tool_give_up_s=tool_give_up_s)
        finally:
            handler.after_run(c, workcopy.work)
        rec.seconds += es.seconds
        c.duration_min = round(c.duration_min + es.seconds / 60, 2)
        if es.compactions or es.compactions_failed:
            journal.write("compaction", task=c.id, succeeded=es.compactions,
                          failed=es.compactions_failed, context=es.context)
        if es.end_reason == "slow":
            resume.save(cfg.data_dir, rec)
            journal.write("slow_generation", task=c.id, tokens_per_s=round(es.slow_tps or 0.0, 2),
                          window_s=cfg.slow_window_s, minimum=cfg.min_generation_tps)
            if on_slow is not None:
                on_slow(es.slow_tps or 0.0)
            return _close(c, State.QUEUED, "Model too slow (likely memory pressure): requeued, it will resume "
                           f"from where it stopped. Measured {es.detail}.")
        if es.end_reason == "stopped":
            resume.save(cfg.data_dir, rec)
            return _close(c, State.QUEUED, "Interrupted (you came back to the Mac, pressed Stop now, or memory ran short): "
                           "requeued, it will resume from where it stopped.")
        kv.remove(cfg, c.id)              # the harness will not run again in this attempt
        rec.phase, rec.harness_end = "check", {k: v for k, v in _end_dict(es).items() if k != "seconds"}
        rec.harness_end["seconds"] = round(rec.seconds, 1)
        resume.save(cfg.data_dir, rec)
    if should_stop():         # the check can take minutes (test run): do not start it if the user is back
        return _close(c, State.QUEUED, "Interrupted before the check (you came back to the Mac, pressed Stop now, or memory ran short): "
                       "requeued, next time only the check will run.")
    c.attempts += 1
    _forget(cfg, c.id)                    # the attempt is counted: a retry starts on a fresh copy (but see below)
    continued = " (continued in the workspace of the previous attempt)" if rec.previous_failure else ""
    note = ""
    if es.end_reason != "finished":
        note = f" [{END_NOTES[es.end_reason]}{': ' + es.detail if es.detail else ''}]"
    try:
        before = workcopy.file_status()
        ok, outcome = handler.check(c, workcopy.work, workcopy)
        after = workcopy.file_status()
    except Exception as e:      # a broken check must not take the night down
        ok, outcome = False, f"the automatic check raised an error: {e!r}"
    if ok and workcopy.git and after != before:
        # the check ran model-written code (the tests): whatever it changed was never checked
        differing = sorted(set(before.items()) ^ set(after.items()))
        ok, outcome = False, ("running the tests created or modified other files: "
                            + ", ".join(sorted({f for f, _ in differing})[:5]))
    if ok and workcopy.git:
        try:
            workcopy.commit(list(before), f"idle-agent: {c.title}\n\nTask {c.id} ({c.type.value}), "
                            f"written by the local model {cfg.model.model_id}. Review before merging.")
        except WorkCopyError as e:
            ok, outcome = False, f"check passed but the commit on the branch failed: {e}"
    journal.save_task_file(c.id, f"check-{c.attempts}.txt",
                         f"harness end reason: {es.end_reason} {es.detail or ''}\nsteps: {es.steps}  "
                           f"tokens: {es.tok_in}/{es.tok_out}  seconds: {es.seconds:.0f}\n"
                           f"check passed: {ok}\n{outcome}\n")
    journal.write("check", task=c.id, type=c.type.value, attempt=c.attempts, ok=ok, outcome=outcome,
                  harness_end=es.end_reason, steps=es.steps, tok_in=es.tok_in, tok_out=es.tok_out,
                  seconds=round(es.seconds), log=str(es.log), context=es.context,
                  compactions=es.compactions)
    if ok:
        return _close(c, handler.final_state_ok, outcome + note + continued,
                      workcopy.describe_result(handler.file_output))
    tail = f" Attempt {c.attempts} of {cfg.max_attempts}{continued}. Log: {es.log}"
    if c.attempts < cfg.max_attempts:
        how = "Will retry."
        if handler.continue_after_failed_check:
            # the next attempt finds this record: same copy, new session, told why this one failed
            resume.save(cfg.data_dir, rec.continuation((outcome + note)[:REASON_MAX]))
            how = "Will retry in the same workspace, continuing from what is there."
        return _close(c, State.QUEUED, f"Check failed: {outcome}{note}. {how}{tail}")
    return _close(c, State.FAILED, f"Check failed: {outcome}{note}.{tail}")
