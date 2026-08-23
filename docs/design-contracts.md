# Design Contracts

[Project overview](../README.md) · [Orchestrator Developer Guide](../agent/README.md)

## Purpose

この文書は、`md-agent-pipeline` のリファクタリングや機能追加で維持すべき Architecture / Control Plane Contract の Source of Truth です。特定 Phase の履歴や review 管理票ではなく、現在の実装が依存する ownership、identity、authorization、failure、human boundary を記述します。

内部実装は分割・置換できますが、ここに記載する authority の移動、fail-open 化、credential 境界の縮退は互換なリファクタリングではありません。変更する場合は明示的な設計判断、threat model の再評価、対応する contract test が必要です。

## Ownership Model

| Actor | Authoritative responsibility | Boundary |
|---|---|---|
| Human | Task Spec の意図、scope、acceptance、最終レビュー、merge decision | 自動処理は Human-owned Spec を書き換えて権限を拡張しない |
| GitHub Actions | trigger、runner environment、job permissions、artifact transfer、concurrency | domain policy を Workflow expression や shell に複製しない |
| Orchestrator | Spec / Work Unit identity、selection、scope、validation、retry、Git / PR、review policy、failure semantics | LLM の自然言語出力を authorization にしない |
| Codex | repository inspection、implementation judgment、workspace edit | Git / GitHub control-plane authority、merge authority、success authority を持たない |
| CodeRabbit | asynchronous review feedback と terminal evidence | repair action、READY、merge を決定しない |

GitHub Actions、Codex、CodeRabbit は Orchestrator の判定を置き換えません。Orchestrator も Human-owned Task Spec の目的を推測で変更しません。

## Security and Control Principles

### Prompt Is Not a Security Boundary

Prompt は Codex と classifier へ期待動作を伝える semantic input です。Prompt 内の「編集してよい」「禁止する」という文章だけでは authority を付与または剥奪できません。Security / control enforcement は Repository-controlled configuration、typed data、actual Git diff、GitHub API の current state、deterministic policy で行います。

### Runtime Protection Cannot Be Widened by a Task Spec

Repository Runtime Edit Policy は `specs/**`、`.agent/**`、`agent/**`、`.github/**` を protected path とします。Task Spec の `allowed_paths` はその内側で Task 固有の最大編集範囲を定義するだけで、protected path を許可し直すことはできません。

評価順は次を維持します。

```text
Repository Protected DENY
> Task Forbidden DENY
> Task Allowed ALLOW
> Default DENY
```

明白な policy overlap を事前拒否する semantic guard は defense in depth です。最終的な scope authorization は actual diff に対して必ず行います。

### Git Actual Diff Is Authoritative for Scope

Scope は Codex の final message、変更ファイルの自己申告、prompt compliance から判断しません。tracked / untracked、rename の旧新 path、delete、必要な ignored runtime path を含む実際の Git changes を検査します。

Task cycle が Orchestrator-owned current state file を内部更新として扱う場合も、Codex 前後の fingerprint が一致することを条件にします。改変、別 state file、unsafe file type は fail closed です。Delivery は patch 適用後の actual diff から `.agent/state/**` を除外しません。

### Codex Has No GitHub Control-Plane Authority

Codex subprocess には GitHub write token、PR creation PAT、review classifier credential などの GitHub control-plane credential を付与しません。PR、label、comment、Issue、merge などの authenticated GitHub control-plane operation を実行する authority は Orchestrator のみが持ちます。Codex は Git commit / push も所有しません。

### Git Write Is Orchestrator-Owned

Patch 適用、staging、commit、push、PR 作成、および feature-gated Review Repair の commit / push は Orchestrator が所有します。新規 Delivery では patch 適用や staging などの検証用 local Git mutation を Orchestrator が管理し、Final Verification 成功前に commit / push / Pull Request creation など、検証済み成果を確定・公開する delivery write を行いません。Force push、amend、rebase、history rewrite、automatic merge は許可しません。

## Work Unit Identity

Work Unit identity は次の 5 field に限定します。

| Field | Contract |
|---|---|
| `spec_id` | Human-owned Task Spec の stable ID |
| canonical `spec_path` | Task Spec directory 配下の repository-relative POSIX path |
| `spec_sha256` | original Task Spec source を CRLF / CR から LF へ正規化した UTF-8 bytes の SHA-256 |
| `base_branch` | Pull Request の human-owned target side |
| `target_branch` | Orchestrator が delivery する feature branch |

