from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from agent.codex_runner import ProcessResult
from agent.config import load_config
from agent.cycle import (
    CODEX_TRANSPORT_RETRY_LIMIT,
    CODEX_TRANSPORT_RETRY_MAX,
    run_final_verification,
    run_task_cycle,
)
from agent.errors import AgentError
from agent.gitutil import capture_snapshot, collect_changes
from agent.spec import parse_spec
from agent.state import ExecutionStatus, new_execution_state
from agent.workunit import run_work_unit

PYTHON_COMMAND = Path(sys.executable).name

SPEC_TEMPLATE = """---
schema_version: 1
id: cycle-demo
title: Cycle Demo
status: PENDING
base_branch: main
target_branch: feature/cycle
allowed_paths:
  - src/**
forbidden_paths:
  - specs/**
  - .agent/**
repair_attempt_limit: {limit}
review_attempt_limit: 1
---

# Objective

Write src/app.py.

# Non-Goals

No extra frameworks.

# Forbidden Actions

Do not edit specs.

# Architecture Invariants

Keep changes in src.

# Tasks

## task-1: Write app

### Requirement

Create src/app.py with ok.

### Acceptance Criteria

- File exists.

### Validation

```text
{python_command} check_app.py
```

{extra_tasks}# Final Verification

```text
{python_command} check_app.py
```
"""

TASK_2_BLOCK = """## task-2: Write extra

depends_on: task-1

### Requirement

Create src/extra.py with ok.

### Acceptance Criteria

- File exists.

### Validation

```text
{python_command} check_extra.py
```

"""


def _git(repo: Path, *args: str) -> None:
    completed = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0, completed.stderr


def _init_repo(tmp_path: Path, *, limit: int = 2) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "phase4@example.com")
    _git(repo, "config", "user.name", "Phase4")
    (repo / "check_app.py").write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "path = Path('src/app.py')\n"
        "sys.exit(0 if path.is_file() and path.read_text() == 'ok\\n' else 1)\n",
        encoding="utf-8",
    )
    spec_path = repo / "spec.md"
    spec_path.write_text(
        SPEC_TEMPLATE.format(limit=limit, python_command=PYTHON_COMMAND, extra_tasks=""),
        encoding="utf-8",
    )
    _git(repo, "add", "check_app.py", "spec.md")
    _git(repo, "commit", "-m", "init")
    return repo, spec_path


def _init_two_task_repo(tmp_path: Path, *, limit: int = 2) -> tuple[Path, Path]:
    repo, root_spec = _init_repo(tmp_path, limit=limit)
    spec_dir = repo / "specs" / "tasks"
    spec_dir.mkdir(parents=True)
    spec_path = spec_dir / "cycle-demo.md"
    (repo / "check_extra.py").write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "path = Path('src/extra.py')\n"
        "sys.exit(0 if path.is_file() and path.read_text() == 'ok\\n' else 1)\n",
        encoding="utf-8",
    )
    spec_path.write_text(
        SPEC_TEMPLATE.format(
            limit=limit,
            python_command=PYTHON_COMMAND,
            extra_tasks=TASK_2_BLOCK.format(python_command=PYTHON_COMMAND),
        ),
        encoding="utf-8",
    )
    root_spec.unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "two tasks")
    return repo, spec_path


def _write_extra(cwd: str) -> None:
    dest = Path(cwd) / "src" / "extra.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("ok\n", encoding="utf-8")


