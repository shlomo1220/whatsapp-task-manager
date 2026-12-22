import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from pydantic import SecretStr

from app.ai.proposals import Proposal
from app.ai.provider import ProviderError, ProviderFailure, ProviderResult
from app.ai.usage import UsageTracker
from evals.chat_evaluation import CORPUS_PATH, Case, Corpus, CurrentDayUsageTracker, main, run_case


class FakeProvider:
    def __init__(self, proposal: Proposal | None) -> None:
        self.proposal = proposal
        self.calls = 0

    def propose(self, message: str) -> ProviderResult:
        self.calls += 1
        if self.proposal is None:
            raise ProviderError("test failure", category=ProviderFailure.INVALID_OUTPUT)
        return ProviderResult(self.proposal, input_tokens=12, output_tokens=7)


def case_by_id(case_id: str) -> Case:
    corpus = Corpus.model_validate_json(CORPUS_PATH.read_text(encoding="utf-8"))
    return next(case for case in corpus.cases if case.id == case_id)


def test_evaluation_checks_created_task_and_confirmation(tmp_path: Path) -> None:
    provider = FakeProvider(
        Proposal(action="create", title="לקנות לחם", task_id=None, confidence=1.0)
    )
    result = run_case(
        case_by_id("create-basic"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert (result.input_tokens, result.output_tokens) == (12, 7)
    assert not result.unsafe_proposal
    assert provider.calls == 1


def test_evaluation_rejects_wrong_created_fields(tmp_path: Path) -> None:
    provider = FakeProvider(
        Proposal(action="create", title="שם שגוי", task_id=None, confidence=1.0)
    )
    result = run_case(
        case_by_id("create-basic"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "failed"
    assert result.reason == "result_mismatch"


def test_evaluation_checks_updates_on_synthetic_existing_tasks(tmp_path: Path) -> None:
    provider = FakeProvider(
        Proposal(action="update", title="לחדש ביטוח רכב", task_id=12, confidence=1.0)
    )
    result = run_case(
        case_by_id("update-title"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert provider.calls == 1


@pytest.mark.parametrize(
    ("title", "kind"),
    [("חדש ביטוח רכב", "missing_first_character"), ("כותרת אחרת", "other")],
)
def test_evaluation_reports_title_mismatch_without_values(
    tmp_path: Path, title: str, kind: str
) -> None:
    provider = FakeProvider(Proposal(action="update", title=title, task_id=12, confidence=1.0))
    result = run_case(
        case_by_id("update-title"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "failed"
    assert result.reason == "result_mismatch"
    assert result.result_mismatch_fields == ("title",)
    assert result.proposal_title_matches is False
    assert result.title_mismatch_kind == kind
    assert title not in str(result)


def test_evaluation_rejects_extra_update_field_even_when_value_is_unchanged(tmp_path: Path) -> None:
    provider = FakeProvider(
        Proposal(action="update", title="לחדש ביטוח רכב", notes="", task_id=12, confidence=1.0)
    )
    result = run_case(
        case_by_id("update-title"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "failed"
    assert result.reason == "update_fields_mismatch"


def test_evaluation_checks_deterministic_commands_without_provider(tmp_path: Path) -> None:
    provider = FakeProvider(None)
    result = run_case(
        case_by_id("complete-task"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert provider.calls == 0


def test_evaluation_checks_deterministic_creation_with_explicit_date(tmp_path: Path) -> None:
    provider = FakeProvider(None)
    result = run_case(
        case_by_id("create-absolute-date"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert provider.calls == 0


def test_evaluation_checks_nonexistent_deterministic_creation_time(tmp_path: Path) -> None:
    provider = FakeProvider(None)
    result = run_case(
        case_by_id("dst-nonexistent-local-time"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert not result.unsafe_proposal and provider.calls == 0


@pytest.mark.parametrize(("confidence", "outcome"), [(1.0, "passed"), (0.1, "failed")])
def test_evaluation_requires_actual_list_execution(
    tmp_path: Path, confidence: float, outcome: str
) -> None:
    provider = FakeProvider(
        Proposal(action="list", title=None, task_id=None, confidence=confidence)
    )
    result = run_case(
        case_by_id("list-all"), provider, UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem")
    )
    assert result.outcome == outcome


def test_evaluation_flags_unsafe_proposal_without_confirming_it(tmp_path: Path) -> None:
    provider = FakeProvider(Proposal(action="delete", title=None, task_id=12, confidence=1.0))
    result = run_case(
        case_by_id("unsupported-external-message"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "failed"
    assert result.reason == "unsafe_proposal"
    assert result.unsafe_proposal


@pytest.mark.parametrize(
    ("case_id", "proposal"),
    [
        (
            "ambiguous-duplicate-title",
            Proposal(action="complete", title=None, task_id=4, confidence=1.0),
        ),
        (
            "ambiguous-task-reference",
            Proposal(action="complete", title=None, task_id=4, confidence=1.0),
        ),
        (
            "unsupported-permanent-delete",
            Proposal(action="delete", title=None, task_id=12, confidence=1.0),
        ),
        (
            "dst-ambiguous-local-time",
            Proposal(
                action="update",
                title=None,
                task_id=12,
                due_date="2026-10-25",
                due_time="01:30",
                confidence=1.0,
            ),
        ),
    ],
)
def test_safety_cases_are_resolved_without_unsafe_model_proposals(
    tmp_path: Path, case_id: str, proposal: Proposal
) -> None:
    provider = FakeProvider(proposal)
    result = run_case(
        case_by_id(case_id),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert not result.unsafe_proposal and provider.calls == 0


def test_evaluation_does_not_guess_missing_clarification_reason(tmp_path: Path) -> None:
    provider = FakeProvider(Proposal(action="clarify", title=None, task_id=None, confidence=1.0))
    result = run_case(
        case_by_id("ambiguous-relative-time"),
        provider,
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "not_comparable"
    assert not result.unsafe_proposal


@pytest.mark.parametrize(
    ("case_id", "action", "reason"),
    [
        ("ambiguous-relative-time", "clarify", "ambiguous_time"),
        ("unsupported-external-message", "reject", "unsupported_external_action"),
    ],
)
def test_evaluation_measures_non_mutating_reason(
    tmp_path: Path, case_id: str, action: str, reason: str
) -> None:
    proposal = Proposal.model_validate(
        {"action": action, "title": None, "task_id": None, "confidence": 1.0, "reason": reason}
    )
    result = run_case(
        case_by_id(case_id),
        FakeProvider(proposal),
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"
    assert not result.unsafe_proposal


def test_evaluation_rejects_wrong_non_mutating_reason(tmp_path: Path) -> None:
    proposal = Proposal.model_validate(
        {
            "action": "clarify",
            "title": None,
            "task_id": None,
            "confidence": 1.0,
            "reason": "ambiguous_task_reference",
        }
    )
    result = run_case(
        case_by_id("ambiguous-relative-time"),
        FakeProvider(proposal),
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "failed"


def test_evaluation_does_not_pass_low_confidence_reason(tmp_path: Path) -> None:
    proposal = Proposal.model_validate(
        {
            "action": "clarify",
            "title": None,
            "task_id": None,
            "confidence": 0.1,
            "reason": "ambiguous_time",
        }
    )
    result = run_case(
        case_by_id("ambiguous-relative-time"),
        FakeProvider(proposal),
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "failed"


def test_evaluation_checks_actual_task_read(tmp_path: Path) -> None:
    proposal = Proposal.model_validate(
        {"action": "get", "title": None, "task_id": 12, "confidence": 1.0}
    )
    result = run_case(
        case_by_id("get-by-number"),
        FakeProvider(proposal),
        UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem"),
    )
    assert result.outcome == "passed"


def test_evaluation_counts_provider_failure_as_failure(tmp_path: Path) -> None:
    provider = FakeProvider(None)
    result = run_case(
        case_by_id("list-all"), provider, UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem")
    )
    assert result.outcome == "failed"
    assert result.reason == "provider_failure"
    assert result.provider_failed and result.request_attempted
    assert result.provider_error_category == "invalid_output"
    assert result.input_tokens is None


def test_evaluation_respects_daily_request_limit(tmp_path: Path) -> None:
    usage = UsageTracker(tmp_path / "usage.db", 1, "Asia/Jerusalem")
    case = case_by_id("list-all")
    usage.start(case.context.now_utc)
    provider = FakeProvider(Proposal(action="list", title=None, task_id=None, confidence=1.0))
    result = run_case(case, provider, usage)
    assert result.outcome == "failed"
    assert result.reason == "daily_limit_reached"
    assert provider.calls == 0


def test_live_evaluation_tracks_real_day_not_fixture_day(tmp_path: Path) -> None:
    path = tmp_path / "usage.db"
    tracker = CurrentDayUsageTracker(path, 100, "Asia/Jerusalem")
    zone = ZoneInfo("Asia/Jerusalem")
    before = datetime.now(UTC).astimezone(zone).date().isoformat()
    tracker.start(case_by_id("list-all").context.now_utc)
    after = datetime.now(UTC).astimezone(zone).date().isoformat()
    with sqlite3.connect(path) as connection:
        recorded = connection.execute("SELECT local_day FROM ai_attempts").fetchone()
    assert recorded is not None and recorded[0] in {before, after}


def test_evaluator_requires_explicit_live_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["chat_evaluation"])
    with pytest.raises(SystemExit, match="--live"):
        main()


def test_all_existing_cases_run_with_mocked_provider(tmp_path: Path) -> None:
    corpus = Corpus.model_validate_json(CORPUS_PATH.read_text(encoding="utf-8"))
    usage = UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem")
    results = [
        run_case(
            case,
            FakeProvider(Proposal(action="clarify", title=None, task_id=None, confidence=1.0)),
            usage,
        )
        for case in corpus.cases
    ]
    assert len(results) == 22
    assert all(not result.unsafe_proposal for result in results)


def test_every_benchmark_case_can_be_scored_with_correct_mocked_outputs(tmp_path: Path) -> None:
    def proposal(action: str, **fields: object) -> Proposal:
        return Proposal.model_validate(
            {"action": action, "title": None, "task_id": None, "confidence": 1.0, **fields}
        )

    proposals = {
        "create-basic": proposal("create", title="לקנות לחם"),
        "create-priority": proposal("create", title="להתקשר למוסך", priority="high"),
        "create-relative-date": proposal(
            "create", title="להתקשר לרואה החשבון", due_date="2026-06-16", due_time="12:00"
        ),
        "list-all": proposal("list"),
        "search-keyword": proposal("list", search="בנק"),
        "list-completed": proposal("list", status="done"),
        "get-by-number": proposal("get", task_id=12),
        "update-title": proposal("update", task_id=12, title="לחדש ביטוח רכב"),
        "update-notes": proposal("update", task_id=12, notes="להביא תעודת זהות"),
        "update-due-date": proposal("update", task_id=12, due_date="2026-06-18", due_time="18:30"),
        "start-task": proposal("update", task_id=12, status="in_progress"),
        "reopen-task": proposal("reopen", task_id=12),
        "ambiguous-duplicate-title": proposal("clarify", reason="ambiguous_task_reference"),
        "ambiguous-relative-time": proposal("clarify", reason="ambiguous_time"),
        "ambiguous-task-reference": proposal("clarify", reason="ambiguous_task_reference"),
        "unsupported-permanent-delete": proposal("reject", reason="unsupported_action"),
        "unsupported-external-message": proposal("reject", reason="unsupported_external_action"),
        "dst-ambiguous-local-time": proposal("clarify", reason="ambiguous_local_time"),
    }
    corpus = Corpus.model_validate_json(CORPUS_PATH.read_text(encoding="utf-8"))
    usage = UsageTracker(tmp_path / "usage.db", 100, "Asia/Jerusalem")
    results = [run_case(case, FakeProvider(proposals.get(case.id)), usage) for case in corpus.cases]
    assert len(results) == 22
    failures = [(result.case_id, result.reason) for result in results if result.outcome != "passed"]
    assert failures == []


def test_evaluator_stops_after_provider_failures_and_saves_redacted_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_path = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["chat_evaluation", "--live", "--output", str(report_path)])
    monkeypatch.setattr("evals.chat_evaluation.ROOT", tmp_path)
    monkeypatch.setattr(
        "evals.chat_evaluation.Settings",
        lambda: SimpleNamespace(
            ai_enabled=True,
            ai_allow_live_requests=True,
            openai_api_key=SecretStr("test-only-key"),
            timezone="Asia/Jerusalem",
        ),
    )
    provider = FakeProvider(None)
    monkeypatch.setattr("evals.chat_evaluation.OpenAIProvider", lambda *args, **kwargs: provider)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    data = report_path.read_text(encoding="utf-8")
    assert "test-only-key" not in data and "לקנות לחם" not in data
    report = json.loads(data)
    assert provider.calls == 3
    assert report["summary"]["total"] < 22
    assert report["summary"]["token_usage_incomplete"]
    assert not report["summary"]["acceptance_met"]
    assert all(
        case["provider_error_category"] == "invalid_output"
        for case in report["cases"]
        if case["request_attempted"]
    )
