# Error codes

Generated from `core/error/codes.json`; do not edit this table by hand.

| Reason | Code | Domain | Localization key | Parameters | Default English |
|---|---|---|---|---|---|
| `acp.auth.changed` | 409 | acp | `error.acp.auth.changed` | — | The CLI path changed. Check sign-in status again. |
| `acp.auth.incomplete` | 401 | acp | `error.acp.auth.incomplete` | — | The CLI sign-in window closed before sign-in finished. Try again. |
| `acp.auth.required` | 401 | acp | `error.acp.auth.required` | — | Native backend sign-in is required |
| `acp.auth.timeout` | 408 | acp | `error.acp.auth.timeout` | — | CLI sign-in timed out. Try again. |
| `acp.cli.missing` | 503 | acp | `error.acp.cli.missing` | — | Native backend CLI was not found |
| `acp.connection.closed` | 503 | acp | `error.acp.connection.closed` | — | Native backend connection closed |
| `acp.connection.failed` | 503 | acp | `error.acp.connection.failed` | — | Native backend connection failed |
| `acp.internal` | 500 | acp | `error.acp.internal` | — | The native backend request failed unexpectedly |
| `acp.prompt.attachment` | 400 | acp | `error.acp.prompt.attachment` | — | The attachment could not be prepared. The message was not sent. |
| `acp.prompt.incomplete` | 502 | acp | `error.acp.prompt.incomplete` | — | The native turn did not finish normally and was not replayed. |
| `acp.prompt.interrupted` | 409 | acp | `error.acp.prompt.interrupted` | — | The native turn was interrupted and was not replayed. |
| `acp.prompt.no_report` | 502 | acp | `error.acp.prompt.no_report` | — | Native backend ended without a report |
| `acp.request.timeout` | 504 | acp | `error.acp.request.timeout` | — | Native backend did not respond in time |
| `acp.rpc.failed` | 502 | acp | `error.acp.rpc.failed` | — | Native backend returned an RPC error |
| `acp.session.closing` | 409 | acp | `error.acp.session.closing` | — | The app is closing. No new native process was started. |
| `acp.session.config_path` | 422 | acp | `error.acp.session.config_path` | — | The native configuration path contains a link. The process was not started. |
| `acp.session.effort_unconfirmed` | 502 | acp | `error.acp.session.effort_unconfirmed` | — | Native backend did not confirm the original reasoning effort; message not sent |
| `acp.session.invalid_id` | 422 | acp | `error.acp.session.invalid_id` | — | The saved native session ID is invalid. The session was not recreated. |
| `acp.session.load_unavailable` | 409 | acp | `error.acp.session.load_unavailable` | — | Native session cannot be restored |
| `acp.session.lost` | 409 | acp | `error.acp.session.lost` | — | The native session is unavailable. Requests may already have run. Check the saved evidence before resuming; nothing was replayed. |
| `acp.session.missing_id` | 502 | acp | `error.acp.session.missing_id` | — | Native backend did not return a session ID |
| `acp.session.model_unconfirmed` | 502 | acp | `error.acp.session.model_unconfirmed` | — | Native backend did not confirm the original model; message not sent |
| `acp.session.project` | 409 | acp | `error.acp.session.project` | — | This native session belongs to another project. |
| `acp.session.unavailable` | 503 | acp | `error.acp.session.unavailable` | — | The native backend is unavailable. No substitute model was selected. |
| `acp.settings.invalid_level` | 400 | acp | `error.acp.settings.invalid_level` | level | Unknown permission level: {level} |
| `acp.settings.model` | 400 | acp | `error.acp.settings.model` | model | The native backend declined model {model}. Using its default model. |
| `acp.settings.permission` | 400 | acp | `error.acp.settings.permission` | level | The native backend declined permission level {level}. |
| `acp.steer.unknown` | 502 | acp | `error.acp.steer.unknown` | — | Steering delivery is uncertain. The message was not sent again. |
| `acp.summary.incomplete` | 502 | acp | `error.acp.summary.incomplete` | — | The native summary did not finish. The original model and history were retained. |
| `acp.summary.tool_requested` | 502 | acp | `error.acp.summary.tool_requested` | — | The summary attempted to use a tool. The original model and history were retained. |
| `app.host.disconnected` | 503 | app | `error.app.host.disconnected` | — | Desktop service disconnected |
| `app.host.start_failed` | 503 | app | `error.app.host.start_failed` | — | Desktop startup failed |
| `app.internal` | 500 | app | `error.app.internal` | — | Application internal error |
| `budget.seconds` | 409 | fusion | `error.budget.seconds` | — | Expert round reached its time budget |
| `budget.steps` | 409 | fusion | `error.budget.steps` | — | Expert round reached its step budget |
| `budget.tokens` | 409 | fusion | `error.budget.tokens` | — | The user-specified token limit was reached |
| `fusion.allocation.ambiguous` | 409 | fusion | `error.fusion.allocation.ambiguous` | — | Several experts match this workstream; use a unique workstream before resuming. |
| `fusion.allocation.assigned` | 409 | fusion | `error.fusion.allocation.assigned` | model, role | This workstream is already assigned to {model} ({role}); reuse it or ask before transferring it. |
| `fusion.allocation.bound` | 409 | fusion | `error.fusion.allocation.bound` | — | This scope already owns a different frozen work item. |
| `fusion.allocation.capacity` | 409 | fusion | `error.fusion.allocation.capacity` | limit | A session freezes at most {limit} work items. |
| `fusion.allocation.cycle` | 422 | fusion | `error.fusion.allocation.cycle` | — | Work item dependencies form a cycle. |
| `fusion.allocation.dangling` | 422 | fusion | `error.fusion.allocation.dangling` | item, dependencies | Work item '{item}' depends on unknown ids: {dependencies}. |
| `fusion.allocation.duplicate` | 422 | fusion | `error.fusion.allocation.duplicate` | — | Each work item needs a distinct id, workstream and role. |
| `fusion.allocation.frozen` | 409 | fusion | `error.fusion.allocation.frozen` | — | This workstream's item is already frozen; re-scoring, renaming or re-scoping it is not allowed. |
| `fusion.allocation.id_conflict` | 409 | fusion | `error.fusion.allocation.id_conflict` | item, workstream, role | Work item id '{item}' is already frozen under another workstream or role: workstream '{workstream}', role '{role}'. Reuse that frozen item unchanged. |
| `fusion.allocation.invalid` | 422 | fusion | `error.fusion.allocation.invalid` | fields | Invalid work item fields: {fields}. Check the item format, decimal score in 0..1 and session-derived N and seat. |
| `fusion.allocation.no_match` | 404 | fusion | `error.fusion.allocation.no_match` | — | No existing expert matches this workstream and model role. |
| `fusion.allocation.owned` | 409 | fusion | `error.fusion.allocation.owned` | — | This work item already has an owner; a changed estimate requires a new plan. |
| `fusion.allocation.pending` | 409 | fusion | `error.fusion.allocation.pending` | dependencies | This work item waits on unfinished dependencies: {dependencies}. |
| `fusion.allocation.predecessor` | 409 | fusion | `error.fusion.allocation.predecessor` | — | Several archived experts match this workstream; no predecessor was selected. |
| `fusion.allocation.reestimate` | 409 | fusion | `error.fusion.allocation.reestimate` | — | New facts may only re-estimate this item's score; changed ids, paths or dependencies require a new plan. |
| `fusion.allocation.seat_frozen` | 409 | fusion | `error.fusion.allocation.seat_frozen` | — | The seat is frozen; the route cannot reseat it. |
| `fusion.allocation.self_reference` | 422 | fusion | `error.fusion.allocation.self_reference` | item | Work item '{item}' depends on itself. |
| `fusion.allocation.stage` | 403 | fusion | `error.fusion.allocation.stage` | — | The frozen stage is not authorized to run. |
| `fusion.allocation.unknown` | 404 | fusion | `error.fusion.allocation.unknown` | — | Unknown frozen unit or stage. |
| `fusion.allocation.unverified` | 409 | fusion | `error.fusion.allocation.unverified` | — | This unit waits on unverified dependencies. |
| `fusion.allocation.workstream` | 422 | fusion | `error.fusion.allocation.workstream` | — | Provide a short, stable responsibility or deliverable name, not one expert per file. |
| `fusion.detail.inference` | 502 | fusion | `error.fusion.detail.inference` | — | Evidence request failed |
| `fusion.detail.protocol` | 502 | fusion | `error.fusion.detail.protocol` | — | Evidence response did not match the requested protocol |
| `fusion.discussion.inactive` | 409 | fusion | `error.fusion.discussion.inactive` | — | A debate only runs in Fusion mode. |
| `fusion.discussion.main` | 409 | fusion | `error.fusion.discussion.main` | — | The configured L1 is unavailable for discussion. |
| `fusion.discussion.topic` | 422 | fusion | `error.fusion.discussion.topic` | — | A debate needs a topic. |
| `fusion.discussion.workers` | 409 | fusion | `error.fusion.discussion.workers` | — | No configured L2 is available for discussion. |
| `fusion.expert.archive` | 409 | fusion | `error.fusion.expert.archive` | — | The expert archive is unavailable or its binding changed. No replacement was created. |
| `fusion.expert.changed` | 409 | fusion | `error.fusion.expert.changed` | — | The original expert changed while reading its archive. |
| `fusion.expert.model_unavailable` | 409 | fusion | `error.fusion.expert.model_unavailable` | — | The requested expert model is unavailable; no fallback was selected. |
| `fusion.expert.no_task` | 409 | fusion | `error.fusion.expert.no_task` | — | The expert has no matching running task. |
| `fusion.expert.resume` | 409 | fusion | `error.fusion.expert.resume` | — | The previous result may be incomplete; inspect the workspace and explicitly resume. |
| `fusion.expert.retired` | 409 | fusion | `error.fusion.expert.retired` | — | This expert was transferred and can no longer be assigned new work. |
| `fusion.expert.running` | 409 | fusion | `error.fusion.expert.running` | — | This expert is already running. |
| `fusion.expert.unauthorized` | 403 | fusion | `error.fusion.expert.unauthorized` | — | The requested model is not in the authorised pool for this role. |
| `fusion.expert.unavailable` | 409 | fusion | `error.fusion.expert.unavailable` | — | The original expert is unavailable. |
| `fusion.expert.unknown` | 404 | fusion | `error.fusion.expert.unknown` | — | The expert is not part of this conversation. |
| `fusion.expert.usage` | 422 | fusion | `error.fusion.expert.usage` | — | The expert's usage is invalid. |
| `fusion.expert.verifier_unavailable` | 409 | fusion | `error.fusion.expert.verifier_unavailable` | — | The original verification expert is no longer available. |
| `fusion.identity.effort` | 422 | fusion | `error.fusion.identity.effort` | — | The identity's reasoning level is not supported by the assigned model. |
| `fusion.identity.invalid` | 422 | fusion | `error.fusion.identity.invalid` | — | The expert identity is invalid. |
| `fusion.identity.load` | 500 | fusion | `error.fusion.identity.load` | — | Cannot load the requested Fusion identity. |
| `fusion.identity.unavailable` | 404 | fusion | `error.fusion.identity.unavailable` | — | The requested Fusion identity is unavailable. |
| `fusion.main.busy` | 409 | fusion | `error.fusion.main.busy` | — | The main agent must be idle before its model can be changed. |
| `fusion.main.plan_pending` | 409 | fusion | `error.fusion.main.plan_pending` | — | Decide or revise the pending plan before changing its main model. |
| `fusion.main.unavailable` | 409 | fusion | `error.fusion.main.unavailable` | — | The chosen main model is unavailable; no fallback was selected. |
| `fusion.native.checkpoint` | 507 | fusion | `error.fusion.native.checkpoint` | — | A tool or evidence checkpoint failed. The native turn was stopped. |
| `fusion.native.context` | 422 | fusion | `error.fusion.native.context` | — | The saved native context is invalid. The original history was retained. |
| `fusion.native.handoff` | 507 | fusion | `error.fusion.native.handoff` | — | The handoff evidence could not be saved. Compact the conversation and try again. |
| `fusion.native.inactive` | 409 | fusion | `error.fusion.native.inactive` | — | The private tool bridge requires an active Fusion session. |
| `fusion.native.steer_unknown` | 502 | fusion | `error.fusion.native.steer_unknown` | — | Steering delivery is uncertain. The message was not sent again. |
| `fusion.native.unavailable` | 503 | fusion | `error.fusion.native.unavailable` | — | The native seat is unavailable. No substitute model was selected. |
| `fusion.observer.repeat` | 409 | fusion | `error.fusion.observer.repeat` | — | Expert paused after repeated identical calls |
| `fusion.observer.stuck` | 409 | fusion | `error.fusion.observer.stuck` | — | Expert paused because progress has stalled |
| `fusion.order.lost_run` | 502 | fusion | `error.fusion.order.lost_run` | — | Expert execution was interrupted |
| `fusion.policy.effort` | 422 | fusion | `error.fusion.policy.effort` | — | The configured Fusion reasoning level is no longer supported by this model. |
| `fusion.policy.invalid` | 422 | fusion | `error.fusion.policy.invalid` | — | The Fusion model or seat settings are invalid. |
| `fusion.policy.light` | 422 | fusion | `error.fusion.policy.light` | — | Choose at least one valid lightweight model. |
| `fusion.policy.main` | 422 | fusion | `error.fusion.policy.main` | — | Choose a valid Fusion main model. |
| `fusion.policy.missing` | 422 | fusion | `error.fusion.policy.missing` | — | The Fusion policy is missing or damaged. |
| `fusion.policy.seat` | 422 | fusion | `error.fusion.policy.seat` | — | The Fusion seat is invalid. |
| `fusion.policy.workers` | 422 | fusion | `error.fusion.policy.workers` | — | Choose at least one valid worker model. |
| `fusion.restore.budget` | 422 | fusion | `error.fusion.restore.budget` | — | Fusion usage checkpoint could not be restored |
| `fusion.restore.expert_record` | 422 | fusion | `error.fusion.restore.expert_record` | — | Fusion expert record could not be restored |
| `fusion.restore.ledger` | 422 | fusion | `error.fusion.restore.ledger` | — | Fusion plan or allocation ledger could not be restored |
| `fusion.restore.main_model` | 409 | fusion | `error.fusion.restore.main_model` | — | Saved Fusion main model does not match this session |
| `fusion.restore.mode` | 409 | fusion | `error.fusion.restore.mode` | — | Saved Fusion mode does not match this session |
| `fusion.restore.owner` | 422 | fusion | `error.fusion.restore.owner` | — | Fusion owner or usage checkpoint could not be restored |
| `fusion.restore.policy` | 422 | fusion | `error.fusion.restore.policy` | — | Fusion policy could not be restored |
| `fusion.restore.state` | 422 | fusion | `error.fusion.restore.state` | — | Fusion state could not be restored |
| `fusion.scope.aliases` | 409 | fusion | `error.fusion.scope.aliases` | — | This expert has too many distinct scope aliases; choose a broader concrete scope. |
| `fusion.scope.assigned` | 409 | fusion | `error.fusion.scope.assigned` | model, role | This scope is already assigned to {model} ({role}). Reuse it or ask the user before transferring it. |
| `fusion.scope.changed` | 409 | fusion | `error.fusion.scope.changed` | — | The module path changed its resolved target; inspect it before assigning further work. |
| `fusion.scope.mismatch` | 409 | fusion | `error.fusion.scope.mismatch` | — | The delegation does not match the frozen write scope. |
| `fusion.scope.multiple` | 409 | fusion | `error.fusion.scope.multiple` | — | This scope overlaps multiple experts; the main agent must split the task. |
| `fusion.scope.no_match` | 404 | fusion | `error.fusion.scope.no_match` | — | No existing expert matches this scope and model role. |
| `fusion.scope.outside` | 422 | fusion | `error.fusion.scope.outside` | — | A module scope must stay inside the project. |
| `fusion.scope.overlap` | 409 | fusion | `error.fusion.scope.overlap` | — | Another expert is running with overlapping write paths; wait or split the conflicting work. |
| `fusion.scope.paths` | 422 | fusion | `error.fusion.scope.paths` | limit | Provide up to {limit} project-relative write paths. |
| `fusion.scope.required` | 422 | fusion | `error.fusion.scope.required` | — | A concrete project-relative module scope is required. |
| `fusion.scope.resolved_outside` | 422 | fusion | `error.fusion.scope.resolved_outside` | — | A module scope resolves outside the project. |
| `fusion.scope.retired` | 409 | fusion | `error.fusion.scope.retired` | — | This scope overlaps a retired expert's frozen work item; resume its original scope and seat. |
| `fusion.seat.no_eligible_affinity` | 409 | fusion | `error.fusion.seat.no_eligible_affinity` | — | No eligible expert seat matches the requested identity |
| `fusion.store.migration_failed` | 507 | fusion | `error.fusion.store.migration_failed` | — | Fusion ledger migration failed |
| `fusion.team.binding_changed` | 409 | fusion | `error.fusion.team.binding_changed` | — | The prepared configuration belongs to a different team binding. |
| `fusion.team.busy` | 409 | fusion | `error.fusion.team.busy` | — | The conversation must be idle before switching Fusion mode. |
| `fusion.team.changed` | 409 | fusion | `error.fusion.team.changed` | — | The original team is no longer idle or bound to this session. |
| `fusion.team.model_unavailable` | 409 | fusion | `error.fusion.team.model_unavailable` | — | A configured Fusion model is unavailable; no fallback was selected. |
| `fusion.team.plan_pending` | 409 | fusion | `error.fusion.team.plan_pending` | — | Decide or revise the pending plan before switching Fusion mode. |
| `fusion.team.policy_mismatch` | 409 | fusion | `error.fusion.team.policy_mismatch` | — | The retained Fusion configuration does not match this conversation. |
| `fusion.team.pool_full` | 409 | fusion | `error.fusion.team.pool_full` | — | The worker pool is full. |
| `fusion.team.project_mismatch` | 409 | fusion | `error.fusion.team.project_mismatch` | — | The retained Fusion state does not belong to this project. |
| `fusion.team.settings_busy` | 409 | fusion | `error.fusion.team.settings_busy` | — | Wait for the current turn and experts before applying Fusion settings. |
| `fusion.team.single_unavailable` | 409 | fusion | `error.fusion.team.single_unavailable` | — | Choose an available single-agent model before leaving Fusion. |
| `fusion.transfer.busy` | 409 | fusion | `error.fusion.transfer.busy` | — | Wait until the running expert stops before transferring ownership. |
| `fusion.transfer.frozen` | 409 | fusion | `error.fusion.transfer.frozen` | — | This expert is bound to a frozen unit; transferring it requires a new plan. |
| `fusion.transfer.model` | 422 | fusion | `error.fusion.transfer.model` | — | Choose a different model or role from the authorised pool. |
| `fusion.transfer.role` | 409 | fusion | `error.fusion.transfer.role` | — | An identified expert must keep its model role. |
| `fusion.transfer.unavailable` | 409 | fusion | `error.fusion.transfer.unavailable` | — | The original expert is unavailable or already transferred. |
| `grok.auth.changed` | 409 | harness | `error.grok.auth.changed` | — | The Grok account changed. No model request was sent. |
| `grok.auth.denied` | 403 | harness | `error.grok.auth.denied` | — | Grok sign-in was not authorized. |
| `grok.auth.failed` | 502 | harness | `error.grok.auth.failed` | — | Grok could not complete authorization. Try signing in again. |
| `grok.auth.invalid` | 401 | harness | `error.grok.auth.invalid` | — | Your Grok sign-in expired. Sign in again. |
| `grok.auth.read` | 422 | harness | `error.grok.auth.read` | — | Could not read the saved Grok sign-in. Sign in again. |
| `grok.auth.refresh` | 502 | harness | `error.grok.auth.refresh` | — | Could not renew your Grok sign-in. Try again later. |
| `grok.auth.remove` | 507 | harness | `error.grok.auth.remove` | — | Could not remove the saved Grok sign-in. |
| `grok.auth.required` | 401 | harness | `error.grok.auth.required` | — | Sign in to your Grok subscription in Accounts and models. |
| `grok.auth.timeout` | 408 | harness | `error.grok.auth.timeout` | — | Grok authorization expired. Sign in again. |
| `grok.auth.write` | 507 | harness | `error.grok.auth.write` | — | Could not encrypt and save your Grok sign-in. |
| `grok.model.effort` | 400 | harness | `error.grok.model.effort` | — | This Grok subscription model does not support the selected reasoning effort. |
| `grok.model.unavailable` | 404 | harness | `error.grok.model.unavailable` | — | This Grok subscription model is unavailable. Check your sign-in and model access. |
| `grok.models.empty` | 403 | harness | `error.grok.models.empty` | — | This account has no Grok subscription models available for WittyCode. |
| `grok.models.failed` | 502 | harness | `error.grok.models.failed` | — | Could not load the Grok subscription model list. |
| `grok.network` | 503 | harness | `error.grok.network` | — | Could not connect to xAI. Check your connection and try again. |
| `grok.plan.denied` | 403 | harness | `error.grok.plan.denied` | — | Grok subscription access denied. Check your plan, region and model access. No API key was used. |
| `grok.plan.echo` | 502 | harness | `error.grok.plan.echo` | — | The service reflected a Grok subscription credential. The response was stopped. |
| `grok.plan.limit` | 429 | harness | `error.grok.plan.limit` | — | Grok subscription usage or rate limit reached. No API key was used. |
| `grok.plan.rejected` | 401 | harness | `error.grok.plan.rejected` | — | Grok subscription sign-in rejected. Sign out and sign in again. |
| `grok.plan.update` | 502 | harness | `error.grok.plan.update` | — | Update WittyCode to continue using your Grok subscription. No API key was used. |
| `harness.checkpoint.write_failed` | 507 | harness | `error.harness.checkpoint.write_failed` | — | Checkpoint could not be saved |
| `harness.loop.internal` | 500 | harness | `error.harness.loop.internal` | — | Loop control internal error |
| `harness.request.failed` | 502 | harness | `error.harness.request.failed` | — | Inference request failed |
| `harness.request.not_sent` | 503 | harness | `error.harness.request.not_sent` | — | Inference request was not sent |
