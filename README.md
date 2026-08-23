# md-agent-pipeline

## Overview

`md-agent-pipeline` は、人間が Markdown で定義した Task Spec を、GitHub Actions 上の決定論的 Orchestrator が OpenAI Codex CLI へ安全に委譲するためのパイプラインです。Codex は実装を担当し、Orchestrator は Work Unit の同一性、編集範囲、検証、再試行、Git、Pull Request、失敗時の扱いを機械的に管理します。

全体の流れは、Markdown Task Spec → GitHub Actions → Deterministic Orchestrator → Codex CLI → Scope / Validation → Delivery → Pull Request です。作成された Pull Request は CodeRabbit が非同期レビューし、Review Orchestrator が現在の PR 状態を再取得して分類結果へ決定論的ポリシーを適用したうえで、人間へ判断を引き渡します。

現在の MVP は Pull Request 作成とレビュー収束までを対象とし、最終的なレビューと merge は人間が所有します。

## Motivation

Codex CLI を CI から直接呼ぶだけでは、モデルの判断とリポジトリの制御権限が同じ境界に集まり、再実行時の整合性や失敗時の意味が曖昧になります。このプロジェクトでは、LLM と control plane の役割を分離します。

- LLM は、Task Spec とリポジトリの状態を読んで実装判断を行います。
- Scope、Identity、Validation、Retry、Git、Pull Request、Failure semantics は deterministic code が所有します。
- Prompt はモデルへの指示であり、security boundary ではありません。許可判定は設定、実際の Git 差分、Schema、GitHub API の現在値から行います。

この分離により、LLM の柔軟な実装能力を利用しながら、CI/CD の権限と停止条件を監査可能なコード側に残します。

## What This Project Does

- Markdown Task Spec driven execution
- Codex CLI による Task 単位の実装
- Runtime Edit Policy と実 Git 差分による deterministic scope enforcement
- Task validation、Final Verification、bounded repair
- canonical Spec path と digest を含む Work Unit identity binding
- Orchestrator 所有の commit、push、GitHub Pull Request delivery
- CodeRabbit による asynchronous review
- semantic classifier と deterministic review policy
- READY / FAILED / ESCALATED 状態を伴う human handoff

内部モジュールと実行方法は [Orchestrator Developer Guide](agent/README.md) を参照してください。

## Architecture Overview

```mermaid
flowchart LR
    H1["Human<br/>intent and Task Spec ownership"] --> S["Markdown Task Spec"]
    S --> G["GitHub Actions<br/>trigger and environment"]
    G --> O["Deterministic Orchestrator<br/>identity / scope / validation"]
    O --> C["Codex CLI<br/>implementation judgment"]
    C --> O
    O --> D["Delivery<br/>verify / commit / push"]
    D --> P["Pull Request"]
    P --> CR["CodeRabbit<br/>asynchronous review"]
    CR --> R["Review Orchestrator<br/>collect / classify / policy"]
    R --> H2["Human<br/>review and merge decision"]
```

GitHub Actions は trigger、実行環境、権限分離、artifact 受け渡しを担当します。実装判断は Codex、実行と配送の可否判断は Orchestrator、最終判断は人間の責務です。

## End-to-End Flow

1. **DEFINE** — 人間が目的、非目標、禁止事項、編集範囲、Task、検証方法を Markdown Task Spec に定義します。
2. **TRIGGER** — Task Spec の変更または明示的な dispatch が GitHub Actions を起動します。
3. **EXECUTE** — Orchestrator が Task を決定論的に選択し、Codex CLI へ実装を委譲します。
4. **VALIDATE** — Orchestrator が実際の Git 差分を scope と照合し、Task validation と Final Verification を実行します。修復可能な失敗だけを上限付きで再試行します。
5. **DELIVER** — 検証済み report と patch を別の権限境界で再検証し、成功時だけ commit、push、Pull Request 作成を行います。
6. **REVIEW** — CodeRabbit の非同期レビューを契機に、Review Orchestrator が current PR HEAD と feedback を API から再取得し、semantic classification と deterministic policy を適用します。
7. **HUMAN DECISION** — 人間が READY または ESCALATED の文脈を確認し、修正、再実行、または merge を判断します。

## Key Design Principles

- **Prompt is not a security boundary.** Prompt 内の許可表現ではなく、Repository-controlled policy と actual diff が編集可否を決めます。
- **Git actual diff is the source of truth for scope.** Codex の自己申告ではなく、tracked / untracked / rename / delete を含む実差分を検査します。
- **Task Spec is Human-owned.** 目的、Task、scope、validation は人間が定義し、Runtime Edit Policy により Codex から保護されます。
- **Codex does not own Git or the GitHub control plane.** Codex は commit、push、PR 作成、merge を行わず、GitHub credential も受け取りません。
- **`.agent/state` is ephemeral runtime metadata.** ローカルまたは同一 run 内の実行補助であり、GitHub Actions の durable resume source ではありません。
- **Git / PR / GitHub are durable reconciliation sources.** 配送済み Work Unit と review tracking は durable な GitHub 状態から照合します。
- **Ambiguous state fails closed.** identity、branch、HEAD、marker、terminal evidence が一意に確認できない場合は自動継続しません。
- **Automatic merge is not performed.** merge は常に人間の責務です。

