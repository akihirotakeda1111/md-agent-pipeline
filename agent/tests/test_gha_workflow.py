from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "agent-execute.yml"
USER_SETUP = REPO_ROOT / "agent" / "scripts" / "prepare-codex-user.sh"


def _load() -> tuple[dict[object, object], dict[object, object]]:
    payload = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    triggers = payload.get("on", payload.get(True))
    assert isinstance(triggers, dict)
    return payload, triggers


def test_workflow_yaml_parses_and_uses_path_trigger() -> None:
    payload, triggers = _load()
    assert payload["name"] == "Agent Execute"
    assert "push" in triggers
    assert triggers["push"]["paths"] == ["specs/tasks/**/*.md"]
    assert "branches" not in triggers["push"]
    assert "workflow_dispatch" in triggers
    assert triggers["workflow_dispatch"]["inputs"]["spec_path"]["required"] is True
    assert "pull_request" not in triggers
    assert "pull_request_target" not in triggers


def test_parse_job_exposes_required_outputs() -> None:
    payload, _ = _load()
    jobs = payload["jobs"]
    parse_job = jobs["parse-spec"]
    assert parse_job["outputs"]["task_id"] == "${{ steps.parse.outputs.task_id }}"
    assert parse_job["outputs"]["spec_path"] == "${{ steps.parse.outputs.spec_path }}"
    assert parse_job["outputs"]["base_branch"] == "${{ steps.parse.outputs.base_branch }}"
    assert parse_job["outputs"]["target_branch"] == "${{ steps.parse.outputs.target_branch }}"
    assert parse_job["outputs"]["valid"] == "${{ steps.parse.outputs.valid }}"
    assert parse_job["outputs"]["should_execute"] == "${{ steps.parse.outputs.should_execute }}"
    parse_text = yaml.safe_dump(parse_job)
    assert "CODEX_API_KEY" not in parse_text
    assert "run-task.py" not in parse_text


def test_execute_requires_should_execute_and_skips_on_parse_failure() -> None:
    payload, _ = _load()
    execute = payload["jobs"]["execute"]
    assert execute["needs"] == ["parse-spec"]
    assert execute["if"] == "${{ needs.parse-spec.outputs.should_execute == 'true' }}"
    assert "always()" not in str(execute.get("if", ""))


def test_execute_uses_task_id_concurrency() -> None:
    payload, _ = _load()
    concurrency = payload["jobs"]["execute"]["concurrency"]
    assert concurrency["group"] == "autonomous-agent-${{ needs.parse-spec.outputs.task_id }}"
    assert concurrency["cancel-in-progress"] is False
    assert "queue" not in concurrency
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "Do not re-push the same task_id" in text
    assert "queue: max is not used" in text


def test_permissions_isolate_codex_from_github_write() -> None:
    payload, _ = _load()
    jobs = payload["jobs"]
    assert payload["permissions"] == {"contents": "read"}
    assert jobs["parse-spec"]["permissions"] == {"contents": "read"}
    assert jobs["execute"]["permissions"] == {"contents": "read"}
    assert jobs["deliver"]["permissions"] == {
        "contents": "write",
        "pull-requests": "write",
        "issues": "write",
    }
    assert "CODEX_API_KEY" not in yaml.safe_dump(jobs["deliver"])
    assert "run-work-unit.py" not in yaml.safe_dump(jobs["deliver"])
    assert "openai/codex-action" not in yaml.safe_dump(jobs["deliver"])


def test_checkout_never_persists_credentials() -> None:
    payload, _ = _load()
    expected = {"parse-spec": False, "execute": False, "deliver": False}
    for name, persist in expected.items():
        checkout = next(
            step
            for step in payload["jobs"][name]["steps"]
            if str(step.get("uses", "")).startswith("actions/checkout@")
        )
        assert checkout["uses"] == "actions/checkout@v7"
        assert checkout["with"]["fetch-depth"] == 0
        assert checkout["with"]["persist-credentials"] is persist


def test_codex_secret_is_not_globally_exposed() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert text.count("secrets.CODEX_API_KEY") == 1
    assert text.count("secrets.AGENT_PR_PAT") == 1
    payload, _ = _load()
    assert "env" not in payload
    parse_job = payload["jobs"]["parse-spec"]
    execute = payload["jobs"]["execute"]
    assert "env" not in parse_job
    assert "env" not in execute
    secret_steps = [step for step in execute["steps"] if "CODEX_API_KEY" in yaml.safe_dump(step)]
    assert len(secret_steps) == 1
    assert "run-work-unit.py" in secret_steps[0]["run"]
    assert secret_steps[0]["env"]["CODEX_API_KEY"] == "${{ secrets.CODEX_API_KEY }}"
    assert secret_steps[0]["env"]["CODEX_RUN_AS_USER"] == "codex-agent"
    assert secret_steps[0]["env"]["CODEX_RUN_HOME"] == "/home/codex-agent"
    assert secret_steps[0]["env"]["CODEX_RUN_TEMP_DIR"] == "${{ runner.temp }}/codex-agent"
    assert secret_steps[0]["env"]["GITHUB_TOKEN"] == ""
    setup_dump = yaml.safe_dump([step for step in execute["steps"] if step is not secret_steps[0]])
    assert "CODEX_API_KEY" not in setup_dump
    assert "openai/codex-action" not in yaml.safe_dump(execute)
    assert "unused-bootstrap-placeholder" not in yaml.safe_dump(execute)


