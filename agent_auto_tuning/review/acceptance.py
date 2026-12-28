"""Registered acceptance rules. They only judge results and never start a command."""

import math
from pathlib import Path

PASSED, FAILED, UNDETERMINED = "passed", "failed", "undetermined"
VALIDATION_KEYS = {"min_additional_correct", "repeats"}
HOLDOUT_KEYS = VALIDATION_KEYS | {"protected_tasks", "max_p_value", "max_cost_ratio", "manual_rule"}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _strings(value):
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def validate_acceptance(settings, base):
    """Check the rules, write their defaults into the settings and resolve the manual rule path."""
    if "acceptance" not in settings:
        return
    rules = settings["acceptance"]
    if not isinstance(rules, dict) or set(rules) - {"training", "validation", "holdout", "must_not_worsen"}:
        raise ValueError("acceptance accepts training, validation, holdout and must_not_worsen")
    if settings.get("budget") is None:
        raise ValueError("acceptance needs a budget, because unknown spending cannot be accepted")
    validation, holdout = rules.setdefault("validation", {}), rules.get("holdout")
    for name, values, keys in (("validation", validation, VALIDATION_KEYS), ("holdout", holdout, HOLDOUT_KEYS)):
        if not isinstance(values, dict) or set(values) - keys:
            raise ValueError(f"acceptance.{name} accepts: {', '.join(sorted(keys))}")
    training = rules.setdefault("training", {})
    if not isinstance(training, dict) or set(training) - {"repeats"}:
        raise ValueError("acceptance.training accepts: repeats")
    training.setdefault("repeats", 1)
    if type(training["repeats"]) is not int or training["repeats"] < 1:
        raise ValueError("acceptance.training.repeats must be a positive integer")
    # Beating the original by one task is the least that counts as an improvement.
    validation.setdefault("min_additional_correct", 1)
    validation.setdefault("repeats", 1)
    for name, values in (("validation", validation), ("holdout", holdout)):
        for key in ("min_additional_correct", "repeats"):
            if type(values.get(key)) is not int or values[key] < 1:
                raise ValueError(f"acceptance.{name}.{key} must be a positive integer")
        if values["repeats"] % 2 == 0:
            raise ValueError(f"acceptance.{name}.repeats must be odd, because the majority decides each task")
    fields = rules.setdefault("must_not_worsen", [])
    if not _strings(fields) or any(field.split(".")[0] not in ("quality", "behavior") or field.count(".") != 1
                                   for field in fields):
        raise ValueError("acceptance.must_not_worsen must list scorer fields such as quality.wrong")
    if not _strings(holdout.setdefault("protected_tasks", [])):
        raise ValueError("acceptance.holdout.protected_tasks must list holdout task IDs")
    if "max_p_value" in holdout and not (_number(holdout["max_p_value"]) and 0 < holdout["max_p_value"] <= 1):
        raise ValueError("acceptance.holdout.max_p_value must be above 0 and at most 1")
    if "max_cost_ratio" in holdout and not (_number(holdout["max_cost_ratio"]) and holdout["max_cost_ratio"] > 0):
        raise ValueError("acceptance.holdout.max_cost_ratio must be a positive number")
    if "manual_rule" in holdout:
        if not isinstance(holdout["manual_rule"], str) or not holdout["manual_rule"]:
            raise ValueError("acceptance.holdout.manual_rule must be a path")
        path = (base / holdout["manual_rule"]).resolve(strict=True)
        # Agents and editors work in copies of the project, so the rule must not be in it.
        visible = [Path(settings["project"]), *map(Path, settings.get("readable_paths", []))]
        if any(path == item or item in path.parents or path in item.parents for item in visible):
            raise ValueError("acceptance.holdout.manual_rule must be outside the project and readable_paths")
        holdout["manual_rule"] = str(path)


def validate_acceptance_tasks(settings, tasks):
    rules = settings.get("acceptance")
    if not rules:
        return
    for split in ("validation", "holdout"):
        if not tasks[split]:
            raise ValueError(f"acceptance requires {split} tasks")
        if rules[split]["min_additional_correct"] > len(tasks[split]):
            raise ValueError(f"acceptance.{split}.min_additional_correct exceeds the number of {split} tasks")
    unknown = set(rules["holdout"]["protected_tasks"]) - {task["id"] for task in tasks["holdout"]}
    if unknown:
        raise ValueError(f"protected_tasks are not holdout tasks: {', '.join(sorted(unknown))}")


def _correct(runs):
    """Decide one task by majority. Any run without a success verdict leaves it unresolved."""
    if not runs or any(type(run.get("success")) is not bool for run in runs):
        return None
    return sum(run["success"] for run in runs) * 2 > len(runs)


def _by_task(cases, name):
    grouped = {}
    for case in cases:
        grouped.setdefault(case["task_id"], []).append(case[name])
    return grouped


def _field(run, field):
    group, key = field.split(".")
    value = (run.get(group) or {}).get(key)
    return value if type(value) is bool or _number(value) else None


def _worsened(before, after, field):
    """Compare the worst run of each side. True flags are good and counts are errors."""
    left, right = ([_field(run, field) for run in runs] for runs in (before, after))
    if None in left or None in right or len({type(value) is bool for value in left + right}) != 1:
        return None
    return min(right) < min(left) if type(left[0]) is bool else max(right) > max(left)


