import json
from pathlib import Path

import pytest

from app.ai.contracts import MAX_MODEL_OUTPUT_BYTES, InvalidModelOutput, validate_model_output


def encode(action: str, arguments: dict[str, object], confidence: object = 0.95) -> bytes:
    return json.dumps({"action": action, "arguments": arguments, "confidence": confidence}).encode()


def test_evaluation_cases_match_action_contract() -> None:
    corpus_path = Path(__file__).resolve().parents[1] / "evals" / "hebrew_task_cases.json"
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    for case in corpus["cases"]:
        expected = case["expected"]
        result = validate_model_output(
            encode(expected["action"], expected["arguments"]), minimum_confidence=0.9
        )
        assert result.action == expected["action"], case["id"]


@pytest.mark.parametrize(
    ("raw", "minimum_confidence"),
    [
        (b"not json", 0.9),
        (b"x" * (MAX_MODEL_OUTPUT_BYTES + 1), 0.9),
        (
            b'{"action":"get_task","action":"complete_task","arguments":{"task_id":1},"confidence":1}',
            0.9,
        ),
        (b'{"action":"get_task","arguments":{"task_id":1},"confidence":NaN}', 0.9),
        (encode("delete_task", {"task_id": 1}), 0.9),
        (encode("get_task", {"task_id": "1"}), 0.9),
        (encode("get_task", {"task_id": 0}), 0.9),
        (encode("get_task", {"task_id": True}), 0.9),
        (encode("get_task", {"task_id": 1, "sql": "DROP TABLE tasks"}), 0.9),
        (encode("update_task", {"task_id": 1, "patch": {}}), 0.9),
        (encode("update_task", {"task_id": 1, "patch": {"title": None}}), 0.9),
        (encode("update_task", {"task_id": 1, "patch": {"status": "invalid"}}), 0.9),
        (encode("get_task", {"task_id": 1}, 0.89), 0.9),
        (encode("get_task", {"task_id": 1}, "0.95"), 0.9),
        (encode("get_task", {"task_id": 1}, None), 0.9),
        (
            encode(
                "create_task",
                {"title": "משימה", "notes": "", "priority": "normal", "due_at": "2026-01-01"},
            ),
            0.9,
        ),
    ],
)
def test_unsafe_or_invalid_output_is_rejected(raw: bytes, minimum_confidence: float) -> None:
    with pytest.raises(InvalidModelOutput):
        validate_model_output(raw, minimum_confidence=minimum_confidence)


def test_invalid_confidence_threshold_is_rejected() -> None:
    with pytest.raises(ValueError, match="minimum_confidence"):
        validate_model_output(b"{}", minimum_confidence=float("nan"))


def test_errors_do_not_expose_model_output() -> None:
    raw = b'{"action":"private user text","confidence":1}'
    with pytest.raises(InvalidModelOutput) as error:
        validate_model_output(raw, minimum_confidence=0.9)
    assert "private user text" not in str(error.value)
