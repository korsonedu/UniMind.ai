"""Test golden evaluation without provider calls or access to the business database."""

import json
import sys
from collections import defaultdict
from io import StringIO

import pytest
from django.core.management import call_command

from ai_engine.service import AIEngine
from knowledge_builder import micro_lesson_service
from knowledge_builder.management.commands import eval_micro_lesson_golden as golden
from knowledge_builder.stage_registry import STAGE_POOL_A, STAGE_POOL_B


@pytest.fixture
def report_dir(monkeypatch, tmp_path):
    directory = tmp_path / "eval_reports"
    monkeypatch.setattr(golden, "REPORT_DIR", directory)
    return directory


@pytest.mark.parametrize(("tier_args", "expected_count"), [((), 12), (("--tier", "full"), 35)])
def test_dry_run_checks_fixed_case_plans_without_model_calls(
    monkeypatch, report_dir, tier_args, expected_count,
):
    def unexpected_model_call(*args, **kwargs):
        pytest.fail("--dry-run reached model generation")

    monkeypatch.setattr(golden, "evaluate_case", unexpected_model_call)
    output = StringIO()
    call_command("eval_micro_lesson_golden", *tier_args, "--dry-run", stdout=output)

    assert f"{expected_count} 题" in output.getvalue()
    assert "并发 4" in output.getvalue()
    assert not list(report_dir.glob("*.json"))


@pytest.fixture
def golden_cases():
    return json.loads(golden.CASES_PATH.read_text(encoding="utf-8"))["cases"]


def test_fixed_cases_keep_crossed_coverage_and_historical_atoms(golden_cases):
    smoke = [case for case in golden_cases if case["tier"] == "smoke"]
    kinds = set(STAGE_POOL_A) | set(STAGE_POOL_B)
    assert len(smoke) == 12
    assert len(golden_cases) == len({case["id"] for case in golden_cases}) == 35
    assert {stage["kind"] for case in smoke for stage in case["context"]["stage_plan"]} == kinds
    assert {("B07-A1-599", 599), ("B07-A2-621", 621)} <= {
        (case["id"], case["atom_id"]) for case in golden_cases
    }

    assert {("408", "canonical_curriculum"), ("431", "source_excerpts")} <= {
        (case["track"], case["context"]["grounding_mode"]) for case in smoke
    }

    variants_by_kind = defaultdict(set)
    for case in golden_cases:
        context = case["context"]
        variant = case["track"], context["grounding_mode"], context["learner_level"], context["difficulty_tier"]
        for stage in context["stage_plan"]:
            variants_by_kind[stage["kind"]].add(variant)
    assert set(variants_by_kind) == kinds
    for variants in variants_by_kind.values():
        assert len(variants) >= 3
        tracks, grounding_modes, learner_levels, difficulty_tiers = map(set, zip(*variants))
        assert tracks == {"408", "431"}
        assert grounding_modes == {"canonical_curriculum", "source_excerpts"}
        assert learner_levels == {"novice", "review"}
        assert {"L1", "L3"} <= difficulty_tiers


def _attempt(stage_index, **overrides):
    return {
        "stage_index": stage_index,
        "attempt": 1,
        "success": True,
        "repair_triggered": False,
        "repair_reasons": [],
        "error_code": "",
        "ttft_ms": 30,
        "completion_tokens": 100,
        "prompt_tokens": 200,
        "cache_hit_tokens": 50,
        "truncated": False,
        "empty": False,
        **overrides,
    }


@pytest.fixture
def mock_evaluation(monkeypatch, golden_cases):
    evaluations = {}
    for case in golden_cases:
        if case["tier"] != "smoke":
            continue
        case_id = case["id"]
        kinds = [stage["kind"] for stage in case["context"]["stage_plan"]]
        evaluations[case_id] = {
            "id": case_id,
            "expected_stage_kinds": kinds,
            "returned_stage_kinds": list(kinds),
            "failure_reason": "",
            "empty_shell": False,
            "attempts": [_attempt(index) for index in range(len(kinds))],
            "first_stage_elapsed_ms": 250,
        }

    monkeypatch.setattr(golden, "evaluate_case", lambda case: evaluations[case["id"]])
    monkeypatch.setattr(golden.config, "get_model_for_task", lambda operation: {
        "model": "test-model",
        "base_url": "https://provider.example.invalid",
    })
    return evaluations


