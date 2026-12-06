"""Rank course bundles for a small degree fixture and one Rutgers SOC export."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, TypedDict

from prerequisites import CompletedCourse, PrerequisiteRule, check_eligibility


class ElectiveGroup(TypedDict):
    id: str
    choose_k: int
    courses: list[str]


class DegreeRequirements(TypedDict):
    required_courses: list[str]
    elective_groups: list[ElectiveGroup]


@dataclass(frozen=True)
class _OfferedCourse:
    id: str
    title: str | None
    credits: Decimal


def _credit_value(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        credits = Decimal(str(value))
    except InvalidOperation:
        return None
    return credits if credits.is_finite() and credits >= 0 else None


def rank_degree_bundles(
    completed_courses: list[CompletedCourse],
    catalog: Iterable[Mapping[str, Any]],
    requirements: DegreeRequirements,
    prerequisite_rules: Mapping[str, PrerequisiteRule | None],
    min_credits: int | float | str | Decimal,
    max_credits: int | float | str | Decimal,
) -> dict[str, Any]:
    """Return ranked bundles, remaining degree slots, and skipped unknown course codes.

    Completions use the evaluator's {"course": code, "grade": optional letter}
    shape. Supply the records from a single SOC courses.json export. The
    fixture's required courses and elective groups are disjoint, and each
    elective group has a unique id. Every selected course fills one slot.

    Credit sums and bounds use decimal arithmetic. Results contain JSON-ready
    numeric credits. Bundles sort by filled slots, distinct new required-course
    unlocks, and then course codes. Unlocks consider all unmet required courses,
    including courses unavailable in the current term. Unknown prerequisites are
    reported for needed offerings with usable credits.
    """
    minimum = _credit_value(min_credits)
    maximum = _credit_value(max_credits)
    if minimum is None or maximum is None or minimum > maximum:
        raise ValueError("Credit bounds must be finite and satisfy 0 <= min_credits <= max_credits")

    completed_codes = {entry["course"] for entry in completed_courses}
    remaining_required = set(requirements["required_courses"]) - completed_codes
    remaining_slots: dict[str, int] = {}
    group_by_course: dict[str, str] = {}
    for group in requirements["elective_groups"]:
        group_id = group["id"]
        codes = set(group["courses"])
        remaining_slots[group_id] = max(0, group["choose_k"] - len(codes & completed_codes))
        if remaining_slots[group_id]:
            group_by_course.update((code, group_id) for code in codes - completed_codes)

    needed_codes = remaining_required | group_by_course.keys()
    offered: dict[str, _OfferedCourse] = {}
    for record in catalog:
        code = record.get("course_string")
        if code not in needed_codes or code in offered:
            continue
        credits = _credit_value(record.get("credits"))
        if credits is not None:
            offered[code] = _OfferedCourse(record["id"], record.get("title"), credits)

    statuses = {
        code: check_eligibility(prerequisite_rules.get(code), completed_courses)["status"]
        for code in remaining_required | offered.keys()
    }
    candidates = [code for code in sorted(offered) if statuses[code] == "eligible"]
    blocked_required = sorted(code for code in remaining_required if statuses[code] == "ineligible")

    bundles = []
    slots_left = remaining_slots.copy()

    def visit(start: int, chosen: tuple[str, ...], total: Decimal) -> None:
        if chosen and total >= minimum:
            hypothetical = completed_courses + [{"course": code} for code in chosen]
            # Blocked required courses are disjoint from the eligible candidates.
            unlocked = [
                code for code in blocked_required
                if check_eligibility(prerequisite_rules[code], hypothetical)["status"] == "eligible"
            ]
            courses = []
            for code in chosen:
                course = offered[code]
                group_id = group_by_course.get(code)
                reason = {"type": "required"} if group_id is None else {
                    "type": "elective", "group_id": group_id,
                }
                courses.append({
                    "course_id": course.id,
                    "course_code": code,
                    "title": course.title,
                    "credits": float(course.credits),
                    "degree_reason": reason,
                })
            bundles.append({
                "courses": courses,
                "total_credits": float(total),
                "requirement_slots_filled": len(chosen),
                "unlocked_course_codes": unlocked,
            })

        for index in range(start, len(candidates)):
            code = candidates[index]
            new_total = total + offered[code].credits
            if new_total > maximum:
                continue
            group_id = group_by_course.get(code)
            if group_id is not None:
                if slots_left[group_id] == 0:
                    continue
                slots_left[group_id] -= 1
            visit(index + 1, (*chosen, code), new_total)
            if group_id is not None:
                slots_left[group_id] += 1

    visit(0, (), Decimal(0))
    bundles.sort(key=lambda bundle: (
        -bundle["requirement_slots_filled"],
        -len(bundle["unlocked_course_codes"]),
        tuple(course["course_code"] for course in bundle["courses"]),
    ))
    return {
        "bundles": bundles,
        "remaining_required_courses": sorted(remaining_required),
        "remaining_elective_slots": remaining_slots,
        "skipped_unknown_prerequisites": sorted(code for code in offered if statuses[code] == "unknown"),
    }
