# Error codes

Generated from `core/error/codes.json`; do not edit this table by hand.

| Reason | Code | Domain | Localization key | Parameters | Default English |
|---|---|---|---|---|---|
| `acp.auth.required` | 401 | acp | `error.acp.auth.required` | — | Native backend sign-in is required |
| `acp.cli.missing` | 503 | acp | `error.acp.cli.missing` | — | Native backend CLI was not found |
| `acp.connection.closed` | 503 | acp | `error.acp.connection.closed` | — | Native backend connection closed |
| `acp.connection.failed` | 503 | acp | `error.acp.connection.failed` | — | Native backend connection failed |
| `acp.prompt.no_report` | 502 | acp | `error.acp.prompt.no_report` | — | Native backend ended without a report |
| `acp.request.timeout` | 504 | acp | `error.acp.request.timeout` | — | Native backend did not respond in time |
| `acp.rpc.failed` | 502 | acp | `error.acp.rpc.failed` | — | Native backend returned an RPC error |
| `acp.session.effort_unconfirmed` | 502 | acp | `error.acp.session.effort_unconfirmed` | — | Native backend did not confirm the original reasoning effort; message not sent |
| `acp.session.load_unavailable` | 409 | acp | `error.acp.session.load_unavailable` | — | Native session cannot be restored |
| `acp.session.missing_id` | 502 | acp | `error.acp.session.missing_id` | — | Native backend did not return a session ID |
| `acp.session.model_unconfirmed` | 502 | acp | `error.acp.session.model_unconfirmed` | — | Native backend did not confirm the original model; message not sent |
| `app.host.disconnected` | 503 | app | `error.app.host.disconnected` | — | Desktop service disconnected |
| `app.host.start_failed` | 503 | app | `error.app.host.start_failed` | — | Desktop startup failed |
| `app.internal` | 500 | app | `error.app.internal` | — | Application internal error |
| `budget.seconds` | 409 | fusion | `error.budget.seconds` | — | Expert round reached its time budget |
| `budget.steps` | 409 | fusion | `error.budget.steps` | — | Expert round reached its step budget |
| `budget.tokens` | 409 | fusion | `error.budget.tokens` | — | The user-specified token limit was reached |
| `fusion.detail.inference` | 502 | fusion | `error.fusion.detail.inference` | — | Evidence request failed |
| `fusion.detail.protocol` | 502 | fusion | `error.fusion.detail.protocol` | — | Evidence response did not match the requested protocol |
| `fusion.observer.repeat` | 409 | fusion | `error.fusion.observer.repeat` | — | Expert paused after repeated identical calls |
| `fusion.observer.stuck` | 409 | fusion | `error.fusion.observer.stuck` | — | Expert paused because progress has stalled |
| `fusion.order.lost_run` | 502 | fusion | `error.fusion.order.lost_run` | — | Expert execution was interrupted |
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
| `harness.checkpoint.write_failed` | 507 | harness | `error.harness.checkpoint.write_failed` | — | Checkpoint could not be saved |
| `harness.loop.internal` | 500 | harness | `error.harness.loop.internal` | — | Loop control internal error |
| `harness.request.failed` | 502 | harness | `error.harness.request.failed` | — | Inference request failed |
| `harness.request.not_sent` | 503 | harness | `error.harness.request.not_sent` | — | Inference request was not sent |
