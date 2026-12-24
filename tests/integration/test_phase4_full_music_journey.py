"""End-to-end application invariant for the complete 11-question Music round."""

import json
from datetime import timedelta
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from quiz.application import (
    force_complete_current,
    get_admin_state,
    get_public_state,
    get_team_state,
    pause_game,
    resume_game,
    start_game,
    submit_music_answer,
)
from quiz.contracts import Actor, AdminPuzzle, RunCommand, StartGame, SubmitMusicAnswer
from quiz.models import (
    AccountRole,
    AuditEvent,
    MusicQuestionResult,
    MusicQuiz,
    MusicScore,
    TeamRun,
)


class PhaseFourFullMusicJourneyTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.snapshots = TemporaryDirectory()
        self.addCleanup(self.snapshots.cleanup)
        scope = override_settings(QUIZ_SNAPSHOT_ROOT=Path(self.snapshots.name))
        scope.enable()
        self.addCleanup(scope.disable)

        users = get_user_model()
        admin_user = users.objects.create_user("phase4-journey-admin")
        a_user = users.objects.create_user("phase4-journey-a")
        b_user = users.objects.create_user("phase4-journey-b")
        AccountRole.objects.create(user=admin_user, role="admin")
        AccountRole.objects.create(user=a_user, role="team", team_id="a")
        AccountRole.objects.create(user=b_user, role="team", team_id="b")
        self.admin = Actor(admin_user.pk, "admin")
        self.a = Actor(a_user.pk, "team", "a")
        self.b = Actor(b_user.pk, "team", "b")

    def _start(self, bonus=None):
        if bonus is not None:
            games = Path(self.snapshots.name) / "games"
            package = "christmas-2026-demo"
            copytree(settings.QUIZ_GAMES_ROOT / package, games / package)
            path = games / package / "game.json"
            config = json.loads(path.read_text())
            config["music_winner_reward"] = bonus
            self.questions = config["music_questions"]
            path.write_text(json.dumps(config))
            scope = override_settings(QUIZ_GAMES_ROOT=games)
            scope.enable()
            self.addCleanup(scope.disable)
        self.run_id = start_game(
            self.admin, StartGame(str(uuid4()), "christmas-2026-demo")
        ).run_id
        for number in range(1, 14):
            force_complete_current(
                self.admin,
                AdminPuzzle(str(uuid4()), self.run_id, "a", f"a-{number}"),
            )

    def test_all_eleven_questions_advance_once_and_accumulate_exact_rewards(self):
        self._start()
        answers = (
            "jingle bells",
            "silent night",
            "white christmas",
            "feliz navidad",
            "last christmas",
            "santa baby",
            "winter wonderland",
            "let it snow",
            "the christmas song",
            "rudolph",
            "deck the halls",
        )
        before_a = TeamRun.objects.get(run_id=self.run_id, team_id="a").points
        before_b = TeamRun.objects.get(run_id=self.run_id, team_id="b").points
        music_started_at = MusicQuiz.objects.get(
            run_id=self.run_id
        ).music_clock_anchor
        answer_time = music_started_at + timedelta(seconds=60)

        for number, answer in enumerate(answers, start=1):
            actor = self.a if number % 2 else self.b
            result = submit_music_answer(
                actor,
                SubmitMusicAnswer(
                    str(uuid4()), self.run_id, f"music-{number}", answer
                ),
                now=answer_time,
            )
            self.assertEqual(result.outcome, "won")
            if number < 11:
                self.assertEqual(result.state.music.phase, "question")
                self.assertEqual(result.state.music.question_id, f"music-{number + 1}")
            else:
                self.assertEqual(result.state.music.phase, "final_results")
                self.assertIsNone(result.state.music.question_id)

        self.assertEqual(
            MusicQuestionResult.objects.filter(run_id=self.run_id).count(), 11
        )
        self.assertEqual(
            MusicScore.objects.get(run_id=self.run_id, team_id="a").score, 6
        )
        self.assertEqual(
            MusicScore.objects.get(run_id=self.run_id, team_id="b").score, 5
        )
        self.assertEqual(
            TeamRun.objects.get(run_id=self.run_id, team_id="a").points,
            before_a + 12,
        )
        self.assertEqual(
            TeamRun.objects.get(run_id=self.run_id, team_id="b").points,
            before_b + 10,
        )

        public = get_public_state(now=answer_time)
        self.assertEqual(public.global_state, "MUSIC_QUIZ")
        self.assertEqual(public.music.phase, "final_results")
        self.assertEqual(
            [(item.team_id, item.score) for item in public.music.scores],
            [("a", 6), ("b", 5)],
        )
        self.assertEqual(
            get_team_state(self.a, now=answer_time).music.phase, "final_results"
        )
        self.assertEqual(
            get_team_state(self.b, now=answer_time).music.phase, "final_results"
        )

    def test_a_wins_six_five_including_last_question(self):
        self._check_bonus("abababababa", winner="a", bonus=3)

    def test_b_wins_six_five_despite_losing_last_question(self):
        self._check_bonus("bbbbbbaaaaa", winner="b", bonus=7)

    def _check_bonus(self, winners, winner, bonus):
        self._start(bonus)
        teams = {"a": self.a, "b": self.b}

        def balances():
            return dict(
                TeamRun.objects.filter(run_id=self.run_id).values_list(
                    "team_id", "points"
                )
            )

        expected = balances()
        music = MusicQuiz.objects.get(run_id=self.run_id)
        now = music.music_clock_anchor + timedelta(seconds=60)
        for question, team_id in zip(self.questions, winners, strict=True):
            actor = teams[team_id]
            if question["number"] == 11:
                wrong = SubmitMusicAnswer(
                    str(uuid4()), self.run_id, question["id"], "wrong"
                )
                result = submit_music_answer(actor, wrong, now=now)
                self.assertEqual(result.outcome, "incorrect")
                self.assertEqual(balances(), expected)
            command = SubmitMusicAnswer(
                str(uuid4()),
                self.run_id,
                question["id"],
                question["validator"]["answer"],
            )
            submit_music_answer(actor, command, now=now)
            expected[team_id] += 2
            if question["number"] < 11:
                self.assertEqual(balances(), expected)

        expected[winner] += bonus
        self.assertEqual(balances(), expected)
        submit_music_answer(actor, command, now=now)
        self.assertEqual(balances(), expected)
        event = AuditEvent.objects.get(request_id=command.request_id)
        self.assertEqual(event.changes["music_winner_reward"]["team_id"], winner)
        self.assertEqual(event.changes["music_winner_reward"]["delta"], bonus)
        self.assertEqual(event.changes["points"]["delta"], 2)
        state = get_team_state(self.a, now=now + timedelta(seconds=61))
        self.assertEqual(state.global_state, "ADVENT_QUIZ")
        self.assertEqual(balances(), expected)

        self.assertEqual(
            get_admin_state(self.admin, now=now + timedelta(seconds=61))
            .gameplay_elapsed_ms,
            state.gameplay_elapsed_ms,
        )
        paused_at = now + timedelta(seconds=62)
        pause_game(self.admin, RunCommand(str(uuid4()), self.run_id), now=paused_at)
        later = paused_at + timedelta(minutes=5)
        self.assertEqual(get_public_state(now=later).global_state, "PAUSED")
        self.assertEqual(get_admin_state(self.admin, now=later).global_state, "PAUSED")
        for team in teams.values():
            self.assertEqual(get_team_state(team, now=later).global_state, "PAUSED")

        resume_game(self.admin, RunCommand(str(uuid4()), self.run_id), now=later)
        self.assertEqual(get_public_state(now=later).global_state, "ADVENT_QUIZ")
        self.assertEqual(balances(), expected)
