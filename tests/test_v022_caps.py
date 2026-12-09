"""In plain words (v0.2.2): the judge and answer token caps are settings (judge.max_tokens,
answer.max_tokens), a call that stops at its cap is reported as that and not as a bad judge model,
the self-test fails its "Judge room" row when the judge has too little room, and the docs say a
`hermes chat -q` test returns at once. Fake model, fake chat, temp HERMES_HOME: no network.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests import test_run as R  # noqa: E402  (FakeCtx, HomeCase, fake history; puts plugin/ on sys.path)
from tests import test_selftest as T  # noqa: E402
from skilluminati import copy as sb_copy, llm as sb_llm, realrun, report, run, selftest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _rec(text, out_tokens, model=R.ACTIVE, **extra):
    return SimpleNamespace(text=text, provider="active", model=model, **extra,
                           usage=SimpleNamespace(input_tokens=10, output_tokens=out_tokens,
                                                 total_tokens=10 + out_tokens, cache_read_tokens=0))


def _is_judge(messages):
    return messages[0]["content"] == R.JudgeAlwaysWith.RUBRIC


class JudgeFillsItsCap(R.JudgeAlwaysWith):
    """The judge writes until it hits the cap: its JSON is cut off, so no pair can be read."""

    def complete(self, messages, **kw):
        if _is_judge(messages):
            self.calls.append((messages, kw))
            return _rec('{"winner": "1", "reason": "The first answer lists the own', kw["max_tokens"])
        return super().complete(messages, **kw)


class JudgeSaysNothing(R.JudgeAlwaysWith):
    """The judge returns nothing well under its cap: a bad judge model, not a small cap."""

    def complete(self, messages, **kw):
        if _is_judge(messages):
            self.calls.append((messages, kw))
            return _rec("", 3)
        return super().complete(messages, **kw)


class AnswersFillTheirCap(R.JudgeAlwaysWith):
    """Every answer with the skill stops at the answer cap; the judge is fine."""

    def complete(self, messages, **kw):
        out = super().complete(messages, **kw)
        if not _is_judge(messages) and out.text.startswith("Owners first"):
            return _rec(out.text, kw["max_tokens"])
        return out


class VerdictCase(R.HomeCase):
    def setUp(self):
        super().setUp()
        d = self.home / "skills" / "notes" / R.SKILL
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(R.SKILL_MD, encoding="utf-8")
        R._db(self.home / "state.db", 6)

    def tearDown(self):
        run.wait_active(10)
        super().tearDown()

    def go(self, llm, settings=None):
        return self.h(R.FakeCtx(llm, surface="cli", home=self.home, settings=settings), f"{R.SKILL} --yes")

    def caps_asked(self, llm):
        judge = {kw["max_tokens"] for m, kw in llm.calls if _is_judge(m)}
        answer = {kw["max_tokens"] for m, kw in llm.calls if not _is_judge(m)}
        return judge, answer


# ── 1. the caps are settings ────────────────────────────────────────────────

class CapSettings(VerdictCase):
    def test_defaults(self):
        ctx = R.FakeCtx()
        self.assertEqual(run.judge_max_tokens(ctx), 10000)
        self.assertEqual(run.answer_max_tokens(ctx), 16000)
        self.assertEqual((realrun.RealRunConfig.judge_max_tokens, realrun.RealRunConfig.subject_max_tokens),
                         (10000, 16000))

    def test_settings_are_read_and_bad_values_fall_back(self):
        ctx = R.FakeCtx(settings={"judge.max_tokens": "2,048", "answer.max_tokens": 20000})
        self.assertEqual(run.judge_max_tokens(ctx), 2048)
        self.assertEqual(run.answer_max_tokens(ctx), 20000)
        for bad in ("lots", 0, -5, True, ""):
            ctx = R.FakeCtx(settings={"judge.max_tokens": bad, "answer.max_tokens": bad})
            self.assertEqual(run.judge_max_tokens(ctx), 10000, bad)
            self.assertEqual(run.answer_max_tokens(ctx), 16000, bad)

    def test_a_question_set_keeps_its_own_answer_cap_unless_set(self):
        limits = run.answer_limits("frontend-design")
        self.assertEqual(run.answer_max_tokens(R.FakeCtx(), limits), limits["subject_max_tokens"])
        self.assertEqual(run.answer_max_tokens(R.FakeCtx(settings={"answer.max_tokens": 30000}), limits), 30000)

    def test_a_run_uses_the_default_caps(self):
        llm = R.JudgeAlwaysWith()
        self.go(llm)
        self.assertEqual(self.caps_asked(llm), ({10000}, {16000}))

    def test_a_run_uses_the_set_caps(self):
        llm = R.JudgeAlwaysWith()
        out = self.go(llm, {"judge.max_tokens": 777, "answer.max_tokens": 5000})
        self.assertIn("Enlightened", out)
        self.assertEqual(self.caps_asked(llm), ({777}, {5000}))
        calls = [json.loads(l) for d in (self.home / "plugin-data" / "skilluminati" / "runs").iterdir()
                 for l in (d / "calls.jsonl").read_text().splitlines()]
        self.assertEqual({c["max_tokens"] for c in calls if c["role"] == "judge"}, {777})


# ── 2. a call at its cap is reported as that ─────────────────────────────────

class CapReport(VerdictCase):
    def next_step(self):
        """The next step stored in the run's result.json (the page and the chat report show it)."""
        (folder,) = (self.home / "plugin-data" / "skilluminati" / "runs").iterdir()
        result = json.loads((folder / "result.json").read_text())
        f = report._verdict_facts(result, folder, R.SKILL)
        return f["next_text"]

    def test_judge_out_of_room_names_the_cap_not_the_model(self):
        out = self.go(JudgeFillsItsCap(), {"judge.max_tokens": 200})
        self.assertIn("Judge failed: it ran out of room on 6 of 6 pairs (cap 200 tokens). Raise judge.max_tokens.", out)
        self.assertNotIn("Check judge.model", out)
        self.assertEqual(self.next_step(), sb_copy.NEXT_RAISE_JUDGE_CAP)
        row = json.loads((self.home / "plugin-data" / "skilluminati" / "verdicts.json").read_text())["runs"][0]
        keys = [f["key"] for f in row["recommendation"]["flags"]]
        self.assertIn(run.FLAG_UNREAD_KEY, keys)  # the page still shows the Judge failed tag
        self.assertNotIn(realrun.FLAG_JUDGE_CAPPED_KEY, keys)  # folded into it, not said twice

    def test_unreadable_judge_below_the_cap_keeps_the_old_message(self):
        out = self.go(JudgeSaysNothing())
        self.assertIn(sb_copy.FLAG_UNREAD.format(n=6, total=6) + ".", out)
        self.assertEqual(self.next_step(), sb_copy.NEXT_CHECK_JUDGE)
        self.assertNotIn("ran out of room", out)

    def test_answers_cut_off_at_the_cap_are_counted(self):
        out = self.go(AnswersFillTheirCap(), {"answer.max_tokens": 9000})
        self.assertIn("6 answers were cut off at the answer cap (9000 tokens). Raise answer.max_tokens.", out)
        self.assertNotIn("Judge failed", out)

    def test_flag_text_helpers(self):
        self.assertEqual(sb_copy.answers_capped_text(1, 16000),
                         "1 answer was cut off at the answer cap (16000 tokens). Raise answer.max_tokens")
        self.assertEqual(sb_copy.judge_capped_text(3, 1024),
                         "The judge ran out of room on 3 pairs (cap 1024 tokens). Raise judge.max_tokens")
        mixed = sb_copy.unread_text(10, 12, capped=7, cap=1024)
        self.assertIn("ran out of room on 7 of 12 pairs (cap 1024 tokens). Raise judge.max_tokens", mixed)
        self.assertIn("no readable answer on 3 more. Check judge.model", mixed)
        self.assertEqual(sb_copy.unread_text(10, 12), sb_copy.FLAG_UNREAD.format(n=10, total=12))
        for text in (sb_copy.JUDGE_FAILED_TIP, sb_copy.FLAG_UNREAD_CAPPED, sb_copy.FLAG_ANSWERS_CAPPED):
            self.assertNotIn("\u2014", text)

    def test_a_length_finish_reason_counts_as_at_the_cap(self):
        self.assertTrue(sb_llm.at_cap(1024, 1024))
        self.assertFalse(sb_llm.at_cap(1023, 1024))
        self.assertTrue(sb_llm.at_cap(40, 1024, "length"))
        self.assertTrue(sb_llm.at_cap(40, None, "MAX_TOKENS"))
        self.assertFalse(sb_llm.at_cap(40, None, "stop"))
        inner = SimpleNamespace(complete=lambda *a, **k: _rec("partial", 40, finish_reason="length"))
        rec = sb_llm.complete(inner, [], max_tokens=1024)
        self.assertEqual(rec.extra["finish_reason"], "length")
        pairs = [{"task_hash": "t1", "error": realrun.UNREAD_ERROR}, {"task_hash": "t2", "outcome": "win"}]
        calls = [{"role": "judge", "task_hash": "t1", "output_tokens": 40, "finish_reason": "length"},
                 {"role": "judge", "task_hash": "t2", "output_tokens": 90},
                 {"role": "subject", "task_hash": "t2", "ok": True, "output_tokens": 16000}]
        caps = realrun.cap_counts(pairs, calls, judge_cap=1024, answer_cap=16000)
        self.assertEqual((caps["unread_capped"], caps["judge_calls"], caps["answers"]), (1, 1, 1))