def _check(name, status, **details):
    return {"name": name, "status": status, **details}


def _outcome(checks):
    states = {check["status"] for check in checks}
    return FAILED if FAILED in states else UNDETERMINED if UNDETERMINED in states else PASSED


def compare(cases, planned, rules, fields, *, before="baseline", after="candidate"):
    """Apply the rules shared by validation and holdout to paired cases."""
    left, right = _by_task(cases, before), _by_task(cases, after)
    pairs = {task: (_correct(left[task]), _correct(right[task])) for task in left}
    unresolved = sorted(task for task, pair in pairs.items() if None in pair)
    complete = len(cases) == planned and planned > 0 and not unresolved
    resolved = [pair for pair in pairs.values() if None not in pair]
    counts = {
        "baseline_correct": sum(old for old, _ in resolved), "candidate_correct": sum(new for _, new in resolved),
        "newly_correct": sum(new and not old for old, new in resolved),
        "newly_wrong": sorted(task for task, pair in pairs.items() if pair == (True, False)),
    }
    gain = counts["candidate_correct"] - counts["baseline_correct"]
    checks = [
        _check("paired_results", PASSED if complete else UNDETERMINED,
               cases=len(cases), planned=planned, unresolved_tasks=unresolved),
        _check("additional_correct", UNDETERMINED if not complete else
               PASSED if gain >= rules["min_additional_correct"] else FAILED,
               actual=gain, required=rules["min_additional_correct"]),
    ]
    for field in fields:
        states = {task: _worsened(left[task], right[task], field) for task in left}
        worse = sorted(task for task, state in states.items() if state)
        unknown = sorted(task for task, state in states.items() if state is None)
        checks.append(_check(
            "must_not_worsen", FAILED if worse else UNDETERMINED if unknown or not complete else PASSED,
            field=field, worse_tasks=worse, unknown_tasks=unknown,
        ))
    return {"status": _outcome(checks), "checks": checks, "counts": counts}


def _p_value(better, worse):
    """Two-sided exact sign test on the tasks whose result changed."""
    total = better + worse
    if not total:
        return 1.0
    tail = sum(math.comb(total, count) for count in range(max(better, worse), total + 1))
    return min(1.0, 2 * tail / 2 ** total)


def _coverage_check(name, coverage):
    return _check(name, PASSED if coverage["status"] == "confirmed" else UNDETERMINED, files=coverage["unconfirmed"])


def judge_holdout(rules, result, *, unknown_cost_calls):
    """Judge the frozen candidate against the original, without the manual rule comparison."""
    holdout, cases = rules["holdout"], result["cases"]
    verdict = compare(cases, result["planned_cases"], holdout, rules["must_not_worsen"])
    checks, counts = verdict["checks"], verdict["counts"]
    complete = checks[0]["status"] == PASSED
    if holdout["protected_tasks"]:
        lost = sorted(set(holdout["protected_tasks"]) & set(counts["newly_wrong"]))
        checks.append(_check("protected_tasks", FAILED if lost else PASSED if complete else UNDETERMINED,
                             newly_wrong=lost))
    checks.append(_coverage_check("load_evidence", result["load_coverage"]))
    checks.append(_check("known_spending", UNDETERMINED if unknown_cost_calls else PASSED,
                         unknown_cost_calls=unknown_cost_calls))
    if "max_p_value" in holdout:
        value = _p_value(counts["newly_correct"], len(counts["newly_wrong"]))
        checks.append(_check("p_value", UNDETERMINED if not complete else
                             PASSED if value <= holdout["max_p_value"] else FAILED,
                             actual=value, maximum=holdout["max_p_value"]))
    if "max_cost_ratio" in holdout:
        before, after = (result["summary"][name]["agent_usd_per_case"] for name in ("baseline", "candidate"))
        known = complete and before is not None and after is not None
        checks.append(_check("cost_per_task", UNDETERMINED if not known else
                             PASSED if after <= before * holdout["max_cost_ratio"] else FAILED,
                             baseline_usd=before, candidate_usd=after, maximum_ratio=holdout["max_cost_ratio"]))
    return {"status": _outcome(checks), "checks": checks, "counts": counts}


def judge_manual_rule(verdict, cases, manual_cases, coverage, *, unknown_cost_calls):
    """Add the comparison with the hand-written rule to a verdict that passed so far."""
    candidate, manual = _by_task(cases, "candidate"), _by_task(manual_cases, "manual_rule")
    ours = [_correct(runs) for runs in candidate.values()]
    theirs = [_correct(runs) for runs in manual.values()]
    complete = len(manual_cases) == len(cases) and None not in theirs and not unknown_cost_calls
    checks = [
        *verdict["checks"], _coverage_check("manual_rule_load_evidence", coverage),
        _check("manual_rule", UNDETERMINED if not complete else PASSED if sum(ours) >= sum(theirs) else FAILED,
               candidate_correct=sum(ours), manual_rule_correct=sum(theirs) if complete else None),
    ]
    return {**verdict, "status": _outcome(checks), "checks": checks}
