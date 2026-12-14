"""Proactive tasks: schedules with injected dates, dedup, caps."""
import datetime as dt
import unittest
from pathlib import Path

from idle_agent import proactive
from idle_agent.queue.local import LocalQueue
from idle_agent.tasks.base import handler_for
from idle_agent.model import Task, State, TaskType
from idle_agent.timeutil import instant as _instant
from tests.execution_helpers import Base

WED_NIGHT = dt.datetime(2026, 12, 9, 23, 30)        # Wednesday night, naive local time like the agent's clock
SUN_NIGHT = dt.datetime(2026, 12, 13, 23, 30)       # Sunday night
class ProactiveBase(Base):
    def setUp(self):
        super().setUp()
        self.queue = LocalQueue(self.tmp / "queue.sqlite")

    def folder(self, name):
        p = self.tmp / name / "memory"
        p.mkdir(parents=True)
        (p / "MEMORY.md").write_text("- [a](a.md)\n")
        (p / "a.md").write_text("note\n")
        (p / "b.md").write_text("another note\n")
        return p

    def failure(self, now=WED_NIGHT):
        when = (now.astimezone(dt.timezone.utc) - dt.timedelta(days=1)).isoformat(timespec="seconds")
        c = Task("Failed cleanup", TaskType.CLEANUP, "", state=State.FAILED, attempts=2,
                    outcome="too short", created=when, modified=when)
        self.queue.upsert(c)
        return c

    def generate(self, now=WED_NIGHT, enqueue=True):
        new_items = proactive.generate(self.cfg, self.queue, now)
        if enqueue:
            for c in new_items:
                self.queue.add(c)
        return new_items


class TestNights(unittest.TestCase):
    def test_night_and_week(self):
        d = dt.datetime
        self.assertEqual(proactive.night_of(d(2026, 12, 9, 23, 0)), dt.date(2026, 12, 9))
        self.assertEqual(proactive.night_of(d(2026, 12, 10, 2, 0)), dt.date(2026, 12, 9))
        self.assertEqual(proactive.night_of(d(2026, 12, 10, 11, 59)), dt.date(2026, 12, 9))
        self.assertEqual(proactive.night_of(d(2026, 12, 10, 12, 0)), dt.date(2026, 12, 10))
        self.assertEqual(proactive.week_of(dt.date(2026, 12, 13)), "2026-W50")     # Sunday closes the week
        self.assertEqual(proactive.week_of(dt.date(2026, 12, 14)), "2026-W51")


