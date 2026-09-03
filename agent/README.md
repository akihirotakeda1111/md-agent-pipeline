# Orchestrator Developer Guide

[Project overview](../README.md) · [Design Contracts](../docs/design-contracts.md)

## Purpose

`agent/` は `md-agent-pipeline` の deterministic control plane です。Markdown Task Spec を parse / validate し、Task を選択し、Codex の実行結果を actual diff、validation、identity、GitHub の現在状態と照合して、継続・失敗・人間への引き渡しを決めます。

責務の境界は次のとおりです。

- GitHub Actions は trigger、runner environment、least-privilege permissions、job 間 artifact transfer を所有します。
- Codex は Task Spec に基づく implementation judgment と workspace edit を所有します。
- Orchestrator は Scope、Identity、Validation、Retry、Git、Pull Request、Review Policy、Failure semantics を所有します。
- Human は Task Spec と最終的な merge decision を所有します。

GitHub Actions workflow や prompt は Orchestrator の代替ではなく、判定ロジックの Source of Truth は Python と Repository-controlled configuration にあります。

## Architecture

```mermaid
flowchart TB
    I["Intake<br/>parse / identity / execution guard"] --> E["Execute<br/>select / Codex / scope / validation"]
    E --> A["Artifact<br/>report.json + changes.patch"]
    A --> D["Delivery<br/>reconcile / verify / Git / PR"]
    D --> P["Pull Request"]
    P --> C["Review collect<br/>current HEAD / terminal / feedback"]
    C --> S["Semantic classifier"]
    S --> R["Deterministic review policy"]
    R --> H["Human handoff"]
```

Execute と Delivery は credential と権限が分かれています。Execute は Git write をせず検証済み artifact を生成します。Delivery は fresh checkout 上で patch 適用や staging などの検証用 local Git mutation を管理し、artifact の再検証と Final Verification を通過したあとだけ commit / push / Pull Request creation を行います。Review は別の非同期 workflow で current PR HEAD を再取得します。

## Runtime Responsibilities

| Actor | Owns | Does not own |
|---|---|---|
| Human | Task Spec、許容範囲、最終レビュー、merge | Orchestrator の自動判定 |
| GitHub Actions | event、runner、job permissions、artifact transfer、concurrency | implementation / scope / review policy |
| Orchestrator | identity、selection、scope、validation、retry、Git / PR、failure semantics | Task Spec の目的変更、automatic merge |
| Codex | repository inspection、実装判断、許可範囲内の edit | Git write、authenticated GitHub control-plane authority、credential policy、成功判定 |
| CodeRabbit | asynchronous review feedback と terminal evidence | repair authorization、READY 判定、merge |

## Pipeline

### Execute Pipeline

```text
Task Spec
→ canonical identity / Runtime Edit Policy check
→ Work Unit and deterministic Task selection
→ Codex implementation
→ actual Git diff Scope check
→ Task Validation / bounded repair
→ Final Verification
→ report.json + changes.patch
```

各 Task は依存関係と定義順に選択されます。Codex 実行後は自己申告ではなく working tree の実差分を検査し、Scope 通過後だけ Validation へ進みます。Validation failure は deterministic classifier が `AGENT_REPAIRABLE` と判断した場合だけ Work Unit 全体の budget 内で修復します。全 Task 完了後に Final Verification を実行します。

`run-work-unit.py` は Git write を行わず、typed Outcome、Execution State、Spec identity、base SHA、changed-file manifest、validation history、repair count、patch digest を含む `report.json` と `changes.patch` を生成します。

### Delivery Pipeline

```text
report.json + changes.patch
→ strict report validation
→ Spec identity / source digest / patch digest
→ open PR candidate selection
→ full reuse authorization
→ checkout at report base SHA / clean-tree assertion
→ patch apply
→ actual diff Scope
→ changed-file manifest match
→ Final Verification
→ Commit / Push / Pull Request
```

Delivery は report の `spec_id`、canonical `spec_path`、`spec_sha256`、target branch と current Task Spec を照合し、patch digest を検証してから PR reconciliation を行います。