この identity は Execute の `report.json`、PR body の Work Unit marker、ReviewTrack へ binding します。Delivery と Review は current Task Spec / PR marker / tracking state の一致をそれぞれの trust boundary で検証します。

`base_sha` は patch と Delivery parent の整合性を保証する別の field で、Work Unit identity ではありません。Pull Request の HEAD SHA は review repair や新しい commit で変化する mutable state であり、Work Unit identity に加えません。

### Candidate Selection and Reuse Authorization

既存 PR reconciliation は 2 段階です。

1. **Candidate selection** — target branch の open PR が 0 または 1 件であることを確認し、candidate の GitHub head / base refs と marker の `spec_id` / `base_branch` / `target_branch` を照合します。
2. **Reuse authorization** — candidate marker の canonical `spec_path` と `spec_sha256` を含む 5-field identity の完全一致を要求します。

Selection を通ったことは authorization ではありません。古い marker が path / digest を持たない場合、同じ branch に別 Work Unit がある場合、複数 PR、malformed / inconsistent state は自動 reuse せず ESCALATED とします。

## Execute / Delivery Boundary

Execute と Delivery の間では `report.json` と `changes.patch` を検証対象 artifact として扱います。runner workspace や自然言語ログを durable authorization source にしません。

### Report Contract

`report.json` は strict Work Unit Report Schema と runtime invariant を満たす必要があります。少なくとも次を binding します。

- schema version と typed `WorkUnitOutcome`
- Spec ID / canonical path / source digest
- execution base SHA と target branch
- Execution State、completed Tasks、repair count
- changed-file manifest と validation history
- patch filename と patch SHA-256
- `FailureClass` と optional machine-readable `code`

互換 boolean (`final_verification_passed`、`validation_passed`、`scope_allowed`) は Outcome から導出します。Delivery authorization はこれらの raw boolean ではなく typed Outcome と report invariant を使用します。

### Outcome, FailureClass, and Code

- **Outcome** は境界の primary state です。Work Unit、Delivery、Review それぞれの許可された state machine を表します。
- **FailureClass** は `AGENT_REPAIRABLE`、`ENVIRONMENT_FAILURE`、`ESCALATION_REQUIRED` の failure semantics を表します。
- **Code** は `DIRTY_WORKTREE`、`SPEC_IDENTITY_MISMATCH`、`REVIEW_ATTEMPT_LIMIT` のような具体的理由です。message parsing の代替ではありません。

Outcome / FailureClass / Code の組み合わせは validation し、矛盾した report / result は fail closed です。`SCOPE_VIOLATION` は独立 Outcome で、commit authorization を持ちません。

### Delivery Authorization Order

新規 Delivery は次の順序を維持します。

```text
strict report validation
→ current Spec identity / digest match
→ patch digest match
→ PR candidate selection / reuse authorization
→ target branch at report base SHA
→ clean worktree
→ patch apply
→ actual diff Scope
→ changed-file manifest match
→ Final Verification
→ commit
→ push
→ Pull Request creation
```

すでに完全認可された同一 Work Unit の open PR は durable delivery result として reuse できます。その場合は patch apply、Final Verification、commit、PR create を再実行しません。Reuse path と新規 Delivery path を混同せず、reuse で新規 `PR_CREATED` event を発行しません。

## Review Boundary

### Wake-Up Payload Is Not the Source of Truth

CodeRabbit の completed `check_run` または non-pending commit `status` event は Review workflow を起こす signal にすぎません。Event payload の comment、conclusion、PR HEAD だけで review result を決めません。

Prepare は GitHub API から current PR を取得し、event PR identity、fork boundary、current `pull.head.sha`、Work Unit marker を照合します。Review job は exact current HEAD を checkout し、開始後にも PR HEAD を API から再取得して expected workspace SHA と一致させます。

Current HEAD の CodeRabbit Checks、commit statuses、reviews、review comments、issue comments を再取得し、configured actor / app slug / context と head association から current evidence を構成します。古い HEAD、unknown terminal、複数または不一致 identity は fail closed です。

### Classifier and Policy Have Separate Authority

Classifier は review comment が Task Spec とどう semantic に整合するかを Structured Output で分類するだけです。technical correctness や repair authorization を所有しません。

