import json
import unittest
from pathlib import Path

from degree_plan import rank_degree_bundles
from rutgers_soc.collector import collect_schedule


def code(number):
    return f"01:198:{number:03d}"


def catalog_course(number, credits=3):
    return {
        "course_string": code(number),
        "id": f"rutgers-soc:course:2026:9:NB:{code(number)}",
        "title": f"Course {number}",
        "credits": credits,
    }


def elective_group(group_id, choose_k, *numbers):
    return {"id": group_id, "choose_k": choose_k, "courses": [code(n) for n in numbers]}


def prerequisite(number, **options):
    return {"type": "course", "course": code(number), **options}


def bundle_codes(result):
    return [[course["course_code"] for course in bundle["courses"]] for bundle in result["bundles"]]


class DegreePlanTests(unittest.TestCase):
    def rank(self, catalog, required=(), groups=(), completed=(), rules=None, minimum=0, maximum=12):
        if rules is None:
            rules = {record["course_string"]: {} for record in catalog}
        return rank_degree_bundles(
            list(completed), catalog,
            {"required_courses": [code(n) for n in required], "elective_groups": list(groups)},
            rules, minimum, maximum,
        )

    def test_excludes_completed_and_unrelated_courses_and_returns_soc_fields(self):
        catalog = [catalog_course(n) for n in (100, 101, 102)]
        result = self.rank(catalog, required=[100, 101], completed=[{"course": code(100)}])
        self.assertEqual(result["remaining_required_courses"], [code(101)])
        self.assertEqual(result["bundles"], [{
            "courses": [{
                "course_id": catalog[1]["id"], "course_code": code(101),
                "title": catalog[1]["title"], "credits": 3, "degree_reason": {"type": "required"},
            }],
            "total_credits": 3, "requirement_slots_filled": 1, "unlocked_course_codes": [],
        }])

    def test_caps_each_elective_group_by_its_remaining_slots(self):
        groups = [
            elective_group("systems", 2, 201, 202, 203),
            elective_group("theory", 1, 301, 302),
            elective_group("satisfied", 1, 401, 402),
        ]
        result = self.rank(
            [catalog_course(n) for n in (201, 202, 203, 301, 302, 401, 402)],
            groups=groups, completed=[{"course": code(201)}, {"course": code(401)}],
        )
        self.assertEqual(result["remaining_elective_slots"], {"systems": 1, "theory": 1, "satisfied": 0})
        self.assertEqual(bundle_codes(result), [
            [code(a), code(b)] for a in (202, 203) for b in (301, 302)
        ] + [[code(n)] for n in (202, 203, 301, 302)])
        self.assertEqual(result["bundles"][0]["requirement_slots_filled"], 2)
        self.assertEqual(result["bundles"][0]["courses"][0]["degree_reason"],
                         {"type": "elective", "group_id": "systems"})

    def test_duplicate_completions_fill_one_slot_and_keep_all_grades(self):
        entries = [{"course": code(101), "grade": "D"}, {"course": code(101), "grade": "B"}]
        for completed in (entries, list(reversed(entries))):
            with self.subTest(completed=completed):
                result = self.rank(
                    [catalog_course(101), catalog_course(102)],
                    groups=[elective_group("electives", 2, 101, 102)],
                    completed=completed, rules={code(102): prerequisite(101, min_grade="C")},
                )
                self.assertEqual(result["remaining_elective_slots"], {"electives": 1})
                self.assertEqual(bundle_codes(result), [[code(102)]])

    def test_excludes_unavailable_courses_and_unusable_credits(self):
        invalid = [None, "", "3-6", -1, "NaN", float("inf"), True]
        catalog = [catalog_course(n, credits) for n, credits in enumerate(invalid, start=101)]
        catalog.append(catalog_course(110, "3.0"))
        result = self.rank(catalog, required=range(101, 111), rules={code(110): {}})
        self.assertEqual(result["remaining_required_courses"], [code(n) for n in range(101, 111)])
        self.assertEqual(bundle_codes(result), [[code(110)]])
        self.assertEqual(result["skipped_unknown_prerequisites"], [])

    def test_distinguishes_unknown_reviewed_empty_and_grade_gated_rules(self):
        catalog = [catalog_course(n) for n in (101, 102, 103, 104, 105)]
        rules = {code(102): {}, code(103): prerequisite(100, min_grade="C"), code(105): None}
        for grade in (None, "P", "D", "C"):
            with self.subTest(grade=grade):
                result = self.rank(
                    catalog, required=[105, 103, 102, 101], rules=rules, maximum=3,
                    completed=[{"course": code(100), "grade": grade}],
                )
                expected = [[code(102)], [code(103)]] if grade == "C" else [[code(102)]]
                self.assertEqual(bundle_codes(result), expected)
                self.assertEqual(result["skipped_unknown_prerequisites"], [code(101), code(105)])

    def test_same_term_prerequisites_and_hypothetical_grades(self):
        result = self.rank(
            [catalog_course(n) for n in (101, 102, 103, 104)], required=[101, 102, 103, 104],
            rules={code(101): {}, code(102): prerequisite(101),
                   code(103): prerequisite(101, min_grade="C"), code(104): prerequisite(102)},
        )
        self.assertEqual(bundle_codes(result), [[code(101)]])
        self.assertEqual(result["bundles"][0]["unlocked_course_codes"], [code(102)])

    def test_credit_bounds_are_inclusive_and_bundles_are_nonempty(self):
        catalog = [catalog_course(101, 2), catalog_course(102, 3), catalog_course(103, 4)]
        result = self.rank(catalog, required=[101, 102, 103], minimum=3, maximum=5)
        self.assertEqual(bundle_codes(result), [[code(101), code(102)], [code(102)], [code(103)]])
        self.assertEqual([bundle["total_credits"] for bundle in result["bundles"]], [5, 3, 4])

        result = self.rank([catalog_course(104, 0)], required=[104], minimum=0, maximum=0)
        self.assertEqual(bundle_codes(result), [[code(104)]])

    def test_fractional_credits_sum_without_rounding_off_the_bound(self):
        result = self.rank(
            [catalog_course(101, "0.10"), catalog_course(102, 0.2), catalog_course(103, "0.31")],
            required=[101, 102, 103], minimum="0.30", maximum=0.3,
        )
        self.assertEqual(bundle_codes(result), [[code(101), code(102)]])
        bundle = result["bundles"][0]
        self.assertEqual(bundle["total_credits"], 0.3)
        self.assertEqual([course["credits"] for course in bundle["courses"]], [0.1, 0.2])

    def test_ranks_by_slots_then_distinct_new_required_unlocks_then_codes(self):
        catalog = [catalog_course(n) for n in (103, 102, 101)] + [catalog_course(104, 6)]
        rules = {
            **{code(n): {} for n in (101, 102, 103, 104)},
            code(201): {"type": "or", "requirements": [prerequisite(102), prerequisite(103)]},
            code(202): {"type": "and", "requirements": [prerequisite(102), prerequisite(103)]},
            code(203): prerequisite(104),
            code(204): prerequisite(104),
            code(205): {"type": "or", "requirements": [prerequisite(104), prerequisite(100)]},
            code(206): prerequisite(101),
        }
        catalog.append(catalog_course(206))
        required = [205, 201, 204, 203, 202, 201, 101, 102, 103]
        options = {"groups": [elective_group("electives", 1, 104, 206)],
                   "completed": [{"course": code(100)}], "rules": rules, "maximum": 6}
        result = self.rank(catalog, required=required, **options)
        self.assertEqual(bundle_codes(result), [[code(n) for n in bundle] for bundle in (
            (102, 103), (101, 102), (101, 103), (104,), (102,), (103,), (101,),
        )])
        self.assertEqual([bundle["unlocked_course_codes"] for bundle in result["bundles"]], [
            [code(201), code(202)], [code(201)], [code(201)], [code(203), code(204)],
            [code(201)], [code(201)], [],
        ])
        self.assertEqual(result, self.rank(list(reversed(catalog)), required=list(reversed(required)), **options))

    def test_checked_in_demo_with_collector_export(self):
        path = Path(__file__).resolve().parents[1] / "fixtures" / "rutgers_cs_demo.json"
        fixture = json.loads(path.read_text(encoding="utf-8"))
        source_records = [{"courseString": code(n), "title": f"Course {n}", "credits": "4.0"}
                          for n in (112, 206, 211, 213, 336)]
        catalog = collect_schedule(2026, 9, "NB", include_open_sections=False,
                                   fetcher=lambda url, **kwargs: source_records)["courses"]
        result = rank_degree_bundles(
            [{"course": course, "grade": "B"} for course in (code(112), code(205), "01:640:152")],
            catalog, fixture["requirements"], fixture["prerequisite_rules"], 12, 12,
        )
        self.assertEqual(bundle_codes(result), [[code(206), code(211), code(n)] for n in (213, 336)])
        self.assertEqual(set(fixture["prerequisite_sources"]), set(fixture["prerequisite_rules"]))
        json.dumps(result)


if __name__ == "__main__":
    unittest.main()