PR の **candidate selection** と **reuse authorization** は別の段階です。candidate selection は target branch 上の open PR を一意にし、marker の `spec_id` / base / target と GitHub refs を確認します。reuse authorization はさらに canonical Spec path と source digest の完全一致を要求します。同じ branch に PR があるだけでは reuse せず、曖昧または不一致なら fail closed で ESCALATED になります。

認可済みの既存 PR を reuse する場合は patch の再適用、Delivery Final Verification、追加 commit、`PR_CREATED` event を行いません。新規 delivery の場合は Orchestrator が patch 適用と staging を管理し、base SHA、clean tree、actual diff、manifest、Final Verification をすべて再確認します。Final Verification 成功後にだけ commit、push、Pull Request creation を許可します。

### Review Pipeline

```text
GitHub terminal wake-up event
→ current Pull Request / HEAD / Work Unit re-fetch
→ current HEAD checkout
→ CodeRabbit Checks + commit statuses + feedback re-fetch
→ deterministic pre-filter
→ semantic classifier
→ deterministic policy
→ READY / FAILED / ESCALATED human handoff
```

`check_run` completed または non-pending commit `status` は wake-up signal にすぎません。prepare と review の両境界で GitHub API の current PR / HEAD を確認し、古い event SHA、fork、Work Unit mismatch を自動処理しません。review job は current HEAD の Checks、commit statuses、reviews、review comments、issue comments を再取得します。

Classifier は Task Spec との semantic alignment だけを Structured Output で分類し、repair / ignore / escalate の action は deterministic Policy が決めます。current HEAD で CodeRabbit が COMPLETED し、未処理の ACTIONABLE feedback がない場合だけ `READY_FOR_HUMAN` になります。SKIPPED、failure、ambiguous terminal は ESCALATED です。

現在の MVP では `review.auto_repair_enabled` が `false` です。ACTIONABLE は confidence にかかわらず human handoff の ESCALATED となり、Codex Review Repair、commit、push は実行されません。Automatic repair のコード経路は将来用の feature gate 内に保持されています。

## Core Contracts

### Runtime Edit Policy

Repository-controlled policy は `specs/**`、`.agent/**`、`agent/**`、`.github/**` を protected path とします。評価順は `Protected DENY > Task Forbidden DENY > Task Allowed ALLOW > Default DENY` です。Task Spec が protected path を許可し直すことはできず、明白な overlap は Codex 実行前にも拒否します。

Scope の Source of Truth は actual Git diff です。実行中に Orchestrator 自身が扱う current state file だけは Codex 前後の fingerprint が一致した場合に限って task-cycle の scope artifact から除外されます。別の state file や current state の改変は `STATE_TAMPERED` / `SCOPE_VIOLATION` です。Delivery は `.agent/state/**` を除外しません。

### Work Unit Identity

Work Unit identity は次の 5 field です。

- `spec_id`
- canonical repository-relative `spec_path`
- newline-normalized Task Spec source の `spec_sha256`
- `base_branch`
- `target_branch`

この identity を `report.json`、PR marker、ReviewTrack で共有します。`base_sha` は Delivery 整合性に必要ですが Work Unit identity field ではありません。PR HEAD SHA は review 中に変化し得る mutable state であり、Work Unit identity ではありません。

### Result / Failure Model

Cycle、Work Unit、Delivery、Review は境界ごとの `StrEnum` Outcome を持ちます。`WorkUnitReport` は strict JSON Schema と runtime invariant の両方で検証され、unknown field、Outcome / FailureClass の不一致、Spec Task / State / branch の不一致を拒否します。

`final_verification_passed`、`validation_passed`、`scope_allowed` は互換性のため report に残っていますが Outcome から導出され、Production authorization の根拠には使いません。FailureClass は修復可能性または人間介入の種類、`code` は機械可読な具体理由を表します。

### Review Semantic Context

Classifier と feature-gated Review Repair は共通 formatter から、Spec ID / title、Objective、Non-Goals、Architecture Invariants、Forbidden Actions、全 Task の依存・Requirement・Acceptance Criteria・Validation、Final Verification を定義順かつ truncate せず受け取ります。

Review Repair 実行時に Codex Runner へ渡す `runner_task` は呼出し adapter にすぎません。最後の Task だけを review の semantic authority として扱ってはならず、全 Task context と全 Task Validation が contract です。

### Notification Isolation

