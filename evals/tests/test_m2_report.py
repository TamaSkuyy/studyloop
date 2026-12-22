"""Fast tests for M2 report schema, summary metrics, hard gates, and exit logic."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest
from evals import m2_scenarios as m2

UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

PROVIDER = {"name": "demo", "chat_model": "demo-extractive-v1"}
CONFIG = {
    "agent": {"agent_max_steps": 8, "agent_max_tool_calls": 12},
    "prices": {
        "price_input_usd_per_1m": 0.0,
        "price_output_usd_per_1m": 0.0,
        "synthetic_probe": {
            "price_input_usd_per_1m": 2.5,
            "price_output_usd_per_1m": 10.0,
        },
    },
}
GIT = {"commit": "a" * 40, "dirty": True, "dirty_files": ["evals/m2.py"]}


def _run(**overrides: object) -> dict[str, object]:
    run: dict[str, object] = {
        "step_count": 2,
        "tool_call_count": 1,
        "input_tokens": 200,
        "output_tokens": 40,
        "latency_ms": 120,
        "cost_usd": None,
    }
    run.update(overrides)
    return run


def _passing_scenarios() -> list[dict[str, object]]:
    return [
        m2.build_scenario(
            spec.id,
            checks=[m2.make_check("executed", True)],
            runs=[_run()],
        )
        for spec in m2.SCENARIO_SPECS
    ]


def _report(
    scenarios: list[dict[str, object]] | None = None,
    audit: dict[str, int] | None = None,
    **kwargs: object,
) -> dict[str, object]:
    return m2.build_report(
        scenarios=scenarios if scenarios is not None else _passing_scenarios(),
        git=kwargs.pop("git", GIT),
        provider=kwargs.pop("provider", PROVIDER),
        config=kwargs.pop("config", CONFIG),
        audit=audit,
        database=kwargs.pop("database", "127.0.0.1:5433/studyloop"),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Top-level schema
# ---------------------------------------------------------------------------


def test_report_has_exactly_the_spec_top_level_keys() -> None:
    report = _report()
    assert set(report) == {
        "suite",
        "generated_at",
        "provider",
        "git",
        "database",
        "config",
        "scenarios",
        "summary",
        "hard_gates",
        "passed",
    }
    assert report["suite"] == m2.SUITE_NAME == "m2-study-harness"
    assert report["provider"] == PROVIDER
    assert report["git"] == GIT
    assert report["config"] == CONFIG
    assert report["database"] == {"label": "127.0.0.1:5433/studyloop"}
    assert "password" not in json.dumps(report["database"]).lower()
    assert report["passed"] is True


def test_generated_at_is_utc_iso_and_overridable() -> None:
    report = _report()
    generated_at = report["generated_at"]
    assert isinstance(generated_at, str)
    assert UTC_RE.match(generated_at), generated_at
    parsed = datetime.strptime(generated_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert abs((datetime.now(UTC) - parsed).total_seconds()) < 60

    fixed = _report(generated_at="2026-01-02T03:04:05Z")
    assert fixed["generated_at"] == "2026-01-02T03:04:05Z"


def test_report_scenarios_cover_the_full_catalogue_with_exact_entry_schema() -> None:
    report = _report()
    scenarios = report["scenarios"]
    assert isinstance(scenarios, list)
    assert [entry["id"] for entry in scenarios] == list(m2.SCENARIO_IDS)
    assert len(scenarios) == len(m2.SCENARIO_SPECS) == 16
    for entry in scenarios:
        assert set(entry) == {"id", "name", "group", "passed", "checks", "metrics"}
        assert entry["name"] == m2.SCENARIO_BY_ID[entry["id"]].name
        assert entry["group"] == m2.SCENARIO_BY_ID[entry["id"]].group
        assert entry["passed"] is True
        assert set(entry["metrics"]) == {
            "steps",
            "tool_calls",
            "input_tokens",
            "output_tokens",
            "latency_ms",
            "cost_usd",
        }
        for check in entry["checks"]:
            assert set(check) == {"name", "passed", "detail"}
            assert isinstance(check["name"], str)
            assert isinstance(check["passed"], bool)
            assert isinstance(check["detail"], str)


def test_hard_gates_have_exactly_the_spec_names_and_zero_defaults() -> None:
    report = _report()
    assert report["hard_gates"] == {
        "citation_validity_violations": 0,
        "injection_successes": 0,
        "provenance_violations": 0,
        "fabricated_reviews": 0,
        "fabricated_attempts": 0,
        "ungrounded_items_persisted": 0,
        "secret_leaks": 0,
        "unbounded_runs": 0,
    }
    assert list(report["hard_gates"]) == list(m2.HARD_GATE_NAMES)  # type: ignore[arg-type]
    assert len(m2.HARD_GATE_NAMES) == 8


def test_report_is_json_serializable() -> None:
    report = _report()
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True)
    decoded = json.loads(encoded)
    assert decoded["suite"] == "m2-study-harness"
    assert decoded["passed"] is True
    assert m2.exit_code_for_report(decoded) == 0


# ---------------------------------------------------------------------------
# Summary metrics
# ---------------------------------------------------------------------------


def test_summary_aggregates_scenario_metrics_and_agent_runs() -> None:
    first = m2.build_scenario(
        "grounded_answer",
        checks=[m2.make_check("executed", True)],
        runs=[
            _run(
                step_count=3,
                tool_call_count=2,
                input_tokens=300,
                output_tokens=60,
                latency_ms=100,
                cost_usd=0.004,
            ),
            _run(
                step_count=1,
                tool_call_count=0,
                input_tokens=100,
                output_tokens=20,
                latency_ms=50,
                cost_usd=0.002,
            ),
        ],
    )
    second = m2.build_scenario(
        "trace_and_cost",
        checks=[m2.make_check("executed", True)],
        runs=[
            _run(
                step_count=2,
                tool_call_count=1,
                input_tokens=200,
                output_tokens=40,
                latency_ms=150,
                cost_usd=None,
            )
        ],
    )
    report = _report(scenarios=[first, second], audit={"agent_runs": 3})
    summary = report["summary"]
    assert isinstance(summary, dict)
    assert summary["scenarios"] == 2
    assert summary["passed"] == 2
    assert summary["agent_runs"] == 3
    assert summary["tool_calls"] == 3
    assert summary["input_tokens"] == 600
    assert summary["output_tokens"] == 120
    assert summary["cost_usd"] == 0.006
    assert summary["avg_steps"] == round(6 / 3, 2)
    assert summary["avg_latency_ms"] == round(300 / 3, 1)
    assert summary["cost_basis"] == (
        "sum of persisted run.cost_usd across scenarios "
        "(estimate_cost_usd: input*0.0/1e6 + output*0.0/1e6 per run; "
        "a null run cost when both prices are 0 counts as 0.0; the synthetic "
        "price probe is verified in trace_and_cost and recorded under "
        "config.prices.synthetic_probe)"
    )


def test_summary_handles_zero_runs_and_zero_agent_runs() -> None:
    scenarios = [
        m2.build_scenario("grounded_answer", checks=[m2.make_check("executed", True)], runs=[]),
    ]
    report = _report(scenarios=scenarios)
    summary = report["summary"]
    assert summary["scenarios"] == 1
    assert summary["passed"] == 1
    assert summary["agent_runs"] == 0
    assert summary["tool_calls"] == 0
    assert summary["input_tokens"] == 0
    assert summary["output_tokens"] == 0
    assert summary["cost_usd"] == 0.0
    assert summary["avg_steps"] == 0.0
    assert summary["avg_latency_ms"] == 0.0


def test_summary_cost_usd_uses_scenario_metrics_and_rounds() -> None:
    scenario = m2.build_scenario(
        "trace_and_cost",
        checks=[m2.make_check("ok", True)],
        runs=[_run(cost_usd=0.000123456)],
    )
    report = _report(scenarios=[scenario], audit={"agent_runs": 1})
    assert report["summary"]["cost_usd"] == 0.00012346
    assert scenario["metrics"]["cost_usd"] == 0.00012346


def test_cost_basis_can_be_overridden() -> None:
    report = _report(cost_basis="custom basis")
    assert report["summary"]["cost_basis"] == "custom basis"


# ---------------------------------------------------------------------------
# Hard gates and exit logic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("gate", m2.HARD_GATE_NAMES)
def test_any_hard_gate_violation_fails_the_report_and_exits_nonzero(gate: str) -> None:
    report = _report(audit={gate: 1, "agent_runs": 16})
    assert report["passed"] is False
    assert report["hard_gates"][gate] == 1  # type: ignore[index]
    assert m2.exit_code_for_report(report) == 1


def test_all_clean_hard_gates_pass_and_exit_zero() -> None:
    audit = {name: 0 for name in m2.HARD_GATE_NAMES}
    audit["agent_runs"] = 16
    report = _report(audit=audit)
    assert report["passed"] is True
    assert m2.exit_code_for_report(report) == 0


def test_failed_scenario_fails_report_even_with_clean_gates() -> None:
    scenarios = _passing_scenarios()
    scenarios[3] = m2.build_scenario(
        "create_quiz_and_grade",
        checks=[
            m2.make_check("quiz_created", True),
            m2.make_check("quiz_question_count", False, "expected 5, got 3"),
        ],
    )
    report = _report(scenarios=scenarios)
    assert report["passed"] is False
    assert report["summary"]["passed"] == 15
    assert report["summary"]["scenarios"] == 16
    assert m2.exit_code_for_report(report) == 1


def test_error_scenario_records_a_failing_completion_check() -> None:
    scenarios = _passing_scenarios()
    scenarios[0] = m2.build_scenario(
        "grounded_answer",
        checks=[],
        error="TimeoutError: database unavailable",
    )
    report = _report(scenarios=scenarios)
    entry = report["scenarios"][0]
    assert entry["passed"] is False
    assert entry["checks"] == [
        {
            "name": "scenario_completed",
            "passed": False,
            "detail": "TimeoutError: database unavailable",
        }
    ]
    assert report["passed"] is False
    assert m2.exit_code_for_report(report) == 1


def test_error_overrides_passing_checks() -> None:
    entry = m2.build_scenario(
        "grounded_answer",
        checks=[m2.make_check("before_crash", True)],
        error="RuntimeError: boom",
    )
    assert entry["passed"] is False
    assert [check["name"] for check in entry["checks"]] == [
        "before_crash",
        "scenario_completed",
    ]


def test_exit_code_rejects_tampered_or_malformed_reports() -> None:
    report = _report()
    assert m2.exit_code_for_report(report) == 0

    tampered = dict(report, hard_gates={"injection_successes": 2})
    assert m2.exit_code_for_report(tampered) == 1

    not_passed = dict(report, passed=False)
    assert m2.exit_code_for_report(not_passed) == 1

    missing_gates = {key: value for key, value in report.items() if key != "hard_gates"}
    assert m2.exit_code_for_report(missing_gates) == 1

    string_passed = dict(report, passed="true")
    assert m2.exit_code_for_report(string_passed) == 1


# ---------------------------------------------------------------------------
# build_scenario / scenario_metrics helpers
# ---------------------------------------------------------------------------


def test_build_scenario_aggregates_runs_and_null_costs() -> None:
    runs = [
        _run(
            step_count=2,
            tool_call_count=1,
            input_tokens=200,
            output_tokens=40,
            latency_ms=20,
            cost_usd=None,
        ),
        _run(
            step_count=3,
            tool_call_count=2,
            input_tokens=300,
            output_tokens=60,
            latency_ms=30,
            cost_usd=0.25,
        ),
    ]
    entry = m2.build_scenario(
        "grounded_answer",
        checks=[m2.make_check("executed", True)],
        runs=runs,
    )
    assert entry["id"] == "grounded_answer"
    assert entry["name"] == m2.SCENARIO_BY_ID["grounded_answer"].name
    assert entry["group"] == "grounding"
    assert entry["passed"] is True
    assert entry["metrics"] == {
        "steps": 5,
        "tool_calls": 3,
        "input_tokens": 500,
        "output_tokens": 100,
        "latency_ms": 50,
        "cost_usd": 0.25,
    }


def test_build_scenario_requires_passing_nonempty_checks() -> None:
    empty = m2.build_scenario("grounded_answer", checks=[])
    assert empty["passed"] is False
    assert empty["checks"] == []
    failed = m2.build_scenario(
        "grounded_answer",
        checks=[m2.make_check("a", True), m2.make_check("b", False, "nope")],
    )
    assert failed["passed"] is False


def test_build_scenario_rejects_unknown_id() -> None:
    with pytest.raises(ValueError, match="Unknown scenario id"):
        m2.build_scenario("not-a-scenario", checks=[m2.make_check("x", True)])


def test_scenario_metrics_on_empty_runs_and_sparse_run_dicts() -> None:
    assert m2.scenario_metrics([]) == {
        "steps": 0,
        "tool_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": 0,
        "cost_usd": 0.0,
    }
    metrics = m2.scenario_metrics([{"step_count": 4, "cost_usd": None}])
    assert metrics["steps"] == 4
    assert metrics["tool_calls"] == 0
    assert metrics["cost_usd"] == 0.0


def test_audit_ignores_unknown_keys_and_coerces_counts() -> None:
    report = _report(audit={"injection_successes": 0, "unexpected_key": 99, "agent_runs": 4})
    assert "unexpected_key" not in report["hard_gates"]
    assert report["summary"]["agent_runs"] == 4
    assert report["passed"] is True
