import hashlib
import json
import re
from pathlib import Path

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.test import SimpleTestCase


class AdventCalendarPresentationTests(SimpleTestCase):
    def test_calendar_uses_doors_and_chocolates_without_visible_status_badges(self):
        progress = {
            "completed_count": 1,
            "is_finished": False,
            "doors": [
                {"number": 1, "status": "completed"},
                {"number": 2, "status": "current"},
                {"number": 3, "status": "future"},
            ],
        }

        html = render_to_string(
            "quiz/_advent_calendar.html",
            {"progress": progress, "team_id": "a"},
        )

        self.assertEqual(html.count("advent-door__chocolate"), 1)
        self.assertIn(static("quiz/chocolates/denneboom.png"), html)
        self.assertNotIn(static("quiz/chocolates/engel.png"), html)
        self.assertIn('aria-label="Vakje 1: voltooid, chocolade: dennenboom"', html)
        self.assertNotIn("chocolade: engel", html)
        self.assertNotIn("chocolade: kerstbal", html)
        self.assertNotIn('>1</span>', html)
        self.assertIn('>2</span>', html)
        self.assertIn('>3</span>', html)
        self.assertIn("advent-door--completed", html)
        self.assertIn("advent-door--current", html)
        self.assertIn("advent-door--future", html)
        self.assertNotIn("advent-door__status", html)
        self.assertNotIn(">Current<", html)
        self.assertNotIn(">Locked<", html)
        self.assertNotIn("✓", html)

    def test_team_label_sits_outside_board_and_calendar_title_is_prominent(self):
        progress = {
            "completed_count": 0,
            "is_finished": False,
            "doors": [{"number": 1, "status": "current"}],
        }

        html = render_to_string(
            "quiz/_advent_calendar.html",
            {"progress": progress, "team_id": "b"},
        )

        team_label = html.index('class="advent-team-heading"')
        board = html.index('class="advent-progress__board"')
        title = html.index('class="advent-progress__title"')
        doors = html.index('class="advent-calendar"')
        self.assertLess(team_label, board)
        self.assertLess(title, doors)
        self.assertIn("Team B", html)
        self.assertIn("Adventkalender", html)

    def test_completed_door_has_a_persistent_open_visual_state(self):
        stylesheet_path = finders.find("quiz/advent-calendar.css")
        self.assertIsNotNone(stylesheet_path)
        stylesheet = Path(stylesheet_path).read_text(encoding="utf-8")

        self.assertIn(".advent-door--completed .advent-door__flap", stylesheet)
        self.assertIn("transform: rotateY(-112deg);", stylesheet)
        self.assertIn(".advent-door__chocolate", stylesheet)
        self.assertIn(".advent-progress__title", stylesheet)
        self.assertIn('"Segoe Script"', stylesheet)
        self.assertIn("#c13b45", stylesheet)
        self.assertIn("#267055", stylesheet)
        self.assertIn("#d6a133", stylesheet)
        self.assertIn("@media (prefers-reduced-motion: reduce)", stylesheet)

    def test_exact_mapping_original_assets_and_team_game_consistency(self):
        # Independent approved expectation: do not derive it from production data.
        subjects = (
            "denneboom engel rendier elf muzieknoot denneboom iglo engel "
            "rendier elf muzieknoot trein rendier engel kerstbal kerstbal "
            "elf muzieknoot denneboom engel sneeuwpop lampjes elf engel kerstman"
        ).split()
        manifest = json.loads(
            (Path(__file__).resolve().parents[2] / "quiz/chocolate_manifest.json")
            .read_text()
        )
        self.assertEqual(
            [(entry["door"], entry["subject"]) for entry in manifest["mapping"]],
            list(enumerate(subjects, 1)),
        )
        names = {"muzieknoot": "noot", "denneboom": "den"}
        initials = "".join(
            names.get(subject, subject)[0] for subject in subjects[:24]
        )
        self.assertEqual(initials, "derendierentrekkendeslee")
        self.assertEqual(len(manifest["assets"]), 11)
        for subject, asset in manifest["assets"].items():
            with self.subTest(subject=subject):
                path = finders.find(f"quiz/chocolates/{subject}.png")
                self.assertIsNotNone(path)
                self.assertEqual(
                    hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                    asset["sha256"],
                )
        expected = [static(f"quiz/chocolates/{name}.png") for name in subjects]
        self.assertEqual(len(set(expected)), 11)
        for team_id in ("a", "b"):
            for completed in (0, 24, 25):
                with self.subTest(team=team_id, completed=completed):
                    progress = {
                        "completed_count": completed,
                        "is_finished": completed == 25,
                        "doors": [
                            {"number": n, "status": (
                                "completed" if n <= completed else
                                "current" if n == completed + 1 else "future"
                            )}
                            for n in range(1, 26)
                        ],
                    }
                    html = render_to_string(
                        "quiz/_advent_calendar.html",
                        {"progress": progress, "team_id": team_id},
                    )
                    self.assertEqual(
                        re.findall(r'<image href="([^"]+)"', html),
                        expected[:completed],
                    )
                    self.assertEqual(
                        html.count('class="advent-door__number"'),
                        25 - completed,
                    )
                    for number, subject in enumerate(subjects[:completed], 1):
                        label = "dennenboom" if subject == "denneboom" else subject
                        self.assertIn(
                            f'aria-label="Vakje {number}: voltooid, '
                            f'chocolade: {label}"', html,
                        )
                    # The clue subjects are accessible names, not visible text.
                    self.assertNotRegex(
                        html, r">\s*(?:" + "|".join(set(subjects)) + r")\s*<"
                    )