Delivery では Primary Result、Job Summary、`FAILED` / `ESCALATED` structured event、`WORKFLOW_COMPLETED` を GitHub failure notification より先に確定します。Review control-plane failure では `ReviewResult` と Primary structured event (`FAILED` または `REVIEW_ESCALATED`) を先に確定し、その後の label / comment だけを best effort とします。どちらの境界でも通知失敗は元の Outcome / FailureClass / Code を再分類せず、bounded / redacted な `NOTIFICATION_FAILED` event として記録します。

通常 review の tracking comment、READY / ESCALATED label transition など durable control state はこの best-effort 通知境界とは別です。

より長期的な不変条件は [Design Contracts](../docs/design-contracts.md) を参照してください。

## Module Structure

### Spec / State

- `spec.py` — Markdown + YAML Frontmatter parser、Schema validation、Spec digest、Work Unit identity
- `state.py` — Execution State、state machine、runtime state I/O
- `select.py` — dependency と定義順による deterministic Task selection
- `intake.py` — GitHub Actions intake、loop prevention、execution guard

### Execution

- `codex_runner.py` — official `codex exec` command、prompt、sanitized environment、subprocess
- `cycle.py` — Task execution transaction、Scope / Validation / bounded repair、Final Verification
- `repair.py` — repair budget helper と repair prompt
- `validation.py` — allowlisted validation command runner
- `classify.py` — validation / process failure classification

### Policy / Errors

- `config.py` / `config.json` — Repository-controlled configuration と validation
- `scope.py` — Runtime Edit Policy、path matching、actual diff scope
- `policy.py` — control-plane failure classification
- `errors.py` — typed error category と machine-readable code

### Work Unit / Delivery

- `workunit.py` — full Work Unit、strict report contract、patch export
- `gitutil.py` — read-only Git inspection と actual changes
- `gitwrite.py` — Orchestrator-owned checkout / apply / commit / push
- `reconcile.py` — ephemeral execution control と durable PR reconciliation
- `delivery.py` — report verification、Delivery Final Verification、Git / PR transaction
- `pr.py` — PR title / body / Work Unit marker、reuse authorization

### GitHub / Review

- `github_api.py` — GitHub REST client と credential split
- `labels.py` — exclusive agent status labels
- `review_prepare.py` — terminal wake-up gate と current Work Unit resolution
- `review_collect.py` / `review_filter.py` — current feedback collection と deterministic pre-filter
- `review_context.py` / `review_prompt.py` — full Task semantic context と Review Repair prompt
- `review_classify.py` / `review_policy.py` — Structured Output classification と deterministic action
- `review_loop.py` — review transaction、convergence、feature-gated repair
- `review_track.py` / `review_terminal.py` / `review_types.py` — durable tracking、CodeRabbit terminal、typed review DTO

### Observability

- `logger.py` / `events.py` — JSON Lines structured events と notification diagnostics
- `summary.py` — GitHub Actions Job Summary
- `notify.py` — human escalation payload と optional mention

### Interfaces

- `cli.py` / `scripts/**` — local and GitHub Actions entrypoints
- `schemas/**` — Task Spec、Execution State、Work Unit Report、Review Classification schemas
- `prompts/**` — implementation、validation repair、review classification、review repair contracts
- `tests/**` / `integration-tests/**` — unit、integration、Real E2E suites

## Configuration

[`agent/config.json`](config.json) は Repository-controlled source of truth です。ローカルと GitHub Actions は同じ設定を読み、ユーザーの暗黙設定で security / control policy を上書きしません。全 field を README へ複製せず、主要な group だけを示します。

| Group | Responsibility |
|---|---|
| `task_spec` | Human-owned Task Spec directory (`specs/tasks`) |
| `state` | ephemeral runtime metadata directory (`.agent/state`) |
| `codex` | pinned CLI package / version / model、timeout、sandbox、credential env、user-config isolation |
| `retry` | repository retry configuration。Review attempt は Task Spec と repository limit の小さい方を使用。Execute repair は現在 Task Spec の `repair_attempt_limit` を Work Unit 全体の budget として使用 |
| `validation` | command timeout と clean-worktree policy |
| `review` | classifier provider / model / threshold、tracking author、feature gate |
| `notification` | notification metadata と optional human mention |
| `coderabbit` | actor、Check app slug、commit status context |
| `runtime_edit_policy` | Task Spec から拡張できない protected paths |