def _read_report(report_dir):
    report_path, = report_dir.glob("*.json")
    return json.loads(report_path.read_text(encoding="utf-8"))


def _run_mock(*args, stdout=None):
    return call_command(
        "eval_micro_lesson_golden", "--concurrency", "1", *args,
        stdout=StringIO() if stdout is None else stdout,
    )


@pytest.mark.parametrize("needs_repair", [False, True])
def test_one_golden_case_runs_the_real_generation_chain_with_a_mock_provider(monkeypatch, golden_cases, needs_repair):
    case = next(
        case for case in golden_cases
        if [stage["kind"] for stage in case["context"]["stage_plan"]] == ["decision_probe"]
    )
    requests = []

    def mock_provider(messages, **options):
        requests.append(options)
        dto = {
            "hook_summary": "地址和时间都确认后再出发。",
            "pitfalls": ["只看地址，忽略约定时间。"],
            "stage": {
                "kind": "decision_probe",
                "title": "纸条还用不用留？",
                "lead": "翻开线索再决定。",
                "clues": [
                    {"title": "第一张", "body": "第一张纸条上写着地址。"},
                    {"title": "第二张", "body": "第二张纸条上写着时间。"},
                ],
                "correct_option": {"label": "两张纸条都留下", "feedback": "两张合起来才有完整信息。"},
                "distractor_options": [
                    {"label": "只留下第一张", "feedback": "第二张的约定时间也要保留。"},
                ],
            },
        }
        if needs_repair:
            dto["pitfalls"] *= 5
            dto["stage"]["title"] += " "
            dto["stage"]["inline_terms"] = [{"term": "前置词", "definition": "在正文里没有使用。"}]
        return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
            "id": "case-call", "type": "function", "function": {
                "name": "atom_micro_lesson", "arguments": json.dumps(dto, ensure_ascii=False),
            },
        }]}}]}

    monkeypatch.setattr(micro_lesson_service.config, "model_provider_configured", lambda operation: True)
    # A cold threaded command can see the compatibility module before it aliases the implementation.
    monkeypatch.setitem(sys.modules, "ai_assistant.services.dsh_generation", None)
    monkeypatch.setattr(AIEngine, "call_provider", mock_provider)

    result = golden.evaluate_case(case)

    request, = requests
    assert request["operation"] == "knowledge_builder_micro_lesson"
    assert result["returned_stage_kinds"] == ["decision_probe"]
    assert not result["failure_reason"]
    attempt, = result["attempts"]
    assert attempt["success"]
    assert attempt["repair_triggered"] is needs_repair
    assert attempt["repair_reasons"] == ([
        "pitfalls:array_truncated",
        "stage.inline_terms:unreferenced_term_removed",
        "stage.title:whitespace_trimmed",
    ] if needs_repair else [])
    assert attempt["completion_tokens"] is None


def test_report_counts_each_repair_reason_once_per_attempt(mock_evaluation, report_dir):
    case = next(iter(mock_evaluation.values()))
    unreferenced = "stage.inline_terms:unreferenced_term_removed"
    truncated = "pitfalls:array_truncated"
    case["attempts"][0] = _attempt(
        0, success=False, repair_triggered=True, repair_reasons=[unreferenced, unreferenced],
    )
    case["attempts"].append(_attempt(0, attempt=2, repair_triggered=True, repair_reasons=[unreferenced, truncated]))

    _run_mock()

    report = _read_report(report_dir)
    assert report["summary"]["repair_reason_counts"] == {unreferenced: 2, truncated: 1}
    assert report["counts"]["stages_silently_repaired"] == report["counts"]["stages_retried"] == 1