# ── 4. the self-test fails when the judge has too little room ─────────────────

class CappedSelftestJudge(R.ActiveLlm):
    """The self-test fake; judge calls use ``judge_out`` output tokens (None = the cap itself)."""

    def __init__(self, judge_out=None):
        super().__init__()
        self.judge_out = judge_out

    def complete(self, messages, **kw):
        out = super().complete(messages, **kw)
        if messages[0]["content"] in (T.RUBRIC_JOB, T.RUBRIC_HARM):
            n = kw["max_tokens"] if self.judge_out is None else self.judge_out
            out.usage = SimpleNamespace(input_tokens=100, output_tokens=n, total_tokens=100 + n, cache_read_tokens=0)
        return out


class SelftestJudgeRoom(unittest.TestCase):
    def _quick(self, llm, judge_max_tokens=None):
        with tempfile.TemporaryDirectory() as tmp:
            st = selftest.SelfTest(llm, fixtures_dir=T.FIXTURES, out_dir=Path(tmp), run="quick",
                                   task_ids=[t["id"] for t in T.TASKS[:2]], log=lambda s: None,
                                   sleep=lambda s: None, judge_max_tokens=judge_max_tokens)
            res = st.run()
            self.assertEqual(len(llm.calls), st.plan["total"], "no extra calls: the check reads the call log")
            self.assertEqual(st.plan["total"], 3 * 2 * selftest.CALLS_PER_PAIR)
            return res

    def _title(self, res):
        agg = selftest.aggregate({"quick": res}, fixtures_dir=T.FIXTURES)
        return report.selftest_plain(report.selftest_facts({"run": res, "aggregate": agg}))

    def test_short_judge_answers_pass_with_room(self):
        llm = CappedSelftestJudge(judge_out=60)
        res = self._quick(llm)
        judge_caps = {kw["max_tokens"] for m, kw in llm.calls if m[0]["content"] in (T.RUBRIC_JOB, T.RUBRIC_HARM)}
        self.assertEqual(judge_caps, {10000}, "the self-test judge gets the cap real tests use")
        self.assertTrue(res["judge_room"]["ok"])
        text = self._title(res)
        self.assertIn("Judge room (cap 10000 tokens): Enough, expected: yes", text)
        self.assertNotIn("failed", text.splitlines()[0])

    def test_a_cap_below_the_floor_fails_even_on_short_answers(self):
        res = self._quick(CappedSelftestJudge(judge_out=60), judge_max_tokens=200)
        self.assertFalse(res["judge_room"]["ok"])
        self.assertTrue(res["judge_room"]["too_low"])
        text = self._title(res)
        self.assertIn(sb_copy.SELFTEST_ROOM_FAILED, text.splitlines()[0])
        self.assertIn("Judge room (cap 200 tokens): Too small, expected: no", text)

    def test_a_judge_that_fills_its_cap_fails(self):
        res = self._quick(CappedSelftestJudge(judge_out=None), judge_max_tokens=9000)
        room = res["judge_room"]
        self.assertFalse(room["ok"])
        self.assertFalse(room["too_low"])
        self.assertEqual(room["at_cap"], room["calls"])
        self.assertIn(f"the judge ran out of room on {room['calls']} of {room['calls']} calls", self._title(res))

    def test_older_results_have_no_room_row(self):
        self.assertIsNone(report.judge_room_row(None))


# ── 3 and 5. what the docs say ───────────────────────────────────────────────

class Docs(unittest.TestCase):
    def test_skill_says_the_command_returns_at_once(self):
        text = (ROOT / "plugin" / "skills" / "skilluminati" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("returns at once", text)
        self.assertIn("plugin-data/skilluminati/runs/<stamp>-verdict-<skill>/report.md", text)
        self.assertNotIn("happens in the foreground", text)

    def test_run_comment_no_longer_says_hermes_chat_runs_in_the_foreground(self):
        src = (ROOT / "plugin" / "skilluminati" / "run.py").read_text(encoding="utf-8")
        self.assertNotIn('(``hermes chat -q``, a test)\n# the run happens in the foreground', src)
        self.assertIn("returns at once", src)

    def test_judge_guide_says_selftest_after_a_judge_change(self):
        guide = (ROOT / "plugin" / "README.md").read_text(encoding="utf-8")
        for words in ("judge.max_tokens", "answer.max_tokens", "/skilluminati selftest", "same maker"):
            self.assertIn(words, guide)
        self.assertIn("after you change `judge.model`", (ROOT / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