def test_dedicated_user_replaces_drop_sudo_without_replacing_orchestrator() -> None:
    payload, _ = _load()
    steps = payload["jobs"]["execute"]["steps"]
    names_or_uses = [(step.get("name"), step.get("uses"), step.get("run", "")) for step in steps]
    uses = [step.get("uses") for step in steps]
    assert "openai/codex-action@v1" not in uses
    prepare = next(
        step for step in steps if step.get("name") == "Prepare dedicated Codex user and sandbox"
    )
    verify = next(step for step in steps if step.get("name") == "Verify dedicated Codex runtime")
    assert "sudo bash agent/scripts/prepare-codex-user.sh" in prepare["run"]
    assert '--writable-path "${{ github.workspace }}/app"' in prepare["run"]
    assert '--temp-root "${{ runner.temp }}/codex-agent"' in prepare["run"]
    assert "whoami" in verify["run"]
    assert "sudo -n true" in verify["run"]
    assert "/var/run/docker.sock" in verify["run"]
    assert "python --version" in verify["run"]
    assert "node --version" in verify["run"]
    assert "npm --version" in verify["run"]
    assert "npx --version" in verify["run"]
    run_unit = next(step for step in steps if "run-work-unit.py" in str(step.get("run", "")))
    upload = next(
        step for step in steps if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    )
    assert steps.index(prepare) < steps.index(verify) < steps.index(run_unit)
    assert steps.index(run_unit) < steps.index(upload)
    assert steps[-1] is upload
    assert "sudo" not in yaml.safe_dump(run_unit)
    assert any("actions/setup-python@" in str(item) for item in uses)
    assert any("actions/setup-node@" in str(item) for item in uses)
    assert any("npm install -g" in run for _, _, run in names_or_uses)
    jobs_text = yaml.safe_dump(payload["jobs"])
    assert "self-hosted" not in jobs_text
    assert "danger-full-access" not in jobs_text
    assert "safety-strategy" not in jobs_text


def test_dedicated_user_setup_is_scoped_and_does_not_mutate_run_sockets() -> None:
    script = USER_SETUP.read_text(encoding="utf-8")
    assert "useradd --create-home" in script
    assert "acl \\" in script
    assert "bubblewrap" in script
    assert "bwrap-userns-restrict" in script
    assert "kernel.apparmor_restrict_unprivileged_userns=0" in script
    assert 'setfacl -R -m "u:${TARGET_USER}:rX" "$WORKSPACE"' in script
    assert 'setfacl -R -m "u:${TARGET_USER}:rwX" "$writable_path"' in script
    assert '"${WORKSPACE}/.git/"*' in script
    assert "safe.directory" in script
    assert "usermod" not in script
    assert "chmod /run" not in script
    assert "chown /run" not in script


def test_deliver_job_uses_write_token_without_codex() -> None:
    payload, _ = _load()
    deliver = payload["jobs"]["deliver"]
    assert deliver["needs"] == ["parse-spec", "execute"]
    assert "always()" in str(deliver["if"])
    download = next(
        step
        for step in deliver["steps"]
        if str(step.get("uses", "")).startswith("actions/download-artifact@")
    )
    assert download["uses"] == "actions/download-artifact@v7"
    run_deliver = next(
        step for step in deliver["steps"] if "deliver.py" in str(step.get("run", ""))
    )
    assert run_deliver["env"]["GITHUB_TOKEN"] == "${{ github.token }}"
    assert run_deliver["env"]["AGENT_PR_PAT"] == "${{ secrets.AGENT_PR_PAT }}"
    assert "CODEX_API_KEY" not in yaml.safe_dump(run_deliver)
    assert payload["jobs"]["execute"]["steps"][-1]["uses"] == "actions/upload-artifact@v7"
    assert "AGENT_PR_PAT" not in yaml.safe_dump(payload["jobs"]["execute"])
    assert "AGENT_PR_PAT" not in yaml.safe_dump(payload["jobs"]["parse-spec"])


def test_feature_branch_push_is_not_unconditional_intake() -> None:
    text = WORKFLOW.read_text(encoding="utf-8").lower()
    assert "[skip ci]" not in text
    payload, triggers = _load()
    assert "paths" in triggers["push"]
    assert payload["jobs"]["execute"]["if"] == (
        "${{ needs.parse-spec.outputs.should_execute == 'true' }}"
    )
