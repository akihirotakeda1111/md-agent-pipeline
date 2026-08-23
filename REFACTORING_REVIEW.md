# コードレビュー／リファクタリング管理票

## 対応状況ダッシュボード

| ID | Priority | 概要 | Status | Owner | Target | Issue / PR | Verification |
|---|---|---|---|---|---|---|---|
| RF-01 | HIGH | Runtime Codexの保護pathをhard policy化 | DONE | — | 対応済み | [#36](https://github.com/akihirotakeda1111/md-agent-pipeline/pull/36) | Unit PASS／state directory・temp file系の追加hardeningはrevert済み |
| RF-02 | MEDIUM* | Review trackingの状態モデルを自動Repair再開前に整理 | OPEN | — | 自動Repair有効化前 | — | 一部緩和済み |
| RF-03 | HIGH | Phase 6/7間でTask Spec内容をbind | DONE | — | 対応済み | [#37](https://github.com/akihirotakeda1111/md-agent-pipeline/pull/37) | Unit PASS |
| RF-04 | HIGH | Classifier／Review repairへ正しいTask contextを渡す | DONE | — | 対応済み | [#38](https://github.com/akihirotakeda1111/md-agent-pipeline/pull/38) | Unit PASS／表現差あり |
| RF-05 | MEDIUM | outcome/failure/reportモデルの型付け | DONE | — | 対応済み | [#39](https://github.com/akihirotakeda1111/md-agent-pipeline/pull/39) | Unit PASS |
| RF-06 | MEDIUM | Review/Cycle transaction scriptの分割 | OPEN | — | 段階対応 | — | 未実施 |
| RF-07 | MEDIUM | subprocess security／command policyの集約 | OPEN | — | Phase 7完了前推奨 | — | 未実施 |
| RF-08 | MEDIUM | GitHub API境界のDTO化 | OPEN | — | Phase 7完了後 | — | 未実施 |
| RF-09 | MEDIUM | failure notificationをbest effort化 | DONE | — | 対応済み | [#40](https://github.com/akihirotakeda1111/md-agent-pipeline/pull/40) | Unit PASS |
| RF-10 | MEDIUM | unit/integration/Real E2E構造の整理 | OPEN | — | Phase 7完了後 | — | RF別unit分割は一部実施 |
| RF-11 | MEDIUM | Task Spec semantic validationの追加 | OPEN | — | Phase 7完了後 | — | protected overlapは一部対応済み |
| RF-12 | LOW | config/promptのsource of truth整理 | OPEN | — | MVP後 | — | scope/review contextは一部共有化 |
| RF-13 | LOW | 未使用／到達不能／旧Phaseコード整理 | OPEN | — | MVP後 | — | 未実施 |
| RF-14 | LOW | Git filename parserのNUL-safe化 | OPEN | — | MVP後 | — | 未実施 |
| RF-15 | LOW | GitHubClient timeout設定の有効化 | OPEN | — | MVP後 | — | 未実施 |

> **Priority注記:** RF-02は現在のMVP構成では`MEDIUM`。自動Repairを有効化する前には`HIGH`として扱う。

## HIGH priority

### RF-01 — Runtime Codexの保護対象pathをhard policy化する

- **Status:** `DONE`
- **対象:** `agent/config.py::RuntimeEditPolicy`、`agent/scope.py`、`agent/cycle.py`、`agent/state.py`、`agent/delivery.py`、`agent/review_loop.py`、`agent/codex_runner.py`、`agent/repair.py`、`agent/review_prompt.py`
- **コード根拠:** [config.py L77](agent/config.py#L77)、[scope.py L47](agent/scope.py#L47)、[cycle.py L450](agent/cycle.py#L450)、[state.py L26](agent/state.py#L26)、[delivery.py L237](agent/delivery.py#L237)、[review_loop.py L267](agent/review_loop.py#L267)
- **対応前の問題:** scope判定がTask Specの`allowed_paths`と任意の`forbidden_paths`だけに依存し、Human/Orchestrator/Platform-owned pathをTask Specから解除できた。current state fileも実差分から無条件除外され、Codexによる改変とOrchestrator自身の更新を区別できなかった。
- **実施内容:** Repository config必須のfrozen `RuntimeEditPolicy`を追加し、`specs/**`、`.agent/**`、`agent/**`、`.github/**`をprotected pathとして保持する。判定を`Protected DENY > Task Forbidden DENY > Task Allowed ALLOW > Default DENY`へ統一し、Implementation、Validation Repair、Review、Delivery、CLIへ適用した。`run_task_cycle()`と`run_work_unit()`の両入口でsemantic guardを行い、run開始時の同じConfig objectを再利用する。current state fileはCodex前後のfingerprintが一致した場合だけscope成果物から除外し、他のstate変更や改変は`STATE_TAMPERED / SCOPE_VIOLATION`として停止する。
- **なぜリファクタリングが必要だったか:** Promptをsecurity boundaryにせず、誤ったTask SpecやLLMの指示逸脱があってもprotected pathを成果物・Commit・Push・PRへ進めないため。
- **変更影響範囲:** Spec、Scope、Cycle、Delivery、Review repair、prompt、Phase 2/4/6/7 tests。
- **対応時期:** 対応済み（PR #36）。
- **関連テスト:** `agent/tests/test_runtime_edit_policy.py`、`agent/tests/test_scope.py`、`agent/tests/test_phase6.py`、`agent/tests/test_phase7.py`。
- **実装済み回帰テスト:** semantic guardの両入口、Config 1回load、`specs/**`、`.github/**`、exact protected file、rename、current/other state、symlink非follow、Implementation／Repair／Delivery／Reviewのprotected path拒否。
- **壊してはいけないContract:** Architecture Ownership、I-01、I-02、I-05、promptはsecurity boundaryではないこと、Phase 6の「`.agent/state/**`をScope検査から除外しない」。
- **対応メモ:** 当初検討したstate directoryのsymlink検査、state保存用temp fileのexclusive createおよびtemp file側のsymlink非followといった追加hardeningは、影響範囲が大きいためrevert済みで現時点では未対応。一方、current state fileのfingerprint、fingerprint時のsymlink非follow、regular-file check、Codex前後のattestationは現行実装に残っている。現行fingerprintがattestする対象はcurrent state fileだけである。ただしRF-01の主目的であるRepository-owned protected path、actual diff enforcement、current state fileのCodex前後attestationは実装済みであるため、revertした追加hardeningはRF-01完了条件やPhase 7 blockerに含めない。必要性を再評価する場合は別follow-upとして扱う。

### RF-03 — Work UnitをTask Spec pathとdigestへbindする

- **Status:** `DONE`
- **対象:** `agent/spec.py::WorkUnitIdentity`、`agent/workunit.py`、`agent/pr.py`、`agent/reconcile.py`、`agent/delivery.py`、`agent/review_prepare.py`、`agent/review_loop.py`、`agent/review_track.py`
- **コード根拠:** [spec.py L83](agent/spec.py#L83)、[workunit.py L240](agent/workunit.py#L240)、[pr.py L22](agent/pr.py#L22)、[reconcile.py L98](agent/reconcile.py#L98)、[delivery.py L282](agent/delivery.py#L282)、[review_prepare.py L136](agent/review_prepare.py#L136)、[review_track.py L17](agent/review_track.py#L17)
- **対応前の問題:** PR markerとReviewTrackが`spec_id/base_branch/target_branch`しか保持せず、PR作成後にTask Spec本文やpathが変わっても同一Work Unitとして扱える状態だった。
- **なぜリファクタリングが必要だったか:** 「同じbranchまたは同じSpec ID」を「同じ仕事」と誤認せず、Execute artifact、PR、Review policyをHuman-owned Task Specの同一内容へbindするため。
- **実施内容:** `WorkUnitIdentity`を`spec_id / canonical spec_path / spec_sha256 / base_branch / target_branch`で定義した。digestはraw Task Spec sourceの改行をLFへ正規化してSHA-256化する。ReportとPR markerへpath/digestを保持し、Deliveryではidentityとpatch digestを既存PR reconciliationより前に検証する。PR候補探索条件は従来の3-field＋GitHub refsを維持し、reuse authorizationだけがpath/digest完全一致を要求する。Reviewはcurrent PR HEAD上のmarker pathからSpecを再取得し、ReviewTrackはschema version 2で同じidentityへbindする。
- **変更影響範囲:** Report、PR marker schema、reconcile、review prepare、tracking、Phase 6/7 integration、Real E2E。
- **対応時期:** 対応済み（PR #37）。
- **関連テスト:** `agent/tests/test_rf03_spec_identity.py`、Phase 6 report context mismatch tests、Phase 7 current HEAD／identity tests。
- **実装済み回帰テスト:** newline正規化、canonical path、Deliveryのreconcile前拒否、旧3-field marker、race reconciliation、ReviewTrack v2、PR作成後のSpec本文／path変更、digest一致のHEAD更新。
- **壊してはいけないContract:** wake-up payloadをSource of Truthにしないこと、current HEADのAPI再取得、Human-owned Task Spec、既存PRの安全なreconciliation。
- **対応メモ:** 当初案の`delivery_base_sha`は`WorkUnitIdentity`のfieldには追加していない。`base_sha`は従来どおりDelivery整合性で別途検証し、Work Unit identity自体は上記5 fieldに限定している。それ以外は記載方針どおり実装済み。

### RF-04 — ClassifierとReview Repairへ完全なTask Spec文脈を渡す

- **Status:** `DONE`
- **対象:** `agent/review_context.py`、`agent/review_classify.py::_request_body`、`agent/review_prompt.py`、`agent/prompts/review-classify.md`、`agent/prompts/review-repair.md`、`agent/review_loop.py::_apply_review_fix`
- **コード根拠:** [review_context.py L8](agent/review_context.py#L8)、[review_classify.py L93](agent/review_classify.py#L93)、[review_prompt.py L17](agent/review_prompt.py#L17)、[review-repair.md L27](agent/prompts/review-repair.md#L27)、[review_loop.py L557](agent/review_loop.py#L557)
- **対応前の問題:** ClassifierがObjective、Non-Goals、TaskごとのRequirement／Acceptance Criteria／Validation、Final Verificationを受け取らず、Review Repairでは最後のTaskがsemantic contextとして扱われていた。
- **なぜリファクタリングが必要だったか:** multi-task Specの前半TaskやTask横断findingでも、Task Spec全体との意味的整合性を確認し、scope内というだけでSpecと衝突する修正を受け入れないため。
- **実施内容:** `format_review_task_context()`を追加し、Spec ID／Title、Objective、Non-Goals、Architecture Invariants、Forbidden Actions、全Taskのid/title/depends_on/Requirement/Acceptance Criteria/Validation、Final VerificationをClassifierとReview Repairへ定義順・無truncateで渡す。Classifierはtechnical correctnessではなくTask Specとのsemantic alignmentだけを分類し、`ACTIONABLE`を実装修正候補に限定した。Review Repair Promptではfindingを未検証のcandidateとして扱い、current repository上の前提確認を要求する。全Task ValidationとFinal Verification、context縮小retry禁止も維持する。
- **変更影響範囲:** Classifier request、prompt、Codex runner stage model、multi-task tests。
- **対応時期:** 対応済み（PR #38）。
- **関連テスト:** `agent/tests/test_rf04_review_context.py`、既存Phase 7 classifier／policy tests。
- **実装済み回帰テスト:** full contextとtask順序、task-1／cross-task finding、fact verification Prompt、全Task Validation、Classifier／Codex context縮小retry禁止、Policy feature gate。
- **壊してはいけないContract:** Classifierはsemantic classificationのみ、Structured Output、deterministic Policy、original Task Spec、全Task semantic context、`runner_task`をsemantic authorityにしないこと。
- **対応メモ:** `_apply_review_fix()`の`runner_task = spec.tasks[-1]`はCodex Runnerの既存task引数／diagnostic metadataとして残るが、Review Promptのsemantic contextには使用しない。また`REPAIR_BLOCKED`はPrompt protocolであり、OrchestratorはCodex final messageを専用codeへ変換しない。Codexが変更しなければ実際にはno-change guardで`ESCALATED / REVIEW_FIX_VALIDATION_FAILED`となる。Commit／Pushを行わない安全側の停止は満たすが、外部結果が`REPAIR_BLOCKED` codeになるわけではない。

## MEDIUM priority

### RF-02 — Review trackingの状態モデルが将来の自動Repairに対して粗い

- **Status:** `OPEN`（一部緩和済み）
- **Priority:** 現在は`MEDIUM`。`review.auto_repair_enabled: true`へ変更する前は`HIGH`として対応必須。
- **対象:** `agent/review_loop.py`、`agent/review_track.py`、`agent/labels.py`
- **コード根拠:** [review_loop.py L267](agent/review_loop.py#L267)、[review_loop.py L404](agent/review_loop.py#L404)、[review_loop.py L514](agent/review_loop.py#L514)、[review_loop.py L861](agent/review_loop.py#L861)、[review_track.py L33](agent/review_track.py#L33)
- **現在実装済みの緩和策:** Productionでは`review.auto_repair_enabled: false`のため、ACTIONABLE feedbackはCodex Repairへ進まず人間へhandoffされる。同一HEADでESCALATED/FAILED/READYになった後は、ReviewTrackの`head_sha`とGitHub terminal labelを使うsticky判定によりterminal outcomeを維持する。`test_same_head_escalated_is_sticky_against_ready`で、ESCALATED後にCodeRabbit COMPLETEDが観測されてもREADYへ戻らないことを検証している。
- **現状の問題:** `ReviewTrack`が保持するfeedback状態は`processed`だけであり、NON_ACTIONABLEとして解決済み、policy escalation済み、修復対象、修復成功済みを型として区別できない。Feature gateを有効にした場合はCodex Repair成功前にidentityとattemptが永続化される。またterminal状態はReviewTrack単独ではなく、`track.head_sha`とGitHub labelの組み合わせに暗黙依存する。
- **なぜリファクタリングが必要か:** 現在のMVP経路で「再実行だけでREADYになる」問題はsticky terminalにより緩和済みである。一方、自動Repairを再開すると、途中失敗、tracking更新とlabel更新の部分成功、push前後のcrash recoveryを`processed`だけで安全に説明しにくい。新しいcase追加時の保守コストと状態不整合リスクが残る。
- **推奨方針:** 自動Repairを有効化する前に、少なくとも`pending_repair`、`resolved_non_actionable`、`resolved_fixed`、`escalated`を区別する。Attempt開始と成功も別状態にし、`resolved_fixed`への遷移はpush成功後に限定する。MVP中は過剰なmigrationを避け、sticky terminalとfeature gateを維持して延期してよい。
- **変更影響範囲:** Tracking comment schema/version、prefilter、policy、repair、convergence、labels、idempotency、integration adapter、Real E2E evidence。
- **対応時期:** Phase 7 MVP完了のblocking itemではない。ただし自動Review Repairを有効化する前に必須。
- **既存テスト:** `agent/tests/test_phase7.py::test_same_head_escalated_is_sticky_against_ready`、auto-repair feature gate tests、classifier failure、scope violation、attempt limit、READY rerun tests、`agent/integration-tests/review-integration/integration/test_repair_git.py`。
- **追加すべき回帰テスト:** Feature gate有効時の修復失敗後の2回目run、commit後push失敗からの再実行、tracking更新成功・label更新失敗の部分成功、human resolution後の明示的な再開。
- **壊してはいけないContract:** bounded review attempt、edited commentの再処理、GitHub durable tracking、current HEAD convergence、sticky terminal、SKIPPED/failureをREADYにしないこと。
- **対応メモ:** 同一HEADのfalse READYという具体的リスクは現実装で緩和済み。RF-03でReviewTrackはschema version 2となりWork Unit identityへbindされたが、feedback stateは引き続き`processed`だけである。残課題は将来の自動Repairに向けた状態モデルの明確化。

### RF-05 — Result／report境界を型安全・fail-closed化する

- **Status:** `DONE`
- **対象:** `agent/cycle.py`、`agent/workunit.py`、`agent/schemas/work-unit-report.schema.json`、`agent/delivery.py`、`agent/review_types.py`、`agent/review_loop.py`、`agent/cli.py`
- **コード根拠:** [cycle.py L75](agent/cycle.py#L75)、[workunit.py L49](agent/workunit.py#L49)、[workunit.py L156](agent/workunit.py#L156)、[work-unit-report.schema.json](agent/schemas/work-unit-report.schema.json)、[delivery.py L57](agent/delivery.py#L57)、[review_types.py L10](agent/review_types.py#L10)、[cli.py L42](agent/cli.py#L42)
- **対応前の問題:** raw outcome文字列と互換boolean、`classification`、`code`が競合し、report load時の暗黙型変換によって壊れたartifactを正常値として受理できた。各境界とCLIが独自の文字列mappingを持っていた。
- **なぜリファクタリングが必要だったか:** Execute→Deliver artifactを検証済みcontractとして扱い、Outcome追加やfailure case変更時のraw string／boolean同期漏れを防ぐため。
- **実施内容:** `CycleOutcome`、`WorkUnitOutcome`、`DeliveryOutcome`、`ReviewOutcome`を既存文字列値のまま専用`StrEnum`化し、各Resultにruntime invariantを追加した。WorkUnitReport schema version 1でstrict type、required、Outcome／FailureClass、SHA、unknown fieldを検証し、既存Execution State schemaを再利用する。互換booleanはJSONへ残すがOutcomeから導出し、Production authorizationには使わない。Repair limitは`ESCALATED + AGENT_REPAIRABLE + REPAIR_ATTEMPT_LIMIT`とした。新規Delivery gateとCLI mappingをEnumへ変更し、RF-03のidentity／digest／reconciliation順序と既存exit codeは維持する。
- **変更影響範囲:** Cycle、WorkUnit、Delivery、CLI、report schema、adapters、tests。
- **対応時期:** 対応済み（PR #39）。
- **関連テスト:** `agent/tests/test_rf05_outcomes.py`、`agent/tests/test_phase6.py`のcommit/PR gate、Phase 4 repair-limit integration。
- **壊してはいけないContract:** no commit before validation、no PR before Final Verification、FAILED/ESCALATED分類、artifact digest/context照合。
- **対応メモ:** 互換性優先で`final_verification_passed`、`validation_passed`、`scope_allowed`、`skip_reason`、JSON key `classification`は削除していない。例外的なPreparation Error reportでは、壊れたpersisted stateのbranchやunknown taskを診断artifactへ残すため通常のSpec task invariantを適用しない経路があるが、Deliveryではcurrent Specを渡して再検証されるためauthorizationには使用できない。

### RF-06 — ReviewとCycleが大きなtransaction scriptになっている

- **Status:** `OPEN`
- **対象:** `agent/review_loop.py::_run_review`、`agent/cycle.py::_after_codex`、`agent/cycle.py::_validate_and_maybe_repair`、`agent/workunit.py::run_work_unit`
- **コード根拠:** [review_loop.py L267](agent/review_loop.py#L267)、[cycle.py L450](agent/cycle.py#L450)、[cycle.py L587](agent/cycle.py#L587)、[workunit.py L519](agent/workunit.py#L519)
- **現状の問題:** `_run_review()`がGitHub取得、identity、terminal、prefilter、Classifier、Policy、tracking、Codex、Git、labelを一つの関数で処理する。Cycleはstate/result構築を繰り返し、repair後に`_after_codex()`へ再帰する。
- **なぜリファクタリングが必要か:** Durable checkpointやfailure case追加のたびにreturn、tracking、event、labelを同時に修正する必要があり、処理順序のバグを生みやすい。
- **推奨方針:** 汎用workflow engineは作らず、Phase固有の`collect/evaluate/persist/repair/converge`へ分割する。Cycleは明示的なbounded loopとtyped transition resultへ変え、result構築を共通化する。
- **変更影響範囲:** Phase 4/6/7の主要テスト。
- **対応時期:** Review側の最小分割はRF-03〜04と同時。RF-02に関わる状態分割は自動Repair有効化前。Cycle全体はPhase 7後。
- **関連テスト:** `test_cycle.py`、`test_phase6.py`、`test_phase7.py`、review integration。
- **壊してはいけないContract:** Event順序、scope-before-validation、bounded repair、Git writeはOrchestratorのみ。
- **対応メモ:** RF-04でReview semantic formatter、RF-09でDelivery terminal eventの局所化が行われ、一部責務は切り出された。ただし`_run_review()`、`_apply_review_fix()`、Cycleの主要transaction自体は引き続き大きく、RF-06の中心課題は残る。

### RF-07 — subprocess security policyとvalidation分類が分散している

- **Status:** `OPEN`
- **対象:** `agent/codex_runner.py`、`agent/gitutil.py`、`agent/gitwrite.py`、`agent/validation.py`、`agent/classify.py`
- **コード根拠:** [codex_runner.py L50](agent/codex_runner.py#L50)、[gitutil.py L12](agent/gitutil.py#L12)、[gitwrite.py L16](agent/gitwrite.py#L16)、[validation.py L19](agent/validation.py#L19)、[classify.py L17](agent/classify.py#L17)
- **現状の問題:** GitとValidationがcredential sanitationのためCodex Runnerへ依存する。Validation allowlistには`make`があるがrepairable binariesにはなく、許可された`make`失敗だけがrepair対象外になる。
- **なぜリファクタリングが必要か:** Security-critical policyの責務が逆転し、command追加時にallow/classificationを同期し忘れやすい。
- **推奨方針:** sanitized environmentを共通の`subprocess_env`境界へ移す。Codex key注入はCodex Runnerに残す。Validation commandは`binary → allowed/denied/default failure class`の単一registryにする。
- **変更影響範囲:** Codex、Git、Validation、credential isolation、classification tests。
- **対応時期:** Phase 7完了前を推奨。
- **関連テスト:** `test_codex_runner.py`、`test_validation.py`、`test_classify.py`、Phase 6 write-isolation。
- **壊してはいけないContract:** Codex/Classifier/GitHub credential分離、Validation/Gitへのsecret非継承、unknown failureのfail closed。
- **対応メモ:** —

### RF-08 — GitHub APIのraw dictがdomain層まで漏れている

- **Status:** `OPEN`
- **対象:** `agent/github_api.py`、`agent/pr.py`、`agent/review_collect.py`、`agent/review_prepare.py`
- **コード根拠:** [github_api.py L48](agent/github_api.py#L48)、[pr.py L37](agent/pr.py#L37)、[pr.py L80](agent/pr.py#L80)、[review_collect.py L43](agent/review_collect.py#L43)、[review_prepare.py L229](agent/review_prepare.py#L229)
- **現状の問題:** Pull、Check、Status、Commentが`dict[str, Any]`のまま渡され、number/head/base/repo/userの検証が複数moduleに存在する。malformed payloadの失敗方法もばらつく。
- **なぜリファクタリングが必要か:** GitHub field変更や別review source追加時の変更範囲が広く、identity validationの差異を作りやすい。
- **推奨方針:** API adapter出口で`PullIdentity`、`PullRef`、`CheckEvidence`、`StatusEvidence`、`CommentRef`程度の小さなDTOへ変換する。全endpointの抽象化は行わない。
- **変更影響範囲:** GitHub client、reconcile、review prepare/collect/terminal、fake clients。
- **対応時期:** Phase 7完了後。
- **関連テスト:** `test_github_api.py`、`test_phase6.py`、`test_review_terminal.py`、`test_phase7.py`。
- **壊してはいけないContract:** API再取得、HEAD/PR/work-unit identityのfail closed、pagination。
- **対応メモ:** RF-03で`WorkUnitIdentity`とPR marker reuse authorizationは中央化されたが、Pull／Check／Status／CommentのAPI payloadは引き続きraw dictであり、RF-08の中心課題は残る。

### RF-09 — Primary ResultをGitHub通知障害から隔離する

- **Status:** `DONE`
- **対象:** `agent/delivery.py::run_delivery/_notify_best_effort`、`agent/events.py`、`agent/review_loop.py::run_review/_control_plane_failure`
- **コード根拠:** [delivery.py L237](agent/delivery.py#L237)、[delivery.py L488](agent/delivery.py#L488)、[delivery.py L505](agent/delivery.py#L505)、[events.py L78](agent/events.py#L78)、[review_loop.py L222](agent/review_loop.py#L222)、[review_loop.py L977](agent/review_loop.py#L977)
- **対応前の問題:** Delivery／Reviewのprimary failure処理中に同じGitHub APIを使うlabel、comment、Issue作成が失敗すると、元のFAILED／ESCALATED Result、Summary、structured eventまで失われ得た。
- **なぜリファクタリングが必要だったか:** GitHub outageが主原因のときに、そのGitHubへ失敗通知しようとしてoriginal failureを隠す再障害を防ぐため。
- **実施内容:** DeliveryはResult、Local Summary、FAILED／ESCALATED terminal event、`WORKFLOW_COMPLETED`を先に確定し、その後だけGitHub通知をbest effortで実行する。terminal eventは`_emit_delivery_terminal()`へ集約した。PR commentとlabelを独立試行し、PR lookup失敗時はIssue fallbackを行わない。Reviewでは`github_client_from_env()`をPrimary Result保護対象へ移し、`_control_plane_failure(client=None)`でもtyped Resultを返す。通知失敗はPrimary Resultへfeedbackせず、bounded／redactedな`NOTIFICATION_FAILED` diagnosticだけをno-throwで記録する。
- **変更影響範囲:** Delivery、Review、Labels、Summary、Notification tests。
- **対応時期:** 対応済み（PR #40）。
- **関連テスト:** `agent/tests/test_phase6.py`のnotification isolation群、`agent/tests/test_phase7.py`のclient生成／label／comment／diagnostic failure群、`agent/integration-tests/git-pr-observability/integration/test_failure_notifications.py`。
- **壊してはいけないContract:** FAILED/ESCALATED区別、Job Summary、機械可読event、通知のidempotency。
- **対応メモ:** `_ready()`、`_escalate()`、ReviewTrack、sticky terminal、通常Reviewのlabel transitionはdurable control stateでありbest effort化していない。隔離対象はDeliveryのPrimary Result確定後の通知と、Review `_control_plane_failure()`後の通知に限定される。現行`main`にはBearer token本体までredactするfollow-up commit `8016103`も含まれる。

### RF-10 — テストの層は正しいが、Phase monolithとHarness基盤が肥大化している

- **Status:** `OPEN`（RF別unit test分割は一部実施）
- **対象:** `agent/tests/test_phase6.py`、`agent/tests/test_phase7.py`、`agent/integration-tests/github-review-e2e/run.py`、`agent/integration-tests/github-review-e2e/harness/github.py`
- **コード根拠:** [test_phase6.py](agent/tests/test_phase6.py)、[test_phase7.py](agent/tests/test_phase7.py)、[github-review-e2e/run.py L353](agent/integration-tests/github-review-e2e/run.py#L353)、[harness/github.py L472](agent/integration-tests/github-review-e2e/harness/github.py#L472)
- **現状の問題:** Phase 6/7 unit testsとReview Real E2Eのmain/GitHub harnessが巨大化している。Phase 6/7 Real E2E間にはworkflow filter/process helperの同形実装があり、Phase integration adapterもstatus写像やPR markerを再実装する。
- **なぜリファクタリングが必要か:** Production refactor時にContract変更とfixture/adapter変更を区別しにくく、scenario追加が巨大な条件分岐を増やす。
- **推奨方針:** Unit testをproduction module/contract単位へ分割し、Phase acceptance matrixはREADME/case dataとして残す。Real E2Eではtest専用のprocess/workflow/GitHub query基盤だけを共有し、scenario runnerとcleanup contextを分離する。
- **変更影響範囲:** Test organizationのみ。Production importは増やさない。
- **対応時期:** 構造整理はPhase 7後。
- **関連テスト:** Phase 6/7 unit、integration、Real E2E全体。
- **壊してはいけないContract:** Real E2EはProduction workflowを使用する。CodeRabbit terminal mapperはProductionをimportせず、共有observed fixtureで独立検証する。
- **対応メモ:** `test_runtime_edit_policy.py`、`test_rf03_spec_identity.py`、`test_rf04_review_context.py`、`test_rf05_outcomes.py`へContract回帰テストが分離され、Phase monolithへの追加集中は一部緩和された。既存`test_phase6.py`、`test_phase7.py`とReal E2E harnessの肥大化は残る。

### RF-11 — Task Specのschema validationと実行可能な意味契約に差がある

- **Status:** `OPEN`（protected path overlapはRF-01で一部対応済み）
- **対象:** `agent/schemas/task-spec.schema.json`、`agent/spec.py`、`agent/intake.py`
- **コード根拠:** [task-spec.schema.json L25](agent/schemas/task-spec.schema.json#L25)、[spec.py L117](agent/spec.py#L117)、[intake.py L157](agent/intake.py#L157)、[task-orchestration README L30](agent/integration-tests/task-orchestration/README.md#L30)
- **現状の問題:** `status`は任意の非空文字列でProductionの実行可否に使われない。absolute path、`..`を含むscope pattern、非空だが無効なbranchもparserを通る。
- **なぜリファクタリングが必要か:** typoや完了済みstatusでも実行され、無効なpath/refがGit/Codexまで進んで遅く失敗する。
- **推奨方針:** `TaskSpecStatus`と実行可否を定義する。path patternはrepo-relativeかつ正規化可能、branchは安全なGit refであることをsemantic validatorで確認する。Repository protected pathとの明白な重複拒否はRF-01の既存guardを再利用する。
- **変更影響範囲:** Schema、Spec、Intake、task-orchestration fixtures/docs。
- **対応時期:** 残りはPhase 7後。
- **関連テスト:** `path-absolute.PASS.md`、`path-parent-traversal.PASS.md`は期待値変更が必要。
- **壊してはいけないContract:** Human-owned Task Spec、1 Spec/1 Work Unit、invalid inputではCodexを起動しないこと。
- **対応メモ:** RF-01により`allowed_paths: ["**"]`、protected directory、exact protected fileの明白なoverlapはCodex前に拒否される。複雑globはactual diff enforcementへ委ねる設計であり、absolute／parent traversal pattern、status、branch/refのsemantic validationは未対応。

## LOW priority / cleanup

### RF-12 — configとpromptのsource of truthが重複している

- **Status:** `OPEN`（一部共有化済み）
- **対象:** `agent/config.json`、`agent/config.py`、`agent/codex_runner.py`、`agent/repair.py`、`agent/review_prompt.py`
- **コード根拠:** [config.json](agent/config.json)、[config.py L125](agent/config.py#L125)、[codex_runner.py L178](agent/codex_runner.py#L178)、[repair.py L33](agent/repair.py#L33)、[review_prompt.py L17](agent/review_prompt.py#L17)
- **現状の問題:** Pinned version、model、actor/context等がconfig、Python defaults、README、error messageに重複する。Task Specのprompt blockもimplementation/repair/reviewで別実装になっている。
- **なぜリファクタリングが必要か:** Versionや制約文を変更するたびに複数箇所の同期が必要になる。
- **推奨方針:** Repository-controlled値はconfig.jsonをsource of truthにする。PromptはTask Spec制約blockだけ共有し、stage固有promptは分離したままにする。
- **変更影響範囲:** Config、Prompt、Tests、Docs。
- **対応時期:** MVP後。
- **関連テスト:** `test_config.py`、`test_codex_runner.py`。
- **壊してはいけないContract:** Version/model pin、user config非依存、promptはsecurity boundaryではないこと。
- **対応メモ:** RF-01で`format_scope_prompt_sections()`、RF-04で`format_review_task_context()`が導入され、Protected／Forbidden／AllowedとReview semantic contextの重複は減った。Pinned version、model、actor/contextのconfig／default／docs重複とstage固有Promptの管理課題は残る。

### RF-13 — 古いPhase由来の未使用・到達不能コードが残っている

- **Status:** `OPEN`
- **対象:** `agent/gitwrite.py`、`agent/review_prepare.py`、`agent/intake.py`、`agent/__init__.py`
- **コード根拠:** [gitwrite.py L167](agent/gitwrite.py#L167)、[gitwrite.py L176](agent/gitwrite.py#L176)、[gitwrite.py L320](agent/gitwrite.py#L320)、[review_prepare.py L93](agent/review_prepare.py#L93)、[intake.py L20](agent/intake.py#L20)、[agent/__init__.py](agent/__init__.py)
- **現状の問題:** `prepare_feature_worktree`、`commits_ahead_of`、`current_branch`、`sender_login`はrepository内参照がない。`IN_FLIGHT_STATUSES`はすべて`STARTABLE_STATUSES`にも含まれ、in-flight block branchは到達不能。Package facadeはPhase 1〜4相当で止まっている。
- **なぜリファクタリングが必要か:** 現在有効なreconciliation設計と過去の設計を区別しにくくする。
- **推奨方針:** 外部利用がないことを確認後に削除する。Intakeはlocal in-flightを許可するかblockするかをContractとして決めてから集合とテストを整理する。
- **変更影響範囲:** 小。
- **対応時期:** MVP後。
- **関連テスト:** `test_intake.py`はRUNNINGをstartableとして固定しているため、先に意図を確定する必要がある。
- **壊してはいけないContract:** GHA rerunでExecution StateをResumeにしないこと、execute jobにGitHub writeを持たせないこと。
- **対応メモ:** —

### RF-14 — Git filename parserがNUL-safeでない

- **Status:** `OPEN`
- **対象:** `agent/gitutil.py`
- **コード根拠:** [gitutil.py L84](agent/gitutil.py#L84)、[gitutil.py L167](agent/gitutil.py#L167)、[gitutil.py L188](agent/gitutil.py#L188)
- **現状の問題:** Git出力を改行、tab、` -> `で解析し、pathに`strip()`を使用するため、空白、tab、改行、特殊renameを含む合法filenameを正確に扱えない。
- **なぜリファクタリングが必要か:** Mechanical scope checkの入力がfilename表現に依存し、path manifestとの不一致や誤検知を起こし得る。
- **推奨方針:** `git diff --name-status -z`、`ls-files -z`、porcelain `-z`へ統一する。
- **変更影響範囲:** GitUtil、Scope、Delivery tests。
- **対応時期:** MVP後。
- **関連テスト:** 特殊filename、rename、untracked pathのfixtureを追加する。
- **壊してはいけないContract:** Git実差分をSource of Truthにすること、renameの旧新path双方を検査すること。
- **対応メモ:** —

### RF-15 — GitHubClientのtimeout設定が実際のrequestに使われない

- **Status:** `OPEN`
- **対象:** `agent/github_api.py::GitHubClient/_default_requester`
- **コード根拠:** [github_api.py L48](agent/github_api.py#L48)、[github_api.py L415](agent/github_api.py#L415)
- **現状の問題:** Constructorは`timeout_seconds`を保存するが、default requesterは常にmodule定数を使用する。
- **なぜリファクタリングが必要か:** 設定可能に見えるinterfaceと実際のruntime動作が異なり、timeout tuningやテストが正しく機能しない。
- **推奨方針:** Requester factoryまたはrequest contextでinstance timeoutを渡す。Custom requesterのtest interfaceは必要以上に広げない。
- **変更影響範囲:** GitHub clientとtestsのみ。
- **対応時期:** MVP後。
- **関連テスト:** `test_github_api.py`へinstance timeout適用テストを追加する。
- **壊してはいけないContract:** GitHub timeoutをENVIRONMENT_FAILUREへ分類すること。
- **対応メモ:** —

## 現状のまま維持すべき設計

- GitHub Actionsを起動、権限、artifact受け渡しに限定し、判定ロジックをPythonへ置く構成。
- Executeのread-only権限とDeliverのGitHub write権限の分離。
- Codex、Classifier、GitHub credentialを別経路にし、Git/Validation subprocessへ継承しない設計。
- Git read inspectionとGit write操作を`gitutil`/`gitwrite`へ分けた構成。
- Deliveryでpatch digest、実差分scope、manifest、Final Verificationを再確認する多層防御。
- Phase 7を別async workflowにし、eventをwake-upに限定してcurrent HEADをGitHub APIから再取得する設計。
- Structured Classifierの後にdeterministic Policyを必ず通す構成。
- Task Specのfull semantic contextを共通formatterからClassifier／Review Repairへ渡す構成。
- canonical Spec pathとsource digestでReport、PR、ReviewTrackを同じWork Unitへbindする構成。
- Boundary別Outcome Enumとstrict `report.json` validationでDelivery authorizationを制約する構成。
- Primary Result／Summary／eventを先に確定し、GitHub failure notificationをsecondary effectとして分離する構成。
- `.agent/state`をGHA durable resumeにせず、Git/PRをdurable stateとする原則。
- Real E2E terminal mapperをProductionから独立させ、共有observed fixtureだけで一致を確認する構成。
- CodeRabbit固有処理を`review_*`周辺へ集めている現在の範囲。第二providerがない段階で汎用plugin frameworkは導入しない。

## 技術的負債が集中している3領域

1. **Subprocess security policyと大きなtransaction script**
   - RF-07のcredential sanitation／validation registry分散と、RF-06のCycle／Review transaction scriptが残る。新しいcommandやfailure case追加時に複数moduleの同期が必要になる。
2. **Phase 7 durable convergenceとGitHub raw DTO境界**
   - MVPはfeature gateとsticky terminalで安全側だが、自動Repairを有効化する場合はRF-02のfeedback状態分離が必要。RF-08のraw GitHub dictもidentity／malformed payload検証を複数moduleへ波及させている。
3. **Task Spec semantic validationとテストHarness**
   - RF-11のstatus／path／Git ref意味検証と、RF-10のPhase monolith／Real E2E harness肥大化が残る。入力不備の早期拒否とProduction refactor時のtest変更範囲を改善する余地がある。

## 推奨実施順序

1. RF-07でsubprocess sanitized environmentの責務をCodex Runnerから独立させ、Validation command registryのallow／failure classification不整合を解消する。
2. 自動Review Repairを有効化する場合、その前にRF-02のReviewTrackをpending／resolved／escalatedへ分離する。MVPでfeature gateを維持する間は延期可能。
3. RF-06を汎用workflow engineにせず、Reviewの`collect/evaluate/persist/repair/converge`とCycleのbounded loopから段階的に分割する。
4. Phase 7安定後にRF-08、RF-11、RF-10を順に整理し、GitHub payload境界、Task Spec semantic validation、test harnessの変更範囲を狭める。
5. 最後にRF-12〜15のconfig重複、dead code、Git path parser、timeoutをcleanupする。
6. RF-01でrevertしたstate I/O追加hardeningは上記順序へ含めない。脅威モデル、運用環境、影響範囲を再評価して必要性が確定した場合だけ別項目として起票する。