def _env() -> dict[str, str]:
    python_dir = str(Path(sys.executable).parent)
    path = os.environ.get("PATH", "")
    if python_dir not in path.split(os.pathsep):
        path = python_dir + os.pathsep + path
    env = {"PATH": path}
    if os.environ.get("PATHEXT"):
        env["PATHEXT"] = os.environ["PATHEXT"]
    if os.environ.get("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


def _write_ok(cwd: str) -> None:
    dest = Path(cwd) / "src" / "app.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("ok\n", encoding="utf-8")


def _stream_disconnect_output(
    thread_id: str | None = "0199a213-81c0-7800-8aa1-bbab2a035a53",
) -> str:
    events = []
    if thread_id is not None:
        events.append({"type": "thread.started", "thread_id": thread_id})
    events.append(
        {
            "type": "error",
            "message": "stream disconnected before completion: Transport error: network error",
        }
    )
    return "".join(json.dumps(event) + "\n" for event in events)


def _codex_count(events: list[tuple[str, dict[str, str]]]) -> int:
    return sum(1 for kind, _ in events if kind == "codex")


def _assert_gap_without_key(
    events: list[tuple[str, dict[str, str]]], start: int, end: int | None = None
) -> None:
    gap = events[start:end]
    assert {kind for kind, _ in gap} >= {"git", "validation"}
    assert all("CODEX_API_KEY" not in env for _, env in gap)


def test_collects_untracked_and_deleted_and_renamed(tmp_path: Path) -> None:
    repo, _ = _init_repo(tmp_path)
    snapshot = capture_snapshot(repo)
    assert snapshot.dirty is False
    (repo / "src").mkdir()
    (repo / "src" / "new.py").write_text("n\n", encoding="utf-8")
    (repo / "src" / "old.py").write_text("o\n", encoding="utf-8")
    _git(repo, "add", "src/old.py")
    _git(repo, "commit", "-m", "old")
    snapshot = capture_snapshot(repo)
    (repo / "src" / "old.py").unlink()
    (repo / "src" / "renamed.py").write_text("o\n", encoding="utf-8")
    _git(repo, "add", "-A")
    changes = collect_changes(repo, snapshot.base_sha)
    paths = {change.path for change in changes}
    assert "src/new.py" in paths
    assert "src/renamed.py" in paths or "src/old.py" in paths


def test_cycle_success_with_mock_codex(tmp_path: Path) -> None:
    repo, spec_path = _init_repo(tmp_path)

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        _write_ok(cwd)
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "TASK_COMPLETED"
    assert result.state.state is ExecutionStatus.TASK_COMPLETED
    assert result.base_sha
    assert result.scope is not None
    assert result.scope.allowed is True
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "ok\n"


def test_cycle_scope_violation_does_not_complete(tmp_path: Path) -> None:
    repo, spec_path = _init_repo(tmp_path)

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        dest = Path(cwd) / "specs" / "leaked.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("nope\n", encoding="utf-8")
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "SCOPE_VIOLATION"
    assert result.state.state is ExecutionStatus.SCOPE_VIOLATION
    assert result.scope is not None
    assert "specs/leaked.md" in result.scope.violation_paths


def test_cycle_repairs_then_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, spec_path = _init_repo(tmp_path, limit=2)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    events: list[tuple[str, dict[str, str]]] = []
    real_run = subprocess.run

    def fake_child_run(*args: object, **kwargs: object):
        env = kwargs.get("env")
        assert env is not None
        copied = dict(env)  # type: ignore[arg-type]
        kind = "git" if args and args[0] and args[0][0] == "git" else "validation"  # type: ignore[index]
        events.append((kind, copied))
        return real_run(*args, **kwargs)

    monkeypatch.setattr("agent.gitutil.subprocess.run", fake_child_run)
    monkeypatch.setattr("agent.validation.subprocess.run", fake_child_run)

    def executor(
        command: list[str], *, cwd: str, env: dict[str, str], stdin: str, **_kwargs: object
    ) -> ProcessResult:
        events.append(("codex", dict(env)))
        dest = Path(cwd) / "src" / "app.py"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("ok\n" if _codex_count(events) > 2 else "bad\n", encoding="utf-8")
        assert "implementation engine" in stdin or "repairing" in stdin.lower()
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "TASK_COMPLETED"
    assert result.repair_attempts == 2
    kinds = [kind for kind, _ in events]
    assert kinds.count("codex") == 3
    first = kinds.index("codex")
    second = kinds.index("codex", first + 1)
    third = kinds.index("codex", second + 1)
    assert events[:first]
    assert all(kind == "git" and "CODEX_API_KEY" not in env for kind, env in events[:first])
    assert "CODEX_API_KEY" in events[first][1]
    _assert_gap_without_key(events, first + 1, second)
    assert "CODEX_API_KEY" in events[second][1]
    _assert_gap_without_key(events, second + 1, third)
    assert "CODEX_API_KEY" in events[third][1]
    _assert_gap_without_key(events, third + 1)
    assert "CODEX_API_KEY" not in os.environ


def test_cycle_hits_repair_limit(tmp_path: Path) -> None:
    repo, spec_path = _init_repo(tmp_path, limit=1)
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        dest = Path(cwd) / "src" / "app.py"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("bad\n", encoding="utf-8")
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "ESCALATED"
    assert result.state.state is ExecutionStatus.ESCALATED
    assert result.repair_attempts == 1
    assert result.failure_class.value == "AGENT_REPAIRABLE"
    assert result.code == "REPAIR_ATTEMPT_LIMIT"
    assert result.message == "repair_attempt_limit reached"
    assert calls["n"] == 2


def test_environment_failure_is_not_repaired(tmp_path: Path) -> None:
    repo, spec_path = _init_repo(tmp_path)
    spec = parse_spec(spec_path)
    check = repo / "check_app.py"
    check.write_text(
        "import sys\nprint('Could not resolve host: pypi.org', file=sys.stderr)\nsys.exit(1)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "check_app.py")
    _git(repo, "commit", "-m", "env fail")
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        _write_ok(cwd)
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "FAILED"
    assert result.failure_class is not None
    assert result.failure_class.value == "ENVIRONMENT_FAILURE"
    assert calls["n"] == 1


def test_cycle_repairs_file_not_found_after_codex_noop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, spec_path = _init_repo(tmp_path, limit=1)
    (repo / "check_app.py").write_text(
        "from pathlib import Path\nprint(Path('src/app.py').read_text(encoding='utf-8'))\n",
        encoding="utf-8",
    )
    _git(repo, "add", "check_app.py")
    _git(repo, "commit", "-m", "file-not-found validation")
    calls = {"n": 0}

    def executor(command: list[str], *, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        last_message = Path(command[command.index("--output-last-message") + 1])
        if calls["n"] == 1:
            last_message.write_text(
                "Inspected repository; no changes required.\n",
                encoding="utf-8",
            )
            return ProcessResult(0, "", "")
        _write_ok(cwd)
        last_message.write_text("Created src/app.py\n", encoding="utf-8")
        return ProcessResult(0, "", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "TASK_COMPLETED"
    assert result.repair_attempts == 1
    assert calls["n"] == 2
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "ok\n"
    emitted = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("{") and "codex.diagnostic" in line
    ]
    assert emitted
    first = emitted[0]
    assert first["exit_code"] == 0
    assert first["changed_paths"] == []
    assert first["stage"] == "implementation"
    assert "no changes required" in first["final_message"]


def test_final_verification_success_and_failure(tmp_path: Path) -> None:
    repo, spec_path = _init_repo(tmp_path)
    spec = parse_spec(spec_path)
    env = _env()
    failed = run_final_verification(spec, repo_root=repo, env=env)
    assert failed[0].passed is False
    _write_ok(str(repo))
    passed = run_final_verification(spec, repo_root=repo, env=env)
    assert passed[0].passed is True


def test_dirty_worktree_is_fail_closed(tmp_path: Path) -> None:
    repo, spec_path = _init_repo(tmp_path)
    (repo / "dirty.txt").write_text("x\n", encoding="utf-8")
    spec = parse_spec(spec_path)
    state = new_execution_state(spec)
    cfg = replace(
        load_config(), validation=replace(load_config().validation, require_clean_worktree=True)
    )

    def executor(*_args: object, **_kwargs: object) -> ProcessResult:
        raise AssertionError("codex should not run")

    with pytest.raises(AgentError) as exc_info:
        run_task_cycle(
            spec,
            repo_root=repo,
            config=cfg,
            env=_env(),
            executor=executor,
            state=state,
            persist_state=False,
        )
    assert exc_info.value.code == "DIRTY_WORKTREE"


def test_cycle_gives_codex_key_only_to_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    git_envs: list[dict[str, str]] = []
    validation_envs: list[dict[str, str]] = []
    real_run = subprocess.run

    def fake_child_run(*args: object, **kwargs: object):
        env = kwargs.get("env")
        assert env is not None
        copied = dict(env)  # type: ignore[arg-type]
        assert "CODEX_API_KEY" not in copied
        if args and args[0] and args[0][0] == "git":  # type: ignore[index]
            git_envs.append(copied)
        else:
            validation_envs.append(copied)
        return real_run(*args, **kwargs)

    monkeypatch.setattr("agent.gitutil.subprocess.run", fake_child_run)
    monkeypatch.setattr("agent.validation.subprocess.run", fake_child_run)
    seen: dict[str, dict[str, str]] = {}

    def executor(*_args: object, cwd: str, env: dict[str, str], **_kwargs: object) -> ProcessResult:
        seen["codex"] = dict(env)
        _write_ok(cwd)
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "TASK_COMPLETED"
    assert seen["codex"]["CODEX_API_KEY"] == "codex-secret"
    assert "CODEX_API_KEY" not in os.environ
    assert git_envs
    assert validation_envs
    assert all("CODEX_API_KEY" not in env for env in git_envs)
    assert all("CODEX_API_KEY" not in env for env in validation_envs)


def test_direct_cycle_acquires_key_without_mutating_caller_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "from-process")
    caller_env = {**_env(), "CODEX_API_KEY": "from-mapping"}
    seen: dict[str, dict[str, str]] = {}

    def executor(*_args: object, cwd: str, env: dict[str, str], **_kwargs: object) -> ProcessResult:
        seen["codex"] = dict(env)
        _write_ok(cwd)
        return ProcessResult(0, "done", "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=caller_env,
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "TASK_COMPLETED"
    assert caller_env["CODEX_API_KEY"] == "from-mapping"
    assert seen["codex"]["CODEX_API_KEY"] == "from-mapping"
    assert "CODEX_API_KEY" not in os.environ


def test_work_unit_passes_codex_key_to_every_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_two_task_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    seen: list[dict[str, str]] = []

    def executor(*_args: object, cwd: str, env: dict[str, str], **_kwargs: object) -> ProcessResult:
        seen.append(dict(env))
        if len(seen) == 1:
            _write_ok(cwd)
        else:
            _write_extra(cwd)
        return ProcessResult(0, "done", "")

    report = run_work_unit(
        spec_path,
        repo_root=repo,
        report_dir=tmp_path / "out",
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert report.outcome == "FINAL_VERIFICATION_PASSED"
    assert len(seen) == 2
    assert all(item.get("CODEX_API_KEY") == "codex-secret" for item in seen)
    assert "CODEX_API_KEY" not in os.environ


def test_work_unit_detects_later_codex_nonzero_despite_prior_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_two_task_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        if calls["n"] == 1:
            _write_ok(cwd)
            return ProcessResult(0, "done", "")
        return ProcessResult(1, "", "codex crashed")

    report = run_work_unit(
        spec_path,
        repo_root=repo,
        report_dir=tmp_path / "out",
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert report.outcome == "ESCALATED"
    assert report.failure_class is not None
    assert report.failure_class.value == "ESCALATION_REQUIRED"
    assert report.completed_tasks == ("task-1",)
    assert report.current_task == "task-2"
    assert report.message == "codex exited non-zero"
    assert calls["n"] == 2
    assert report.validation_results == (f"{PYTHON_COMMAND} check_app.py",)


def test_codex_401_does_not_enter_validation_or_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        _write_ok(cwd)
        return ProcessResult(1, "", "401 Unauthorized")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "FAILED"
    assert result.failure_class is not None
    assert result.failure_class.value == "ENVIRONMENT_FAILURE"
    assert result.validations == []
    assert result.repair_attempts == 0
    assert calls["n"] == 1
    assert result.message == "codex exited non-zero"


def test_codex_transport_error_retries_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    sleeps: list[float] = []
    monkeypatch.setattr("agent.cycle.time.sleep", sleeps.append)
    monkeypatch.setattr("agent.cycle.random.uniform", lambda _low, _high: 4.0)
    thread_id = "0199a213-81c0-7800-8aa1-bbab2a035a53"
    commands: list[list[str]] = []
    prompts: list[str] = []

    def executor(command: list[str], *, cwd: str, stdin: str, **_kwargs: object) -> ProcessResult:
        commands.append(list(command))
        prompts.append(stdin)
        if len(commands) == 1:
            dest = Path(cwd) / "src" / "app.py"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("partial\n", encoding="utf-8")
            return ProcessResult(1, _stream_disconnect_output(thread_id), "")
        _write_ok(cwd)
        return ProcessResult(0, json.dumps({"type": "thread.started", "thread_id": thread_id}), "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "TASK_COMPLETED"
    assert result.repair_attempts == 0
    assert result.validations
    assert len(commands) == 2
    assert "resume" not in commands[0]
    assert "--sandbox" in commands[0]
    assert commands[1][1:4] == ["exec", "resume", "--skip-git-repo-check"]
    assert commands[1][-2] == thread_id
    assert "--sandbox" not in commands[1]
    assert "-s" not in commands[1]
    assert "--json" in commands[1]
    assert "--output-last-message" in commands[1]
    assert "implementation engine" in prompts[0]
    assert "stream disconnect" in prompts[1]
    assert "implementation engine" not in prompts[1]
    assert sleeps == [4.0]
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "ok\n"


def test_codex_transport_retry_limit_is_environment_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    sleeps: list[float] = []
    monkeypatch.setattr("agent.cycle.time.sleep", sleeps.append)
    monkeypatch.setattr("agent.cycle.random.uniform", lambda _low, _high: 1.0)
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        dest = Path(cwd) / "src" / "app.py"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("partial\n", encoding="utf-8")
        return ProcessResult(1, _stream_disconnect_output(), "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "FAILED"
    assert result.failure_class is not None
    assert result.failure_class.value == "ENVIRONMENT_FAILURE"
    assert result.code == CODEX_TRANSPORT_RETRY_LIMIT
    assert result.message == "codex transport retry limit reached"
    assert result.repair_attempts == 0
    assert result.validations == []
    assert calls["n"] == 1 + CODEX_TRANSPORT_RETRY_MAX
    assert len(sleeps) == CODEX_TRANSPORT_RETRY_MAX


def test_codex_401_does_not_retry_even_with_stream_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    sleeps: list[float] = []
    monkeypatch.setattr("agent.cycle.time.sleep", sleeps.append)
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        _write_ok(cwd)
        return ProcessResult(
            1,
            _stream_disconnect_output(),
            "401 Unauthorized",
        )

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "FAILED"
    assert result.failure_class is not None
    assert result.failure_class.value == "ENVIRONMENT_FAILURE"
    assert result.repair_attempts == 0
    assert result.validations == []
    assert calls["n"] == 1
    assert sleeps == []
    assert result.message == "codex exited non-zero"


def test_scope_violation_does_not_retry_transport_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    sleeps: list[float] = []
    monkeypatch.setattr("agent.cycle.time.sleep", sleeps.append)
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        dest = Path(cwd) / "specs" / "leaked.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("nope\n", encoding="utf-8")
        return ProcessResult(1, _stream_disconnect_output(), "")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "SCOPE_VIOLATION"
    assert result.state.state is ExecutionStatus.SCOPE_VIOLATION
    assert result.scope is not None
    assert "specs/leaked.md" in result.scope.violation_paths
    assert result.repair_attempts == 0
    assert calls["n"] == 1
    assert sleeps == []


def test_codex_cli_usage_error_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    sleeps: list[float] = []
    monkeypatch.setattr("agent.cycle.time.sleep", sleeps.append)
    calls = {"n": 0}

    def executor(*_args: object, cwd: str, **_kwargs: object) -> ProcessResult:
        calls["n"] += 1
        _write_ok(cwd)
        return ProcessResult(
            2,
            "",
            "error: unexpected argument '--sandbox' found\n\nUsage: codex exec resume [OPTIONS]",
        )

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "ESCALATED"
    assert result.failure_class is not None
    assert result.failure_class.value == "ESCALATION_REQUIRED"
    assert result.repair_attempts == 0
    assert result.validations == []
    assert calls["n"] == 1
    assert sleeps == []
    assert result.message == "codex exited non-zero"


def test_resume_cli_usage_error_does_not_continue_transport_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, spec_path = _init_repo(tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "codex-secret")
    sleeps: list[float] = []
    monkeypatch.setattr("agent.cycle.time.sleep", sleeps.append)
    monkeypatch.setattr("agent.cycle.random.uniform", lambda _low, _high: 1.0)
    commands: list[list[str]] = []

    def executor(command: list[str], *, cwd: str, **_kwargs: object) -> ProcessResult:
        commands.append(list(command))
        dest = Path(cwd) / "src" / "app.py"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("partial\n", encoding="utf-8")
        if "resume" not in command:
            return ProcessResult(1, _stream_disconnect_output(), "")
        return ProcessResult(2, "", "error: unexpected argument '--sandbox' found")

    result = run_task_cycle(
        spec_path,
        repo_root=repo,
        env=_env(),
        executor=executor,
        persist_state=False,
    )
    assert result.outcome == "ESCALATED"
    assert result.failure_class is not None
    assert result.failure_class.value == "ESCALATION_REQUIRED"
    assert result.code is None
    assert result.message == "codex exited non-zero"
    assert result.repair_attempts == 0
    assert len(commands) == 2
    assert "resume" not in commands[0]
    assert commands[1][1:4] == ["exec", "resume", "--skip-git-repo-check"]
    assert "--sandbox" not in commands[1]
    assert sleeps == [1.0]
