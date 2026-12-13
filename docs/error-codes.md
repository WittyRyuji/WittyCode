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
| `fusion.detail.inference` | 502 | fusion | `error.fusion.detail.inference` | — | Evidence request failed |
| `fusion.detail.protocol` | 502 | fusion | `error.fusion.detail.protocol` | — | Evidence response did not match the requested protocol |
| `fusion.native.checkpoint` | 507 | fusion | `error.fusion.native.checkpoint` | — | A tool or evidence checkpoint failed. The native turn was stopped. |
| `fusion.native.context` | 422 | fusion | `error.fusion.native.context` | — | The saved native context is invalid. The original history was retained. |
| `fusion.native.handoff` | 507 | fusion | `error.fusion.native.handoff` | — | The handoff evidence could not be saved. Compact the conversation and try again. |
| `fusion.native.inactive` | 409 | fusion | `error.fusion.native.inactive` | — | The private tool bridge requires an active Fusion session. |
| `fusion.native.steer_unknown` | 502 | fusion | `error.fusion.native.steer_unknown` | — | Steering delivery is uncertain. The message was not sent again. |
| `fusion.native.unavailable` | 503 | fusion | `error.fusion.native.unavailable` | — | The native seat is unavailable. No substitute model was selected. |
| `fusion.observer.repeat` | 409 | fusion | `error.fusion.observer.repeat` | — | Expert paused after repeated identical calls |
| `fusion.observer.stuck` | 409 | fusion | `error.fusion.observer.stuck` | — | Expert paused because progress has stalled |
| `fusion.order.lost_run` | 502 | fusion | `error.fusion.order.lost_run` | — | Expert execution was interrupted |
| `fusion.policy.invalid` | 422 | fusion | `error.fusion.policy.invalid` | — | The Fusion model or seat settings are invalid. |
| `fusion.restore.budget` | 422 | fusion | `error.fusion.restore.budget` | — | Fusion usage checkpoint could not be restored |
| `fusion.restore.expert_record` | 422 | fusion | `error.fusion.restore.expert_record` | — | Fusion expert record could not be restored |
| `fusion.restore.ledger` | 422 | fusion | `error.fusion.restore.ledger` | — | Fusion plan or allocation ledger could not be restored |
| `fusion.restore.main_model` | 409 | fusion | `error.fusion.restore.main_model` | — | Saved Fusion main model does not match this session |
| `fusion.restore.mode` | 409 | fusion | `error.fusion.restore.mode` | — | Saved Fusion mode does not match this session |
| `fusion.restore.owner` | 422 | fusion | `error.fusion.restore.owner` | — | Fusion owner or usage checkpoint could not be restored |
| `fusion.restore.policy` | 422 | fusion | `error.fusion.restore.policy` | — | Fusion policy could not be restored |
| `fusion.restore.state` | 422 | fusion | `error.fusion.restore.state` | — | Fusion state could not be restored |
| `fusion.seat.no_eligible_affinity` | 409 | fusion | `error.fusion.seat.no_eligible_affinity` | — | No eligible expert seat matches the requested identity |
| `fusion.store.migration_failed` | 507 | fusion | `error.fusion.store.migration_failed` | — | Fusion ledger migration failed |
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