## Safety and Control Boundaries

- **Runtime Edit Policy (RF-01)** — Repository-controlled な `specs/**`、.`agent/**`、`agent/**`、`.github/**` は Task Spec から解除できない `protected paths` です。Codex / Repair の成果物として変更できず、`allowed_paths` で編集可能領域へ上書きすることはできません。
- **Work Unit Identity Binding (RF-03)** — `spec_id`、canonical `spec_path`、`spec_sha256`、`base_branch`、`target_branch` を report、PR marker、review tracking の境界で照合します。
- **Complete Review Semantic Context (RF-04)** — classifier と feature-gated Review Repair には、Objective から全 Task、Final Verification までの完全な semantic context を渡します。
- **Typed Outcome / WorkUnitReport validation (RF-05)** — 境界ごとの typed Outcome と strict Schema / runtime invariant により、raw string や互換 boolean だけで配送を認可しません。
- **Primary Result / GitHub failure notification isolation (RF-09)** — Primary Result確定後のGitHub failure notificationをsecondary effectとして扱います。Job Summaryとstructured eventを先に確定し、comment、label、Issueの通知失敗はPrimary Resultを再分類せずsecondary diagnosticとして記録します。

長期的に維持する詳細な Architecture / Control Plane Contract は [Design Contracts](docs/design-contracts.md) にまとめています。

## Repository Structure

```text
agent/                 Deterministic Orchestrator and developer guide
specs/tasks/           Human-owned Markdown Task Specs
.agent/state/          Ephemeral runtime metadata (not durable resume state)
.github/workflows/     Execute / delivery and asynchronous review workflows
docs/                  Architecture and control-plane documentation
```

責務別の module 構成は [agent/README.md](agent/README.md#module-structure) を参照してください。

## Current MVP Scope

Implemented:

- Task Spec → Codex → Scope / Validation → Pull Request
- Task 単位の bounded repair と Delivery 側の再検証
- asynchronous CodeRabbit review
- semantic classification と deterministic review / policy enforcement
- READY / FAILED / ESCALATED による human handoff

Deferred or intentionally disabled:

- automatic review repair — 実装経路は feature-gated で保持されていますが、現在の `review.auto_repair_enabled` は `false` です。ACTIONABLE review は人間へ handoff されます。
- automatic merge — 実装せず、人間の判断に限定しています。
- `.agent/state` からの durable execution resume — GitHub Actions の rerun は Task の途中から再開せず、execute を最初から再実行します。

## Quick Start

Python 3.11 以上を使用します。ローカルで Orchestrator の基本契約を確認するだけなら、Codex や GitHub credential は不要です。

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

Lint、CLI、Integration / E2E の実行方法は [Developer Guide](agent/README.md#development-setup) に分離しています。

## Documentation

- [Orchestrator Developer Guide](agent/README.md) — Orchestrator architecture、configuration、CLI、development、testing
- [Design Contracts](docs/design-contracts.md) — 長期維持すべき architecture / control-plane contracts
- Integration guides:
  [Task orchestration](agent/integration-tests/task-orchestration/README.md) ·
  [Codex execution / Real Codex smoke](agent/integration-tests/codex-execution/README.md) ·
  [Scope / Validation / Repair](agent/integration-tests/scope-validation-repair/README.md) ·
  [GitHub Actions](agent/integration-tests/github-actions/README.md) ·
  [Git / PR / Observability](agent/integration-tests/git-pr-observability/README.md) ·
  [Review integration](agent/integration-tests/review-integration/README.md)
- Real E2E guides:
  [GitHub delivery E2E](agent/integration-tests/github-pr-e2e/README.md) ·
  [GitHub review E2E](agent/integration-tests/github-review-e2e/README.md)

各 Integration / E2E README が、必要な環境、権限、実行、証跡、cleanup の詳細を所有します。

## Roadmap / Known Limitations

- Automatic review repair は安全側の feature gate の内側にあり、有効化前に ReviewTrack の durable state model をさらに整理する必要があります。
- Cycle / Review の transaction script、subprocess policy、GitHub API DTO 境界には、挙動を変えずに分割できるリファクタリング余地があります。
- Test harness と Task Spec semantic validation は段階的に整理できますが、actual diff enforcement と fail-closed policy が現在の安全境界です。

詳細なリファクタリング履歴や管理項目は README へ複製せず、実装と専用の管理資料で扱います。