class TestGenerate(ProactiveBase):
    def test_nothing_to_do_no_task(self):
        self.assertEqual(self.generate(), [])
        self.assertFalse((self.cfg.data_dir / "proactive").exists())

    def test_only_once_per_night(self):
        self.failure()
        self.assertEqual(len(self.generate(dt.datetime(2026, 12, 9, 23, 30))), 1)
        self.assertEqual(self.generate(dt.datetime(2026, 12, 9, 23, 31)), [])
        self.assertEqual(self.generate(dt.datetime(2026, 12, 10, 3, 0)), [])          # same night, after midnight
        c = next(c for c in self.queue.list_tasks() if c.proactive)
        c.state = State.CANCELLED                                                     # cancelled (or failed): still no repeat
        self.queue.update(c)
        self.assertEqual(self.generate(dt.datetime(2026, 12, 10, 5, 0)), [])

    def test_dedup_does_not_export_again(self):
        self.failure()
        (c,) = self.generate()
        Path(c.folder).write_text("placeholders")
        self.generate(WED_NIGHT + dt.timedelta(minutes=5))
        self.assertEqual(Path(c.folder).read_text(), "placeholders")

    def test_without_enqueueing_it_proposes_again(self):
        """generate only returns the tasks: dedup works on what is in the queue."""
        self.failure()
        self.assertEqual(len(self.generate(enqueue=False)), 1)
        self.assertEqual(len(self.generate(enqueue=False)), 1)

    def test_self_improvement_only_with_failures(self):
        self.assertEqual(self.generate(), [])
        f = self.failure()
        (c,) = self.generate()
        self.assertEqual((c.type, c.title, c.proactive), (TaskType.SELF_IMPROVEMENT, "Self-improvement, night 2026-12-09", True))
        self.assertIn(f"## Task `{f.id}`", Path(c.folder).read_text())
        self.assertEqual(handler_for(TaskType.SELF_IMPROVEMENT).problems(c), "")
        self.assertEqual(self.generate(WED_NIGHT + dt.timedelta(hours=3)), [])        # once per night
        (c2,) = self.generate(WED_NIGHT + dt.timedelta(days=1))                        # the next night again
        self.assertEqual(c2.title, "Self-improvement, night 2026-12-10")

    def drain(self, now=WED_NIGHT, limit=50):
        """What the agent does through a night: ask for the next task each time the queue is empty."""
        made = []
        while len(made) < limit:
            new_items = self.generate(now)
            if not new_items:
                break
            self.assertEqual(len(new_items), 1)                       # one at a time
            made += new_items
        return made

    def test_memory_one_per_source_per_week(self):
        a, b = self.folder("project-a"), self.folder("project-b")
        self.cfg.proactive_memory_dirs = [str(a), str(b), str(a), str(self.tmp / "does-not-exist")]
        new_items = self.drain()
        self.assertEqual([(c.type, c.folder) for c in new_items], [(TaskType.MEMORY, str(a)), (TaskType.MEMORY, str(b))])
        self.assertEqual(new_items[0].title, "Memory: project-a/memory, week 2026-W50")
        self.assertIn("fact check", new_items[0].instructions)
        self.assertEqual(handler_for(TaskType.MEMORY).problems(new_items[0]), "")
        self.assertEqual(self.drain(WED_NIGHT + dt.timedelta(days=1)), [])            # checked a day ago
        self.assertEqual(self.drain(WED_NIGHT + dt.timedelta(days=6, hours=23)), [])  # not a week yet
        self.assertEqual(len(self.drain(WED_NIGHT + dt.timedelta(days=7))), 2)        # a week later: due again

    def test_a_task_in_any_state_counts_as_checked(self):
        self.cfg.proactive_memory_dirs = [str(self.folder("project-a"))]
        (c,) = self.drain()
        c.state = State.CANCELLED
        self.queue.update(c)
        self.assertEqual(self.drain(WED_NIGHT + dt.timedelta(days=2)), [])

    def test_memory_sources_from_globs_and_single_files(self):
        a, b = self.folder("project-a"), self.folder("project-b")
        (self.tmp / "project-c" / "memory").mkdir(parents=True)                     # no notes: not a source
        one = self.tmp / "project-d" / "memory"
        one.mkdir(parents=True)
        (one / "MEMORY.md").write_text("index")
        (one / "only.md").write_text("a single note is not worth a task")
        agents = self.tmp / "project-a" / "AGENTS.md"
        agents.write_text("instructions")
        hidden = self.tmp / "project-b" / ".claude"
        hidden.mkdir()
        (hidden / "CLAUDE.md").write_text("instructions")
        (self.tmp / "project-b" / "node_modules" / "dep").mkdir(parents=True)
        (self.tmp / "project-b" / "node_modules" / "dep" / "AGENTS.md").write_text("not ours")
        self.cfg.proactive_memory_dirs = [f"{self.tmp}/*/memory", f"{self.tmp}/**/AGENTS.md",
                                          f"{self.tmp}/**/.claude/CLAUDE.md"]
        made = self.drain()
        self.assertEqual([c.folder for c in made], [str(a), str(b), str(agents), str(hidden / "CLAUDE.md")])
        self.assertEqual([c.title.split(",")[0] for c in made[2:]],
                         ["Memory: project-a/AGENTS.md", "Memory: project-b/.claude/CLAUDE.md"])
        for c in made:
            self.assertEqual(handler_for(TaskType.MEMORY).problems(c), "")

    def test_lessons_folder_is_a_memory_source_as_soon_as_it_has_a_lesson(self):
        self.assertEqual(self.drain(), [])
        d = self.cfg.data_dir / "lessons"
        d.mkdir(parents=True)
        (d / "ab12cd34-1.md").write_text("---\nid: ab12cd34-1\ntype: cleanup\n---\nName real paths only.\n")
        (c,) = self.drain()
        self.assertEqual((c.type, c.folder, c.title), (TaskType.MEMORY, str(d), "Memory: data_dir/lessons, week 2026-W50"))
        self.assertEqual(handler_for(TaskType.MEMORY).problems(c), "")
        self.cfg.proactive_memory_dirs = [str(d)]                                     # listed too: still once
        self.assertEqual(self.drain(WED_NIGHT + dt.timedelta(days=8))[1:], [])

    def test_without_the_config_field(self):
        self.assertFalse(hasattr(self.cfg, "proactive_memory_dirs") and self.cfg.proactive_memory_dirs)
        self.assertEqual(self.generate(SUN_NIGHT), [])

    def test_cleanup_any_night_once_a_week_and_globs(self):
        for name in ("one", "two"):
            (self.tmp / "code" / name).mkdir(parents=True)
        (self.tmp / "code" / "notes.txt").write_text("a file is not a folder to clean")
        (self.tmp / "code" / ".hidden").mkdir()
        self.cfg.proactive_cleanup_dirs = [f"{self.tmp}/code/*"]
        made = self.drain()                                                           # a Wednesday
        self.assertEqual([(c.type, c.folder, c.title) for c in made],
                         [(TaskType.CLEANUP, str(self.tmp / "code" / n), f"Cleanup: code/{n}, week 2026-W50")
                          for n in ("one", "two")])
        self.assertEqual(self.drain(SUN_NIGHT), [])                                   # four days later: not due
        (self.tmp / "code" / "three").mkdir()                                         # a new project is seen at once
        self.assertEqual([c.folder for c in self.drain(SUN_NIGHT)], [str(self.tmp / "code" / "three")])

    def many(self, n):
        self.cfg.proactive_memory_dirs = [str(self.folder(f"m{i:02d}")) for i in range(n)]
        cleanup = [self.tmp / f"c{i:02d}" for i in range(n)]
        for p in cleanup:
            p.mkdir()
        self.cfg.proactive_cleanup_dirs = [str(p) for p in cleanup]

    def test_no_cap_by_default_every_due_source_gets_its_task(self):
        self.assertEqual(proactive.cap(self.cfg), None)
        self.many(13)
        self.assertEqual(len(self.drain()), 26)
        self.assertEqual(self.drain(WED_NIGHT + dt.timedelta(hours=5)), [])
        for unlimited in (0, None, -1):
            self.cfg.proactive_max_per_night = unlimited
            self.assertEqual(proactive.cap(self.cfg), None)

    def test_with_a_cap_many_sources_are_spread_over_the_nights_oldest_first(self):
        self.failure()
        self.many(13)
        self.cfg.proactive_max_per_night = 5
        seen: list[tuple[str, str]] = []
        nights = 0
        for night in range(14):
            now = WED_NIGHT + dt.timedelta(days=night)
            made = self.drain(now)
            self.assertLessEqual(len(made), 5)                                        # never more than the cap
            self.assertEqual(self.drain(now + dt.timedelta(hours=4)), [])             # same night: cap reached
            if night < 7:                                                             # the failure is 14 days old at most
                self.assertEqual(made[0].type, TaskType.SELF_IMPROVEMENT)             # it keeps its nightly place
            sources_made = [(c.type.value, c.folder) for c in made if c.type != TaskType.SELF_IMPROVEMENT]
            if night < 6:
                self.assertEqual(len(set(seen) & set(sources_made)), 0)               # nobody twice in the first round
            seen += sources_made
            nights += 1
        every = {("memory", f) for f in self.cfg.proactive_memory_dirs} | {("cleanup", f) for f in self.cfg.proactive_cleanup_dirs}
        self.assertEqual(set(seen[:26]), every)                                       # first round: each source once
        self.assertEqual({t for t, _ in seen[:4]}, {"memory", "cleanup"})             # the two types take turns
        # second round: same order as the first, i.e. the one checked longest ago comes first
        self.assertEqual(seen[26:30], seen[:4])
        for source in every:                                                          # at most once a week, always
            when = sorted(_instant(c.created) for c in self.queue.list_tasks(limit=1000)
                          if (c.type.value, c.folder) == source)
            self.assertTrue(all(b - a >= dt.timedelta(days=7) for a, b in zip(when, when[1:])), source)

    def test_cap_counts_what_was_created_tonight(self):
        folders = [str(self.folder(f"p{n}")) for n in range(4)]
        self.cfg.proactive_memory_dirs = folders
        self.cfg.proactive_max_per_night = 3
        self.assertEqual([c.folder for c in self.drain()], folders[:3])
        self.assertEqual(self.generate(), [])
        self.assertEqual([c.folder for c in self.drain(WED_NIGHT + dt.timedelta(days=1))], folders[3:])

    def test_dates_in_notion_format(self):
        """Pages created in Notion come back with times like 2026-12-09T22:40:00.000Z."""
        self.cfg.proactive_max_per_night = 1
        when = WED_NIGHT.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.queue.upsert(Task("Another proactive one", TaskType.CLEANUP, "", proactive=True, state=State.FAILED,
                                  attempts=2, created=when, modified=when))
        self.assertEqual(self.generate(), [])                                          # counted in tonight's cap
        self.cfg.proactive_max_per_night = 5
        self.assertEqual([c.type for c in self.generate()], [TaskType.SELF_IMPROVEMENT])  # and seen as a failure

    def test_non_proactive_tasks_do_not_count(self):
        self.failure()
        self.cfg.proactive_max_per_night = 1
        self.queue.add(Task("Self-improvement, night 2026-12-09", TaskType.SELF_IMPROVEMENT, "asked by hand"))
        self.assertEqual(len(self.generate()), 1)


if __name__ == "__main__":
    unittest.main()