Classifier output は必ず deterministic Policy を通します。Policy は classification、feature gate、confidence、referenced paths、Runtime Edit Policy を評価し、IGNORE / FIX / ESCALATE を決めます。Repair attempt limit は Review Orchestrator が別の deterministic guard として適用します。Classifier の自然言語 reason や confidence だけで delivery write を許可しません。

### Complete Semantic Context

Classifier と Review Repair には次を含む完全な Task Spec context を定義順、無 truncate で渡します。

- Spec ID / title
- Objective / Non-Goals
- Architecture Invariants / Forbidden Actions
- 全 Task の ID / title / dependency / Requirement / Acceptance Criteria / Validation
- Final Verification

Codex Runner API の都合で選ばれる `runner_task` は semantic authority ではありません。最後の Task、review comment の path、または CodeRabbit summary だけへ context を縮小してはなりません。Repair を行う場合は全 Task Validation と Final Verification を再実行します。

### Current MVP Review Policy

Current HEAD の CodeRabbit terminal が COMPLETED し、未処理 ACTIONABLE feedback がない場合だけ `READY_FOR_HUMAN` を許可します。Feedback が 0 件でも COMPLETED evidence があれば READY にできます。SKIPPED、failure family、ambiguous success、out-of-scope、conflict、uncertain は READY にしません。

現在は `review.auto_repair_enabled: false` です。ACTIONABLE feedback は confidence にかかわらず `ESCALATED` となり、人間へ handoff します。Automatic repair を有効化するときも本節の identity、context、policy、scope、validation contract を維持する必要があります。

## State and Reconciliation

`.agent/state` は local / in-run execution metadata であり、GitHub Actions の durable resume source ではありません。MVP の runtime JSON は commit せず、workflow artifact として次 run へ復元しません。

GitHub Actions rerun は Task 途中から resume せず、新しい ephemeral Execution State で execute を最初から行います。Execute は既存 feature branch や PR を completion proof として Codex を skip しません。

Durable reconciliation source は Git commit graph、branch refs、Pull Request、PR marker、GitHub API current state、Orchestrator-owned review tracking comment です。Delivery は同一 Work Unit の既存 PR を再利用でき、Review は current HEAD に binding された processed feedback と attempt count を PR comment から復元します。

Local `persist_state=True` の interrupted-run recovery と GitHub durable reconciliation は別の機能です。前者を cross-run GitHub Actions resume と表現してはなりません。

## Failure and Notification Boundary

Delivery の primary failure handling は次を確定してから GitHub failure notification を試行します。

1. typed Primary Result (`FAILED` または `ESCALATED`)
2. machine-readable FailureClass / Code
3. Job Summary
4. terminal structured event と `WORKFLOW_COMPLETED`

Review control-plane failure は typed `ReviewResult` と Primary structured event (`FAILED` または `REVIEW_ESCALATED`) を先に確定し、その後に failure label / comment を best effort で試行します。Review はこの経路で Job Summary や `WORKFLOW_COMPLETED` を生成しません。

Delivery の GitHub comment / failure label / Issue と、Review control-plane failure 後の label / comment は secondary effect です。Notification API failure は primary Outcome を変更せず、元の error を別 category に再分類せず、Summary や terminal event を上書きしません。失敗は secret を redaction した bounded `NOTIFICATION_FAILED` diagnostic として no-throw で記録します。

PR lookup が失敗した場合に、同じ GitHub outage を無視して Issue fallback を成功扱いしてはなりません。Comment と label は独立して best effort を試行できます。

READY label、review tracking、normal escalation transition など review convergence 自体を表す durable writes は failure notification ではありません。これらを一律 best effort 化して convergence state を曖昧にしてはなりません。

## Human Boundaries

- **Task Spec is Human-owned.** Codex、CodeRabbit、Orchestrator は Objective、Non-Goals、Allowed Paths、Acceptance Criteria を自動変更して権限や目的を広げません。
- **Automatic merge is not performed.** READY は merge authorization ではなく、人間がレビューできる状態を示します。
- **ACTIONABLE review is a human handoff in the current MVP.** `auto_repair_enabled: false` のため、自動修正せず ESCALATED と必要な文脈を提示します。
- **Ambiguity requires human resolution.** Identity mismatch、branch divergence、uncertain classification、repair limit、CodeRabbit ambiguous / skipped terminal を推測で解消しません。

Human は PR diff、Task Spec、validation evidence、CodeRabbit feedback、Orchestrator Summary を確認し、必要なら Task Spec または implementation を明示的に変更したうえで再実行し、最終的に merge を判断します。
