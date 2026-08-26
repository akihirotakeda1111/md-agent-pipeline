from __future__ import annotations

from agent.classify import (
    FailureClass,
    classify_codex_failure,
    classify_output,
    classify_validation,
    is_codex_transport_error,
)
from agent.repair import can_attempt_repair
from agent.validation import ValidationRecord


def _record(**overrides: object) -> ValidationRecord:
    payload = {
        "task_id": "task-1",
        "command": "pytest tests",
        "argv": ("pytest", "tests"),
        "exit_code": 1,
        "stdout": "",
        "stderr": "AssertionError: expected 1",
        "duration_ms": 10,
        "timed_out": False,
        "denied": False,
    }
    payload.update(overrides)
    return ValidationRecord(**payload)  # type: ignore[arg-type]


def test_repairable_classification() -> None:
    assert classify_validation(_record()) is FailureClass.AGENT_REPAIRABLE
    assert (
        classify_output(stdout="", stderr="FAILED tests/test_x.py", binary="pytest", exit_code=1)
        is FailureClass.AGENT_REPAIRABLE
    )


def test_environment_classification() -> None:
    record = _record(stderr="Could not resolve host: pypi.org", argv=("python", "-m", "pip"))
    assert classify_validation(record) is FailureClass.ENVIRONMENT_FAILURE
    timeout = _record(timed_out=True, exit_code=None, stderr="validation timed out after 1s")
    assert classify_validation(timeout) is FailureClass.ENVIRONMENT_FAILURE
    dns = classify_output(
        stdout="",
        stderr="Error: getaddrinfo ENOTFOUND registry.npmjs.org",
        binary="npm",
        exit_code=1,
    )
    assert dns is FailureClass.ENVIRONMENT_FAILURE


def test_file_not_found_error_is_repairable_not_environment() -> None:
    stderr = (
        "Traceback (most recent call last):\n"
        '  File "<string>", line 1, in <module>\n'
        '  File "/opt/hostedtoolcache/Python/3.11.15/x64/lib/python3.11/pathlib.py", '
        "line 1058, in read_text\n"
        "FileNotFoundError: [Errno 2] No such file or directory: 'app/result.txt'\n"
    )
    record = _record(
        command="python -c assert Path('app/result.txt')...",
        argv=("python", "-c", "assert Path('app/result.txt').read_text() == 'PASS\\n'"),
        stderr=stderr,
    )
    assert classify_validation(record) is FailureClass.AGENT_REPAIRABLE
    assert (
        classify_output(stdout="", stderr=stderr, binary="python", exit_code=1)
        is FailureClass.AGENT_REPAIRABLE
    )


def test_codex_auth_failure_is_environment_failure() -> None:
    unauthorized = classify_output(
        stdout="",
        stderr="Error: 401 Unauthorized",
        binary="codex",
        exit_code=1,
    )
    assert unauthorized is FailureClass.ENVIRONMENT_FAILURE
    missing_bearer = classify_output(
        stdout="",
        stderr="Missing bearer token",
        binary="codex",
        exit_code=1,
    )
    assert missing_bearer is FailureClass.ENVIRONMENT_FAILURE
    missing_key = classify_codex_failure(
        stdout="",
        stderr="",
        exit_code=1,
        api_key_present=False,
    )
    assert missing_key is FailureClass.ENVIRONMENT_FAILURE


def test_codex_stream_disconnect_is_environment_failure() -> None:
    disconnected = classify_output(
        stdout='{"type":"error","message":"stream disconnected before completion"}',
        stderr="",
        binary="codex",
        exit_code=1,
    )
    assert disconnected is FailureClass.ENVIRONMENT_FAILURE
    assert (
        classify_codex_failure(
            stdout="",
            stderr="stream disconnected before completion: Transport error: network error",
            exit_code=1,
        )
        is FailureClass.ENVIRONMENT_FAILURE
    )


def test_is_codex_transport_error_only_matches_stream_disconnect() -> None:
    assert is_codex_transport_error(
        stdout='{"type":"error","message":"stream disconnected before completion"}',
        stderr="",
    )
    assert is_codex_transport_error(
        stdout="",
        stderr="stream disconnected before completion: Transport error: network error",
    )
    assert not is_codex_transport_error(stdout="", stderr="401 Unauthorized")
    assert not is_codex_transport_error(
        stdout="stream disconnected before completion",
        stderr="401 Unauthorized",
    )
    assert not is_codex_transport_error(stdout="", stderr="Missing bearer token")
    assert not is_codex_transport_error(stdout="", stderr="sandbox denied")
    assert not is_codex_transport_error(stdout="", stderr="SCOPE_VIOLATION: specs/x.md")


def test_escalation_classification() -> None:
    denied = _record(denied=True, deny_reason="forbidden command: terraform", exit_code=None)
    assert classify_validation(denied) is FailureClass.ESCALATION_REQUIRED
    unknown = classify_output(stdout="mystery", stderr="", binary="unknown-tool", exit_code=3)
    assert unknown is FailureClass.ESCALATION_REQUIRED


def test_retry_increment_and_limit() -> None:
    assert can_attempt_repair(3, 0) is True
    assert can_attempt_repair(3, 2) is True
    assert can_attempt_repair(3, 3) is False
    assert can_attempt_repair(1, 1) is False