現行値で特に重要な点は次のとおりです。

- Codex CLI は `@openai/codex@0.147.0`、model は `gpt-5.4-mini` に pin されています。
- `ignore_user_config` は `true`、sandbox は `workspace-write` です。
- Execute の repair budget は Task Spec の `repair_attempt_limit` を Work Unit 全体で累積使用します。
- Review attempt の実効上限は Task Spec と repository config の小さい方です。
- `review.auto_repair_enabled` は `false` です。
- Runtime protected paths は `specs/**`、`.agent/**`、`agent/**`、`.github/**` です。

## Task Spec

[`specs/tasks/TEMPLATE.md`](../specs/tasks/TEMPLATE.md) が authoring template、[`task-spec.schema.json`](schemas/task-spec.schema.json) と `spec.py` が executable contract です。

### Frontmatter

YAML Frontmatter では次を定義します。

- `schema_version: 1`
- `id`、`title`、`status`
- `base_branch`、`target_branch`
- 1 件以上の `allowed_paths`
- optional `forbidden_paths`
- 0 以上の `repair_attempt_limit`、`review_attempt_limit`

`status` は現行 Schema では non-empty string が条件で、template の通常値は `PENDING` です。Task Spec の本文 field を Frontmatter に重複定義することはできません。

### Required Sections

本文は次の H1 をそれぞれ 1 回、空でない内容として持つ必要があります。

- `# Objective`
- `# Non-Goals`
- `# Forbidden Actions`
- `# Architecture Invariants`
- `# Tasks`
- `# Final Verification`

未知の H1 や、Tasks 以外の H1 配下の subheading は受理しません。

### Task Definition

Task の標準形は `## <task-id>: <title>` です。title を省略した場合は parser が Task ID を title として扱います。Task heading 直下の先頭行に `depends_on: task-1, task-2` を任意で置けます。

各 Task は次の H3 を 1 回ずつ必要とします。

- `### Requirement`
- `### Acceptance Criteria`
- `### Validation`

Task ID は一意で、dependency は存在する Task を参照し、graph は循環してはなりません。

### Validation

Validation は Orchestrator が shell を介さない subprocess として実行します。code fence があればその中を、なければ通常行の各 non-empty line を 1 command として扱い、最初の失敗で停止します。許可される command family は Python / pytest / ruff / type checker、Node / npm、Cargo、Go、Make です。直接の Git command と、`terraform`、`sudo`、`rm` など明示的な forbidden binary は実行前に拒否します。

Task Validation が `AGENT_REPAIRABLE` で、Work Unit 全体の repair budget が残っている場合だけ Codex repair に進みます。Environment failure と human decision を要する failure は自動修復しません。

### Final Verification

全 Task 完了後に `Final Verification` の command を実行します。新規 Delivery では patch 適用後にも同じ Final Verification を再実行し、成功前の commit / push / PR 作成を禁止します。

## Execution State and Durable State

`.agent/state` は in-run / local execution metadata です。個別 State CLI や `persist_state=True` のローカル実行では checkpoint と interrupted-run recovery に利用できますが、GitHub Actions の durable resume source ではありません。runtime JSON は gitignore 対象で、MVP では commit しません。

GitHub Actions の `run-work-unit.py` は ephemeral state で最初から実行します。workflow rerun や同じ Spec の新しい run は Task の途中から resume せず、execute は既存 PR も参照しません。Delivery だけが、実行後に durable な Git / PR / GitHub 状態を照合し、同一 Work Unit の既存 PR を安全に reuse できます。

Review の processed identity と attempt count は PR 上の Orchestrator tracking comment に保存されます。Git / PR / GitHub が durable reconciliation source であり、`.agent/state` はその代替ではありません。

## Git and GitHub Ownership

Codex は Git write を行いません。Implementation / validation repair の prompt は commit / push / PR を禁止し、Codex subprocess から GitHub credential を除外します。

Execute は report と patch を生成するだけです。新規 Delivery は fresh checkout で base SHA、clean tree、patch、actual scope、manifest、Final Verification を確認したあと、Orchestrator が commit、linear push、PR 作成を行います。force push、amend、rebase、history rewrite は禁止です。

