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
| `api.bedrock.access` | 403 | harness | `error.api.bedrock.access` | model, provider | Check Bedrock Model access and the region for {model} on {provider}. |
| `api.bedrock.expired` | 401 | harness | `error.api.bedrock.expired` | model, provider | {provider} rejected AWS credentials for {model}. Renew them or check credentials and region. |
| `api.bedrock.key` | 401 | harness | `error.api.bedrock.key` | model, provider | {provider} rejected the Bedrock API key for {model}. Check AWS_BEARER_TOKEN_BEDROCK and the region. |
| `api.bedrock.model` | 404 | harness | `error.api.bedrock.model` | model, provider | {provider} could not find {model}. Check the Bedrock model ID and region. |
| `api.bedrock.profile` | 400 | harness | `error.api.bedrock.profile` | model, provider | Use an inference profile ID or ARN for {model} on {provider}. |
| `api.request.key` | 403 | harness | `error.api.request.key` | model, provider | {provider} rejected the API key. Check access to {model}. |
| `api.request.limit` | 429 | harness | `error.api.request.limit` | model, provider | {provider} rate or quota limit reached for {model}. |
| `api.request.model` | 404 | harness | `error.api.request.model` | model, provider | {provider} could not find the endpoint or {model}. Check the base URL and model ID. |
| `api.request.network` | 503 | harness | `error.api.request.network` | model, provider | Could not reach {provider} for {model}. Check the connection. |
| `api.request.unavailable` | 503 | harness | `error.api.request.unavailable` | model, provider | {provider} is temporarily unavailable for {model}. Try again later. |
| `api.setup.config` | 400 | harness | `error.api.setup.config` | — | Could not prepare the API credentials or headers. Check the provider settings. |
| `api.setup.credentials` | 401 | harness | `error.api.setup.credentials` | — | No AWS credentials are available. Check the Bedrock configuration. |
| `api.setup.decrypt` | 400 | harness | `error.api.setup.decrypt` | — | Could not decrypt the saved API key. Use the original Windows account and endpoint or enter the key again. |
| `api.setup.header` | 400 | harness | `error.api.setup.header` | — | Remove the Host, Authorization or API key header that conflicts with the saved key. |
| `api.setup.metadata` | 400 | harness | `error.api.setup.metadata` | — | Check the number, length and characters of the Bedrock requestMetadata entries. |
| `api.setup.region` | 400 | harness | `error.api.setup.region` | — | Set the AWS region in bedrock.awsRegion, AWS_REGION or the AWS profile. |
| `api.setup.removed` | 404 | harness | `error.api.setup.removed` | — | This model is no longer configured. Add it back or choose another model. |
| `api.setup.selection` | 400 | harness | `error.api.setup.selection` | — | The selected API key no longer exists. Select a key in the model settings. |
| `api.setup.variable` | 400 | harness | `error.api.setup.variable` | name | Set the environment variable {name} before sending. No restart is needed. |
| `api.setup.window` | 400 | harness | `error.api.setup.window` | — | Set the model context window under Accounts and models before sending. |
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
| `gpt.auth.access_denied` | 403 | harness | `error.gpt.auth.access_denied` | — | You declined authorization in the browser. |
| `gpt.auth.account_changed` | 409 | harness | `error.gpt.auth.account_changed` | — | The sign-in changed during renewal. Check the selected account. |
| `gpt.auth.account_mismatch` | 409 | harness | `error.gpt.auth.account_mismatch` | — | This is a different ChatGPT account. Use Add another account instead. |
| `gpt.auth.browser` | 503 | harness | `error.gpt.auth.browser` | — | Could not open the default browser. Check your browser settings. |
| `gpt.auth.busy` | 409 | harness | `error.gpt.auth.busy` | — | Another account change is in progress. Wait for it to finish. |
| `gpt.auth.cancelled` | 499 | harness | `error.gpt.auth.cancelled` | — | ChatGPT sign-in was cancelled. |
| `gpt.auth.client_mismatch` | 409 | harness | `error.gpt.auth.client_mismatch` | — | The registered application did not match. Sign in again. |
| `gpt.auth.exchange` | 502 | harness | `error.gpt.auth.exchange` | — | Could not exchange the authorization code. Start sign-in again. |
| `gpt.auth.expired` | 401 | harness | `error.gpt.auth.expired` | — | Your ChatGPT sign-in expired. Sign in again in Settings. |
| `gpt.auth.failed` | 502 | harness | `error.gpt.auth.failed` | — | ChatGPT authorization failed. Try again later. |
| `gpt.auth.invalid_callback` | 400 | harness | `error.gpt.auth.invalid_callback` | — | The sign-in callback was incomplete. Start again. |
| `gpt.auth.invalid_client` | 400 | harness | `error.gpt.auth.invalid_client` | — | OpenAI rejected the app configuration. The saved sign-in was kept. |
| `gpt.auth.invalid_id_token` | 502 | harness | `error.gpt.auth.invalid_id_token` | — | The ID token could not be verified. Try again later. |
| `gpt.auth.invalid_jwks` | 502 | harness | `error.gpt.auth.invalid_jwks` | — | Could not get OpenAI signing keys. Check your connection and try again. |
| `gpt.auth.invalid_token_response` | 502 | harness | `error.gpt.auth.invalid_token_response` | — | OpenAI returned an invalid token response. |
| `gpt.auth.listen` | 423 | harness | `error.gpt.auth.listen` | — | The local callback port is busy. Close the app using it and try again. |
| `gpt.auth.lock_unavailable` | 423 | harness | `error.gpt.auth.lock_unavailable` | — | Could not lock the sign-in record. Check file permissions. |
| `gpt.auth.network` | 503 | harness | `error.gpt.auth.network` | — | Could not reach the ChatGPT authorization service. Check your connection. |
| `gpt.auth.refresh` | 502 | harness | `error.gpt.auth.refresh` | — | Could not renew the ChatGPT sign-in. Credentials were kept. Try again later. |
| `gpt.auth.refresh_disabled` | 401 | harness | `error.gpt.auth.refresh_disabled` | — | Sign-in renewal is disabled for this read-only evaluation. |
| `gpt.auth.registration_incomplete` | 502 | harness | `error.gpt.auth.registration_incomplete` | — | OpenAI did not return the app registration. Try again later. |
| `gpt.auth.signed_out` | 401 | harness | `error.gpt.auth.signed_out` | — | You are signed out of ChatGPT. Sign in again. |
| `gpt.auth.state_mismatch` | 400 | harness | `error.gpt.auth.state_mismatch` | — | The callback did not match this sign-in. Start again. |
| `gpt.auth.storage` | 507 | harness | `error.gpt.auth.storage` | — | Could not save the sign-in. Check disk space and file permissions. |
| `gpt.auth.timeout` | 408 | harness | `error.gpt.auth.timeout` | — | ChatGPT sign-in timed out. Start again. |
| `gpt.auth.unknown_account` | 404 | harness | `error.gpt.auth.unknown_account` | — | The selected account is no longer saved. Choose another account. |
| `gpt.plan.capability` | 400 | harness | `error.gpt.plan.capability` | — | The ChatGPT plan does not support this request. |
| `gpt.plan.disabled` | 403 | harness | `error.gpt.plan.disabled` | — | Sign in again and allow this app to use your ChatGPT plan. |
| `gpt.plan.ineligible` | 403 | harness | `error.gpt.plan.ineligible` | — | This account cannot share its ChatGPT plan. Choose another account or provider. |
| `gpt.plan.invalid_user` | 401 | harness | `error.gpt.plan.invalid_user` | — | ChatGPT rejected this account. Sign in again. |
| `gpt.plan.limit` | 429 | harness | `error.gpt.plan.limit` | — | ChatGPT plan usage limit reached. Check usage in ChatGPT settings. |
| `gpt.plan.rejected` | 401 | harness | `error.gpt.plan.rejected` | — | ChatGPT rejected the plan credentials. Check the selected account. |
| `gpt.plan.route` | 400 | harness | `error.gpt.plan.route` | — | This endpoint cannot use your ChatGPT plan. |
| `gpt.plan.scope` | 403 | harness | `error.gpt.plan.scope` | — | This operation was not authorized. Allow plan access in Settings. |
| `gpt.plan.speed` | 409 | harness | `error.gpt.plan.speed` | — | The selected speed tier is no longer available. Choose a model again. |
| `gpt.plan.usage_unavailable` | 503 | harness | `error.gpt.plan.usage_unavailable` | — | ChatGPT plan usage is temporarily unavailable. Try again later. |
| `gpt.plan.user_unavailable` | 503 | harness | `error.gpt.plan.user_unavailable` | — | ChatGPT account information is temporarily unavailable. Try again later. |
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
| `harness.archive.commit` | 507 | harness | `error.harness.archive.commit` | — | Could not save the summary to the archive. Original history was kept. |
| `harness.archive.prepare` | 507 | harness | `error.harness.archive.prepare` | — | Could not stage the archive for summarization. Original history was kept. |
| `harness.archive.unavailable` | 507 | harness | `error.harness.archive.unavailable` | — | The session archive is unavailable. Original history was kept. Check storage settings. |
| `harness.archive.write_failed` | 507 | harness | `error.harness.archive.write_failed` | — | Could not write to the session archive. Compaction is paused. Check storage settings and disk space. |
| `harness.checkpoint.changed` | 409 | harness | `error.harness.checkpoint.changed` | — | The work order checkpoint changed. Cannot resume. |
| `harness.checkpoint.closed` | 409 | harness | `error.harness.checkpoint.closed` | — | The replacement session closed. The switch was not committed. |
| `harness.checkpoint.unsettled` | 409 | harness | `error.harness.checkpoint.unsettled` | — | The work order checkpoint has unsettled actions. Cannot resume. |
| `harness.checkpoint.write_failed` | 507 | harness | `error.harness.checkpoint.write_failed` | — | Could not save the session. Check disk space and permissions. Further requests and writes are paused. |
| `harness.context.full` | 413 | harness | `error.harness.context.full` | model, need, window | The next request needs about {need}, beyond the context of {model} ({window}). It was not sent. History was kept. Shorten the message or choose a larger context window. |
| `harness.context.refused` | 413 | harness | `error.harness.context.refused` | model, need, window | The server rejected the context as too long. The next request needs about {need}, beyond the context of {model} ({window}). It was not sent. History was kept. Shorten the message or choose a larger context window. |
| `harness.loop.internal` | 500 | harness | `error.harness.loop.internal` | — | Loop control internal error |
| `harness.model.guarded` | 503 | harness | `error.harness.model.guarded` | — | The controlled model is unavailable. No substitute was selected. |
| `harness.model.transport` | 400 | harness | `error.harness.model.transport` | — | The selected backend cannot use the Plan transport. No request was sent. |
| `harness.output.storage` | 507 | harness | `error.harness.output.storage` | — | Could not save the full tool output. Paused to preserve evidence. Check disk space and permissions. |
| `harness.request.context` | 413 | harness | `error.harness.request.context` | — | The request exceeds the model context window. Shorten the conversation. |
| `harness.request.denied` | 403 | harness | `error.harness.request.denied` | — | The model service denied access. Check region and permissions. |
| `harness.request.failed` | 502 | harness | `error.harness.request.failed` | — | Inference request failed |
| `harness.request.invalid` | 400 | harness | `error.harness.request.invalid` | — | The model service rejected the request. Check the model and request settings. |
| `harness.request.limit` | 429 | harness | `error.harness.request.limit` | — | Request rate or quota limit reached. Try again later. |
| `harness.request.network` | 503 | harness | `error.harness.request.network` | — | Could not connect to the model service. Check your connection. |
| `harness.request.not_sent` | 503 | harness | `error.harness.request.not_sent` | — | Inference request was not sent |
| `harness.request.timeout` | 504 | harness | `error.harness.request.timeout` | — | The model service timed out. Delivery is unconfirmed. The request was not resent. |
| `harness.request.unavailable` | 503 | harness | `error.harness.request.unavailable` | — | The model service is temporarily unavailable. Try again later. |
| `harness.session.locked` | 423 | harness | `error.harness.session.locked` | — | Another window is using the session. Close it and try again. |
| `harness.session.missing` | 404 | harness | `error.harness.session.missing` | — | The session archive could not be found. |
| `harness.session.scope` | 403 | harness | `error.harness.session.scope` | — | The session belongs to another project or cannot be opened outside its team. |
| `harness.stream.crc` | 502 | harness | `error.harness.stream.crc` | — | Bedrock stream checksum failed. |
| `harness.stream.decode` | 502 | harness | `error.harness.stream.decode` | — | Could not decode the model response. |
| `harness.stream.echo` | 502 | harness | `error.harness.stream.echo` | — | The response contained a request credential. Reception stopped. |
| `harness.stream.idle` | 504 | harness | `error.harness.stream.idle` | — | The model stopped responding. The request may still be in progress and was not resent. |
| `harness.stream.interrupted` | 502 | harness | `error.harness.stream.interrupted` | — | The response stream ended before completion. The request was not resent. |
| `harness.stream.items` | 502 | harness | `error.harness.stream.items` | — | The server opened too many output items. Reception stopped. |
| `harness.stream.length` | 502 | harness | `error.harness.stream.length` | — | Invalid Bedrock stream frame length. |
| `harness.summary.failed` | 502 | harness | `error.harness.summary.failed` | — | Summarization paused. History and evidence were kept. Retry or use a larger context window. |
| `harness.summary.handoff` | 413 | harness | `error.harness.summary.handoff` | — | The handoff summary could not fit the target window or cover history. The original model and history were kept. |
| `harness.summary.not_ready` | 409 | harness | `error.harness.summary.not_ready` | — | The session is not ready. The model was not switched. |
| `harness.thinking.effort` | 400 | harness | `error.harness.thinking.effort` | effort | The model does not support {effort} reasoning. Choose low, medium, high or max. |
| `harness.thinking.required` | 400 | harness | `error.harness.thinking.required` | — | This model requires thinking. Choose low reasoning effort or another model. |