def test_mock_smoke_aggregates_stage_outcomes_and_real_request_costs(mock_evaluation, report_dir):
    first, second, *_ = mock_evaluation.values()
    first["attempts"][0].update(repair_triggered=True, completion_tokens=160, prompt_tokens=100, cache_hit_tokens=80)
    second["attempts"][0] = _attempt(
        0, success=False, error_code="invalid_stage_content", completion_tokens=200,
        prompt_tokens=400, cache_hit_tokens=200,
    )
    second["attempts"].append(_attempt(0, attempt=2))

    output = StringIO()
    _run_mock(stdout=output)

    report = _read_report(report_dir)
    metrics = report["metrics"]
    stage_total = sum(len(result["expected_stage_kinds"]) for result in mock_evaluation.values())
    assert len(mock_evaluation) == 12
    assert metrics["stage_count_match_rate"] == metrics["primitive_hit_rate"] == metrics["final_success_rate"] == 1
    assert metrics["truncation_count"] == metrics["empty_shell_count"] == 0
    assert metrics["first_pass_rate"] == pytest.approx((stage_total - 2) / stage_total)
    assert metrics["silent_repair_rate"] == metrics["stage_retry_rate"] == pytest.approx(1 / stage_total)
    assert metrics["mean_stage_tokens"] == pytest.approx((100 * stage_total + 260) / stage_total)
    assert metrics["mean_stage_input_tokens"] == pytest.approx((200 * stage_total + 300) / stage_total)
    assert metrics["prefix_cache_hit_rate"] == pytest.approx((50 * stage_total + 230) / (200 * stage_total + 300))
    assert metrics["mean_ttft_ms"] == 30
    assert metrics["mean_first_stage_ms"] == 250
    assert report["gate_failures"] == []
    assert "最终成功率 | 100.0%" in output.getvalue()
    assert "平均首幕 TTFT | 30.0 ms" in output.getvalue()


def test_missing_provider_usage_stays_unavailable_in_report(mock_evaluation, report_dir):
    for result in mock_evaluation.values():
        for attempt in result["attempts"]:
            attempt.update(ttft_ms=None, completion_tokens=None, prompt_tokens=None, cache_hit_tokens=None)

    _run_mock()

    report = _read_report(report_dir)
    for metric in ("mean_ttft_ms", "mean_stage_tokens", "mean_stage_input_tokens", "prefix_cache_hit_rate"):
        assert report["metrics"][metric] is None
        assert report["metric_samples"][metric] == 0


def test_baseline_marks_regressions_in_both_metric_directions(
    mock_evaluation, report_dir, tmp_path,
):
    _run_mock()
    baseline = _read_report(report_dir)
    baseline["metrics"].update(
        mean_ttft_ms=20,
        mean_stage_tokens=200,
        prefix_cache_hit_rate=0.4,
        final_success_rate=0.95,
    )
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    for path in report_dir.glob("*.json"):
        path.unlink()

    output = StringIO()
    _run_mock("--baseline", str(baseline_path), "--force-color", stdout=output)

    report = _read_report(report_dir)
    deltas = {entry["metric"]: entry for entry in report["baseline_regressions"]}
    assert set(deltas) == {"mean_ttft_ms", "prefix_cache_hit_rate"}
    assert deltas["mean_ttft_ms"]["delta"] == 10
    assert deltas["prefix_cache_hit_rate"]["delta"] == pytest.approx(-0.15)
    assert report["gate_failures"] == []
    assert "\x1b[31" in output.getvalue()


@pytest.mark.parametrize("truncated", [False, True])
def test_cli_failing_gate_returns_exit_one_and_saves_report(mock_evaluation, report_dir, truncated):
    first = next(iter(mock_evaluation.values()))
    if truncated:
        first["attempts"][0] = _attempt(0, success=False, truncated=True, error_code="truncated_length")
        first["attempts"].append(_attempt(0, attempt=2))
        failed_metric = "truncation_count"
    else:
        first.update(returned_stage_kinds=[], empty_shell=True, failure_reason="invalid_stage_content")
        failed_metric = "final_success_rate"

    command = golden.Command(stdout=StringIO(), stderr=StringIO())
    with pytest.raises(SystemExit) as exc_info:
        command.run_from_argv(["manage.py", "eval_micro_lesson_golden", "--concurrency", "1"])

    assert exc_info.value.code == 1
    report = _read_report(report_dir)
    metrics = report["metrics"]
    assert failed_metric in report["gate_failures"]
    if truncated:
        assert metrics["final_success_rate"] == 1
        assert metrics["truncation_count"] == 1
    else:
        assert metrics["stage_count_match_rate"] == metrics["final_success_rate"] == pytest.approx(11 / 12)
        stage_total = sum(len(result["expected_stage_kinds"]) for result in mock_evaluation.values())
        assert metrics["primitive_hit_rate"] == pytest.approx(1 - len(first["expected_stage_kinds"]) / stage_total)
        assert metrics["empty_shell_count"] == 1