Review Repair を将来有効化する場合も、Codex の変更後に Orchestrator が actual scope、全 Task Validation、Final Verification を通し、Orchestrator 自身が commit / push します。現在は feature gate が無効なのでこの Git write 経路には入りません。Automatic merge はありません。

## Credential Boundaries

| Credential | Purpose | Isolation |
|---|---|---|
| `CODEX_API_KEY` | Codex CLI authentication | Execute / Review の Orchestrator step から Codex subprocess だけへ明示注入。Delivery、classifier、Validation、一般 GitHub API へ渡さない |
| `REVIEW_CLASSIFIER_API_KEY` | OpenAI semantic review classifier | Review Orchestrator の classifier client だけ。Codex key の fallback にせず、Codex subprocess へ渡さない |
| `GITHUB_TOKEN` | GitHub read/write、reconciliation、status labels/comments、commit push | job permissions に従う。Codex へ渡さず、push 時だけ process-local HTTPS header を Orchestrator Git subprocess へ注入 |
| `AGENT_PR_PAT` | `create_pull()` 専用 | PR author を PAT owner にするため Delivery の PR 作成 API だけで使用。Git push、reconciliation、Codex、classifier、Review へ渡さない |

GitHub-hosted runner では `openai/codex-action` の `drop-sudo` を使用せず、Codex subprocess だけを専用 OS ユーザー `codex-agent` で起動します。Orchestrator、Validation、Git / GitHub 操作、Artifact 処理は runner ユーザーのままです。`codex-agent` は workspace を読み取れますが、書き込み ACL は `app/` と専用 temp に限定され、sudo group / Docker group には所属しません。`CODEX_API_KEY` は従来どおり Codex subprocess の allowlist にだけ含めます。

### GitHub Actions Permissions

- Execute workflow default / parse / execute: `contents: read`
- Delivery job: `contents: write`、`pull-requests: write`、`issues: write`
- Review prepare job: `contents: read`、`pull-requests: read`
- Review job: `contents: write`、`pull-requests: write`、`issues: write`、`checks: read`、`statuses: read`
- `checks: write`、`statuses: write`、`pull_request_target` は使用しません。
- すべての checkout は stored Git credential を残さない設定です。

Production repository では `CODEX_API_KEY`、PR 作成を行う場合の `AGENT_PR_PAT`、review classifier 用の `REVIEW_CLASSIFIER_API_KEY` をそれぞれ別 Secret として設定します。PAT へ workflow write 権限は付けません。

### CodeRabbit Setup Boundary

CodeRabbit GitHub App、auto review、incremental review、current base-branch coverage、Checks / commit status の terminal signal が必要です。`.coderabbit.yaml` は Autofix / simplify / request-changes workflow を無効にし、Orchestrator の PR marker を含む本文を書き換えない構成です。actor、Check app slug、status context は実際の GitHub payload と一致させ、bot 名を推測で hard-code しません。

実 GitHub の権限、Secret、branch isolation、cleanup は [GitHub delivery E2E guide](integration-tests/github-pr-e2e/README.md#authentication-and-manual-setup) と [GitHub review E2E guide](integration-tests/github-review-e2e/README.md#5-manual-preconditions) を参照してください。

## Observability

### Structured Events

Orchestrator は JSON Lines event を標準出力へ出します。共通 field は event、task ID、phase、state、message、timestamp で、境界に応じて scope、validation、classification、policy、notification diagnostic を追加します。

代表的な順序は Execute の `SPEC_DISCOVERED` → `TASK_STARTED` → `CODEX_STARTED` → `SCOPE_CHECK_STARTED` → `VALIDATION_STARTED`、Delivery の `DELIVERY_VALIDATION_STARTED` → `DELIVERY_VALIDATION_PASSED` → `PR_CREATED`、Review の `REVIEW_COLLECTED` → `REVIEW_CLASSIFIED` → `REVIEW_POLICY_APPLIED` です。完全一致ではなく、Contract 上必要な event と部分順序をテストします。

### Job Summary

Delivery は `GITHUB_STEP_SUMMARY` へ Task Spec、state、current / completed Tasks、changed files、validation、repair count、PR URL、failure / escalation reason を Markdown で追記します。Summary は GitHub failure notification とは独立した Primary Result の表現です。

### Failure Notifications

Delivery の `FAILED` / `ESCALATED` 時は既存 PR comment / label、または PR がない場合の Issue を best effort で試行します。Review control-plane failure では、`ReviewResult` と Primary structured event の確定後に failure label / comment を best effort で試行します。optional mention は `notification.mention` からだけ取得し、未設定時にユーザー名を生成しません。

Delivery の GitHub 通知が失敗しても Primary Result、Summary、terminal structured event、`WORKFLOW_COMPLETED` は維持されます。Review では `ReviewResult` と Primary structured event が維持されます。通知の失敗は `NOTIFICATION_FAILED` として分離されます。

## CLI

CLI は `agent/scripts/` の薄い entrypoint で、実装は production module を呼びます。すべて repository root から実行します。

### Spec / State

```text
parse-spec.py       Task Spec を parse して JSON 化
validate-spec.py    Codex を呼ばず Task Spec を検証
init-state.py       local Execution State を初期化
update-state.py     許可された state-machine transition を適用
select-task.py      次の incomplete Task を決定論的に選択
prepare-intake.py   GitHub event / dispatch intake を評価
prepare-execute.py  history と execution guard を検証
```

```bash
python agent/scripts/parse-spec.py specs/tasks/example-task.md
python agent/scripts/validate-spec.py specs/tasks/example-task.md
python agent/scripts/init-state.py --spec specs/tasks/example-task.md
python agent/scripts/update-state.py --task-id phase2-step2 --to RUNNING
python agent/scripts/select-task.py --spec specs/tasks/example-task.md
```

### Execute / Validation

```text
run-codex.py        1 Task の Codex runner（State / Git / PR write なし）
check-scope.py      working-tree actual diff の Scope check
run-validation.py  1 Task の Validation command を実行
run-task.py         Codex → Scope → Validation → bounded repair の 1 cycle
run-work-unit.py    全 Task → Final Verification → report / patch export
```

```bash
python agent/scripts/run-codex.py --spec specs/tasks/example-task.md --task task-1
python agent/scripts/check-scope.py --spec specs/tasks/example-task.md
python agent/scripts/run-validation.py --spec specs/tasks/example-task.md --task task-1
python agent/scripts/run-task.py --spec specs/tasks/example-task.md
python agent/scripts/run-work-unit.py --spec specs/tasks/example-task.md --report-dir tmp/agent-report
```

### Delivery

```text
deliver.py          report / patch を再検証して Commit / Push / PR を実行
```

```bash
python agent/scripts/deliver.py --spec specs/tasks/example-task.md --report-dir tmp/agent-report
```

### Review

```text
prepare-review.py   CodeRabbit terminal wake-up と current Work Unit を gate
run-review.py       feedback collect / classify / policy / convergence
```

```bash
python agent/scripts/prepare-review.py --event-path tmp/event.json --repository OWNER/REPO
python agent/scripts/run-review.py --pull-number 1 --head-sha HEAD --spec specs/tasks/example-task.md
```

## Development Setup

Python 3.11 以上を使用します。runtime dependency は PyYAML と jsonschema、development tools は pytest と ruff です。

```bash
python -m pip install -e ".[dev]"
python -m ruff check agent
python -m ruff format --check agent
python -m pytest
```

format を適用する場合は `python -m ruff format agent` を使用します。

Real Codex をローカルで使う場合は Repository config と同じ pinned CLI を導入します。

```bash
npm install -g @openai/codex@0.147.0
```

Runner は non-interactive `codex exec`、`workspace-write` sandbox、JSON output、Repository-pinned model、user-config isolation を使用します。参考: [Codex repository](https://github.com/openai/codex)、[non-interactive mode](https://developers.openai.com/codex/noninteractive)、[environment variables](https://developers.openai.com/codex/environment-variables)、[approvals and security](https://developers.openai.com/codex/agent-approvals-security)。

GitHub Actions では `agent/scripts/prepare-codex-user.sh` が専用ユーザー、共有 temp、限定 ACL、bubblewrap / AppArmor を準備します。Python / Node / npm / npx は専用ユーザーから事前確認します。Go、Rust、Playwright などを追加する場合は、workflow の `Prepare dedicated Codex user and sandbox` と `Verify dedicated Codex runtime` の間に setup step を追加してください。`GITHUB_PATH` に追加された共有 toolchain は Codex Runner が引き継ぎ、ユーザー固有 cache が必要な toolchain は `/home/codex-agent` 配下へインストールします。

## Testing Strategy

| Layer | Purpose | External dependency |
|---|---|---|
| Unit | module、type、Schema、policy contract | none |
| Integration | production pipeline composition と failure semantics | Fake Codex / Fake GitHub + local Git |
| Real Codex Smoke | official Codex CLI connectivity と workspace edit | Codex CLI / API |
| Real GitHub Delivery E2E | production execute / artifact / delivery / PR reuse | GitHub Actions + GitHub + Codex |
| Real GitHub Review E2E | asynchronous CodeRabbit review と production convergence | GitHub + Codex + CodeRabbit + classifier |

### Unit Tests

`agent/tests/` は parser、state、scope、runner、Delivery、Review、Workflow contract、hardening regression を外部 API なしで検証します。通常の `python -m pytest` は `pyproject.toml` の `testpaths` によりこの層を実行します。

### Integration Tests

`agent/integration-tests/` の deterministic suites は production entrypoint を Fake Codex / Fake GitHub と一時 repository へ接続します。Fake は成功判定や policy を再実装せず、実際の production Outcome、Git state、JSONL event、GitHub request を assertion します。

### Real Codex Smoke Test

Codex execution suite の opt-in mode です。Linux で実行し、Windows 利用時は WSL を使用します。通常 CI では実行せず、明示的な environment flag と Codex authentication が必要です。

### Real GitHub Delivery E2E

Production `agent-execute.yml` を変更せず使用し、isolated temporary base / feature branch 上で Real Codex、artifact、commit、push、PR creation、別 run による PR reuse を確認します。repository default branch へは commit しません。

### Real GitHub Review E2E

Production `agent-execute.yml` と `agent-review.yml`、Real CodeRabbit、Real classifier を使用します。現在の MVP では ACTIONABLE review の human handoff を正規の ESCALATED terminal として扱い、automatic repair を前提にしません。

## Test Commands

詳細な environment、権限、case、証跡、cleanup は各リンク先が Source of Truth です。

### Local Deterministic Integration

```bash
python agent/integration-tests/task-orchestration/run.py
python agent/integration-tests/codex-execution/run.py
python agent/integration-tests/scope-validation-repair/run.py
python agent/integration-tests/github-actions/integration/verify_contract.py
python agent/integration-tests/git-pr-observability/run.py
python agent/integration-tests/review-integration/run.py --production-root .
```

- [Task orchestration guide](integration-tests/task-orchestration/README.md)
- [Codex execution guide](integration-tests/codex-execution/README.md)
- [Scope / Validation / Repair guide](integration-tests/scope-validation-repair/README.md)
- [GitHub Actions guide](integration-tests/github-actions/README.md)
- [Git / PR / Observability guide](integration-tests/git-pr-observability/README.md)
- [Review integration guide](integration-tests/review-integration/README.md)

Review workflow の focused unit contract:

```bash
python -m pytest agent/tests/test_phase7.py agent/tests/test_review_workflow.py
```

### Real Codex Smoke

```bash
RUN_CODEX_SMOKE_TEST=1 python3 agent/integration-tests/codex-execution/run.py --real-codex
RUN_CODEX_SMOKE_TEST=1 python3 agent/integration-tests/codex-execution/run.py --real-codex --all-cases
```

### Real GitHub Actions Integration

```bash
python agent/integration-tests/github-actions/run.py --repo OWNER/REPO
```

### Real GitHub Delivery E2E

```bash
python -m pip install -r agent/integration-tests/github-pr-e2e/requirements.txt
python agent/integration-tests/github-pr-e2e/self_test.py
python agent/integration-tests/github-pr-e2e/run.py --repo OWNER/REPO
```

詳細: [GitHub delivery E2E guide](integration-tests/github-pr-e2e/README.md)

### Real GitHub Review E2E

```bash
python -m pip install -r agent/integration-tests/github-review-e2e/requirements.txt
python agent/integration-tests/github-review-e2e/self_test.py
python agent/integration-tests/github-review-e2e/run.py --repo OWNER/REPO --preflight-only
python agent/integration-tests/github-review-e2e/run.py --repo OWNER/REPO
```

詳細: [GitHub review E2E guide](integration-tests/github-review-e2e/README.md)

## Failure Model

Outcome は境界の primary result、FailureClass は failure の扱い、`code` は具体的な機械可読理由です。message は人間向けで、Outcome や Code を message parsing から復元しません。

### FAILED

retry 可能な environment / control-plane failure です。Work Unit の `FAILED` は `ENVIRONMENT_FAILURE` を必要とし、GitHub API outage、permission、missing credential、network、tool execution failure などを含みます。Policy ambiguity を FAILED に落としません。

### ESCALATED

自動継続できず human decision が必要な状態です。Spec / PR / branch / HEAD / marker の不一致、repair limit、classifier uncertainty、CodeRabbit SKIPPED、MVP の ACTIONABLE human handoff などが該当します。Work Unit の typed report は `AGENT_REPAIRABLE` または `ESCALATION_REQUIRED` の FailureClass を要求します。

### SCOPE_VIOLATION

actual diff が Runtime protected、Task forbidden、または allowed scope 外へ出た専用 Outcome です。FailureClass は `ESCALATION_REQUIRED` で、Task completed、commit、push、PR 作成を許可しません。Delivery 側でも patch 適用後に再検査します。

## Extension Points / Deferred Features

- **Automatic review repair** — `review.auto_repair_enabled` の feature gate 内にあります。現行は `false` で、MVP の ACTIONABLE は human handoff です。
- **ReviewTrack refinement** — 現行は Work Unit identity、HEAD、attempt count、processed feedback identity を PR comment に保持します。Automatic repair を有効化する前に pending / resolved / escalated の区別をさらに明確化できます。
- **Internal boundaries** — Cycle / Review transaction の分割、subprocess policy の集約、GitHub API payload の小さな DTO 化、Task Spec semantic validation の強化が可能です。

これらは現行の Runtime Edit Policy、actual diff、typed Outcome、identity binding、human merge boundary を弱めずに拡張する必要があります。

## Troubleshooting

### Invalid Task Spec

`validate-spec.py` を実行し、[`TEMPLATE.md`](../specs/tasks/TEMPLATE.md) と Schema を確認します。必須 H1 / H3、Frontmatter type、duplicate / missing dependency、cycle が主な原因です。Schema が通っても Runtime protected path と明白に overlap する `allowed_paths` は実行前に拒否されます。

### Dirty Worktree

Orchestrator は agent 由来差分と既存変更を区別できないため、開始時の想定外 uncommitted change を `DIRTY_WORKTREE` で fail closed にします。ユーザー変更を commit するか別の安全な workspace へ移してから再実行してください。

### Scope Violation

Codex の応答ではなく `git status` / `git diff` の actual paths を確認します。Runtime protected path、Task `forbidden_paths`、`allowed_paths`、rename の旧新 path、untracked file を確認してください。Task Spec を自動的に広げて回避しないでください。

### Missing Codex Credential

ローカルでは pinned Codex CLI の導入と `CODEX_API_KEY` の認証経路を確認します。GitHub Actions では Repository Secret が Orchestrator step に設定されていることを確認します。Secret 値を report やログへ貼り付けないでください。

### GitHub Permission or Token Issue

Workflow job permissions、`GITHUB_TOKEN`、PR 作成専用 `AGENT_PR_PAT`、Actions の PR 作成許可、branch protection を確認します。PAT は `create_pull()` 以外へ流用せず、E2E harness の `gh` credential と Production Secrets を混同しないでください。

### Review Does Not Converge

current PR HEAD に対する CodeRabbit Check / commit status、configured actor / app slug / context、classifier Secret、review workflow run、tracking comment、exclusive label を確認します。`auto_repair_enabled: false` では ACTIONABLE が ESCALATED になるのは意図した挙動です。詳細な診断と timeout classification は [Review E2E guide](integration-tests/github-review-e2e/README.md) を参照してください。
