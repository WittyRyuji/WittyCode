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
| `api.aws.credentials` | 502 | api | `error.api.aws.credentials` | profile, status | AWS SSO returned no role credentials (HTTP {status}). Check the account and role in profile “{profile}”. |
| `api.aws.expired` | 401 | api | `error.api.aws.expired` | profile | The AWS SSO session expired. Run aws sso login --profile {profile}. |
| `api.aws.export` | 500 | api | `error.api.aws.export` | — | The awsCredentialExport command failed. |
| `api.aws.fields` | 422 | api | `error.api.aws.fields` | command | {command} did not provide AccessKeyId and SecretAccessKey. |
| `api.aws.json` | 422 | api | `error.api.aws.json` | command | {command} must print JSON containing Credentials (AccessKeyId, SecretAccessKey and SessionToken). |
| `api.aws.login` | 401 | api | `error.api.aws.login` | profile | Sign in to AWS SSO with aws sso login --profile {profile}. |
| `api.aws.missing` | 404 | api | `error.api.aws.missing` | profile | No profile named “{profile}” was found in ~/.aws. |
| `api.aws.named` | 401 | api | `error.api.aws.named` | profile | No credentials were found in profile “{profile}”. Configure awsAuthRefresh, awsCredentialExport or a Bedrock API key. |
| `api.aws.process` | 500 | api | `error.api.aws.process` | profile | The credential_process command failed for profile “{profile}”. |
| `api.aws.rejected` | 401 | api | `error.api.aws.rejected` | profile | AWS SSO rejected this login. Run aws sso login --profile {profile}. |
| `api.aws.role` | 400 | api | `error.api.aws.role` | profile | Profile “{profile}” uses role_arn. Configure credentials-command with aws configure export-credentials. |
| `api.aws.session` | 404 | api | `error.api.aws.session` | name | No [sso-session {name}] was found in ~/.aws/config. |
| `api.aws.settings` | 400 | api | `error.api.aws.settings` | profile | Profile “{profile}” needs sso_session or sso_start_url, sso_region, sso_account_id and sso_role_name. |
| `api.aws.timeout` | 504 | api | `error.api.aws.timeout` | — | AWS did not respond in time. |
| `api.aws.unavailable` | 503 | api | `error.api.aws.unavailable` | — | Cannot connect to AWS. |
| `api.bedrock.access` | 403 | harness | `error.api.bedrock.access` | model, provider | Check Bedrock Model access and the region for {model} on {provider}. |
| `api.bedrock.command` | 400 | api | `error.api.bedrock.command` | — | Configure awsCredentialExport before using exported credentials for Bedrock. |
| `api.bedrock.empty` | 422 | api | `error.api.bedrock.empty` | command | {command} returned no output. |
| `api.bedrock.exit` | 500 | api | `error.api.bedrock.exit` | command, exit_code | {command} exited with code {exit_code}. |
| `api.bedrock.expected` | 400 | api | `error.api.bedrock.expected` | — | This is not a Bedrock model. |
| `api.bedrock.expired` | 401 | harness | `error.api.bedrock.expired` | model, provider | {provider} rejected AWS credentials for {model}. Renew them or check credentials and region. |
| `api.bedrock.key` | 401 | harness | `error.api.bedrock.key` | model, provider | {provider} rejected the Bedrock API key for {model}. Check AWS_BEARER_TOKEN_BEDROCK and the region. |
| `api.bedrock.metadata_count` | 400 | api | `error.api.bedrock.metadata_count` | count, limit | requestMetadata allows up to {limit} entries; found {count}. |
| `api.bedrock.metadata_field` | 400 | api | `error.api.bedrock.metadata_field` | field | Invalid requestMetadata field “{field}”. AWS requires keys of 1–256 characters and values of up to 256 characters using only letters, digits, spaces and : _ @ $ # = / + , . - . |
| `api.bedrock.model` | 404 | harness | `error.api.bedrock.model` | model, provider | {provider} could not find {model}. Check the Bedrock model ID and region. |
| `api.bedrock.profile` | 400 | harness | `error.api.bedrock.profile` | model, provider | Use an inference profile ID or ARN for {model} on {provider}. |
| `api.bedrock.source` | 400 | api | `error.api.bedrock.source` | — | Invalid Bedrock credential source. |
| `api.bedrock.start` | 503 | api | `error.api.bedrock.start` | command | Failed to start {command}. |
| `api.bedrock.timeout` | 408 | api | `error.api.bedrock.timeout` | command, seconds | {command} did not return within {seconds} seconds. |
| `api.draft.invalid` | 400 | api | `error.api.draft.invalid` | — | Invalid provider data. |
| `api.draft.name` | 400 | api | `error.api.draft.name` | — | Enter a provider name first. |
| `api.draft.protocol` | 400 | api | `error.api.draft.protocol` | — | Unsupported protocol. |
| `api.extra.json` | 400 | api | `error.api.extra.json` | — | Invalid JSON for extra arguments. |
| `api.extra.object` | 400 | api | `error.api.extra.object` | — | Extra arguments must be a JSON object. |
| `api.header.auth` | 400 | api | `error.api.header.auth` | — | A directly entered key conflicts with an Authorization or API key header. Remove the header or change the key source. |
| `api.header.duplicate` | 400 | api | `error.api.header.duplicate` | header | Duplicate request header: {header}. |
| `api.header.empty` | 400 | api | `error.api.header.empty` | — | The header name cannot be empty. |
| `api.header.host` | 400 | api | `error.api.header.host` | — | Directly entered keys are bound to the base URL. Do not override the Host header. |
| `api.header.name` | 400 | api | `error.api.header.name` | — | Invalid request header name. |
| `api.header.newline` | 400 | api | `error.api.header.newline` | header | Header {header} cannot contain line breaks. |
| `api.header.secret` | 400 | api | `error.api.header.secret` | header | Do not put a key directly in header {header}. Use an environment variable. |
| `api.header.variable` | 400 | api | `error.api.header.variable` | header, name | The variable {name} required by header {header} is not set. |
| `api.key.blank` | 400 | api | `error.api.key.blank` | — | Enter the new API key or remove the blank row. |
| `api.key.changed` | 409 | api | `error.api.key.changed` | — | The protocol or base URL has changed. Enter the API key for the new endpoint or choose another key source. |
| `api.key.characters` | 400 | api | `error.api.key.characters` | — | API keys must contain visible ASCII characters only, without spaces or line breaks. |
| `api.key.duplicate` | 409 | api | `error.api.key.duplicate` | name | “{name}” already uses this protocol and address. Edit that provider instead. |
| `api.key.encrypt` | 507 | api | `error.api.key.encrypt` | — | Cannot encrypt the API key for this Windows user. No changes were saved. Retry or use an environment variable. |
| `api.key.inline` | 400 | api | `error.api.key.inline` | — | Do not put keys in the configuration. Use an environment variable or enter the key directly. |
| `api.key.inline_missing` | 400 | api | `error.api.key.inline_missing` | — | This provider has no saved plaintext key. Choose another key source. |
| `api.key.list` | 400 | api | `error.api.key.list` | — | Invalid API key list. |
| `api.key.minimum` | 400 | api | `error.api.key.minimum` | — | Enter at least one API key. |
| `api.key.mode` | 400 | api | `error.api.key.mode` | — | Only direct entry accepts an API key. |
| `api.key.required` | 400 | api | `error.api.key.required` | — | Enter an API key first. |
| `api.key.restart` | 400 | api | `error.api.key.restart` | name | The variable {name} was set after WittyCode started. Restart WittyCode to try again. |
| `api.key.source` | 400 | api | `error.api.key.source` | — | Invalid key source. |
| `api.key.type` | 400 | api | `error.api.key.type` | — | The API key must be text. |
| `api.key.unset` | 400 | api | `error.api.key.unset` | name | The variable {name} is not set. No key was supplied. |
| `api.key.variables` | 400 | api | `error.api.key.variables` | example | Use the dollar sign followed by the variable name in braces, for example {example}. Separate variables with commas. |
| `api.model.context` | 400 | api | `error.api.model.context` | — | The context window must be a positive integer. |
| `api.model.duplicate` | 400 | api | `error.api.model.duplicate` | model | Duplicate model ID: {model}. |
| `api.model.effort` | 400 | api | `error.api.model.effort` | — | Invalid reasoning effort. |
| `api.model.output` | 400 | api | `error.api.model.output` | — | The maximum output must be a positive integer. |
| `api.model.required` | 400 | api | `error.api.model.required` | — | Enter at least one model ID. |
| `api.probe.bedrock` | 400 | api | `error.api.probe.bedrock` | — | Test Bedrock in a session after saving. This connection test is not available for Bedrock. |
| `api.probe.certificate` | 502 | api | `error.api.probe.certificate` | host | HTTPS certificate verification failed for {host}. |
| `api.probe.denied` | 403 | api | `error.api.probe.denied` | — | Invalid key or access to this endpoint was not granted. |
| `api.probe.dns` | 503 | api | `error.api.probe.dns` | host | Cannot resolve the domain for {host}. |
| `api.probe.http` | 502 | api | `error.api.probe.http` | status | The model directory returned HTTP {status}. |
| `api.probe.key` | 401 | api | `error.api.probe.key` | — | Invalid API key. |
| `api.probe.missing` | 404 | api | `error.api.probe.missing` | — | No /models endpoint found. Check the base URL. |
| `api.probe.network` | 503 | api | `error.api.probe.network` | host | Network error connecting to {host}. |
| `api.probe.quota` | 429 | api | `error.api.probe.quota` | — | Too many requests or quota exhausted. |
| `api.probe.refused` | 503 | api | `error.api.probe.refused` | host | Connection to {host} refused. Is the service running? |
| `api.probe.timeout` | 504 | api | `error.api.probe.timeout` | host, seconds | No response from {host} within {seconds} seconds. |
| `api.probe.unexpected` | 500 | api | `error.api.probe.unexpected` | — | The connection test failed unexpectedly. |
| `api.probe.upstream` | 502 | api | `error.api.probe.upstream` | status | The model directory returned a server error (HTTP {status}). |
| `api.reasoning.bedrock` | 400 | api | `error.api.reasoning.bedrock` | — | Reasoning arguments apply to Chat, Responses and Anthropic HTTP, not Bedrock. |
| `api.reasoning.finite` | 400 | api | `error.api.reasoning.finite` | — | Reasoning arguments must be valid JSON without NaN or Infinity. |
| `api.reasoning.json` | 400 | api | `error.api.reasoning.json` | — | Invalid JSON for reasoning arguments. |
| `api.reasoning.keys` | 400 | api | `error.api.reasoning.keys` | — | Reasoning arguments require object values with keys off/minimal/low/medium/high/xhigh/max. A null value removes the corresponding top-level field. |
| `api.reasoning.object` | 400 | api | `error.api.reasoning.object` | — | Reasoning arguments must be a JSON object. |
| `api.reasoning.text` | 400 | api | `error.api.reasoning.text` | — | Reasoning arguments must be JSON text. |
| `api.request.key` | 403 | harness | `error.api.request.key` | model, provider | {provider} rejected the API key. Check access to {model}. |
| `api.request.limit` | 429 | harness | `error.api.request.limit` | model, provider | {provider} rate or quota limit reached for {model}. |
| `api.request.model` | 404 | harness | `error.api.request.model` | model, provider | {provider} could not find the endpoint or {model}. Check the base URL and model ID. |
| `api.request.network` | 503 | harness | `error.api.request.network` | model, provider | Could not reach {provider} for {model}. Check the connection. |
| `api.request.unavailable` | 503 | harness | `error.api.request.unavailable` | model, provider | {provider} is temporarily unavailable for {model}. Try again later. |
| `api.settings.backup` | 507 | api | `error.api.settings.backup` | — | Cannot back up the settings file. It is unchanged. |
| `api.settings.encoding` | 422 | api | `error.api.settings.encoding` | — | The settings file is not UTF-8 text. It is unchanged. |
| `api.settings.json` | 422 | api | `error.api.settings.json` | — | Invalid JSON. Repair the settings file first. It is unchanged. |
| `api.settings.missing` | 404 | api | `error.api.settings.missing` | — | No provider model was found after saving. Check the model ID and address. |
| `api.settings.models` | 422 | api | `error.api.settings.models` | — | customModels is not an array. The settings file is unchanged. |
| `api.settings.object` | 422 | api | `error.api.settings.object` | — | The root of the settings file is not an object. It is unchanged. |
| `api.settings.read` | 507 | api | `error.api.settings.read` | — | Cannot read the settings file. It is unchanged. |
| `api.settings.sidecar` | 507 | api | `error.api.settings.sidecar` | — | Cannot save provider names. |
| `api.settings.write` | 507 | api | `error.api.settings.write` | — | Cannot write the model configuration. Another program may be using it. |
| `api.setup.config` | 400 | harness | `error.api.setup.config` | — | Could not prepare the API credentials or headers. Check the provider settings. |
| `api.setup.credentials` | 401 | harness | `error.api.setup.credentials` | — | No AWS credentials were found in the environment or default profile. Configure awsAuthRefresh, awsCredentialExport or a Bedrock API key. |
| `api.setup.decrypt` | 400 | harness | `error.api.setup.decrypt` | — | Could not decrypt the saved API key. Use the original Windows account and endpoint or enter the key again. |
| `api.setup.header` | 400 | harness | `error.api.setup.header` | — | Remove the Host, Authorization or API key header that conflicts with the saved key. |
| `api.setup.metadata` | 400 | harness | `error.api.setup.metadata` | — | Check the number, length and characters of the Bedrock requestMetadata entries. |
| `api.setup.region` | 400 | harness | `error.api.setup.region` | — | Set the AWS region in bedrock.awsRegion, AWS_REGION or the AWS profile. |
| `api.setup.removed` | 404 | harness | `error.api.setup.removed` | — | This model is no longer configured. Add it back or choose another model. |
| `api.setup.selection` | 400 | harness | `error.api.setup.selection` | — | The selected API key no longer exists. Select a key in the model settings. |
| `api.setup.variable` | 400 | harness | `error.api.setup.variable` | name | Set the environment variable {name} before sending. No restart is needed. |
| `api.setup.window` | 400 | harness | `error.api.setup.window` | — | Set the model context window under Accounts and models before sending. |
| `api.url.credentials` | 400 | api | `error.api.url.credentials` | — | Do not put a username or password in the base URL. Configure the key source separately. |
| `api.url.empty` | 400 | api | `error.api.url.empty` | — | The base URL cannot be empty. |
| `api.url.scheme` | 400 | api | `error.api.url.scheme` | — | The base URL must start with http:// or https://. |
| `app.antigravity.settings` | 400 | app | `error.app.antigravity.settings` | — | Invalid Antigravity path or activation setting. |
| `app.api.unavailable` | 503 | app | `error.app.api.unavailable` | — | API providers are unavailable. |
| `app.archive.empty` | 409 | app | `error.app.archive.empty` | — | This session has no content yet. Close it instead. |
| `app.archive.running` | 409 | app | `error.app.archive.running` | — | Stop the running session before archiving it. |
| `app.closing` | 409 | app | `error.app.closing` | — | The app is closing. |
| `app.command.arguments` | 400 | app | `error.app.command.arguments` | — | Command parameters must be an object. |
| `app.command.busy` | 429 | app | `error.app.command.busy` | — | Too many pending requests. |
| `app.command.failed` | 500 | app | `error.app.command.failed` | — | The operation failed unexpectedly. |
| `app.command.missing` | 404 | app | `error.app.command.missing` | name | Unknown command: {name} |
| `app.command.timeout` | 408 | app | `error.app.command.timeout` | seconds, name | WittyCode did not respond within {seconds} seconds ({name}). |
| `app.default.fusion` | 400 | app | `error.app.default.fusion` | — | Fusion is a session mode, not a default model. |
| `app.default.speed` | 400 | app | `error.app.default.speed` | — | ChatGPT speed can only be chosen in a session, not saved as a default model. |
| `app.default.stale` | 409 | app | `error.app.default.stale` | — | The default model changed. The earlier selection was not applied. |
| `app.engine.devin` | 503 | app | `error.app.engine.devin` | — | Devin CLI not found. Install it and sign in under Settings → Accounts and models. |
| `app.engine.factory` | 503 | app | `error.app.engine.factory` | — | This build does not include Factory CLI support. |
| `app.engine.harness` | 503 | app | `error.app.engine.harness` | — | WittyCode's own agent loop is unavailable in this build. |
| `app.expert.enabled` | 400 | app | `error.app.expert.enabled` | — | Invalid expert activation setting. |
| `app.expert.id` | 400 | app | `error.app.expert.id` | — | Invalid expert ID. |
| `app.expert.settings` | 400 | app | `error.app.expert.settings` | — | Invalid expert settings. |
| `app.expert.tags` | 400 | app | `error.app.expert.tags` | — | Invalid expert tags. |
| `app.expert.version` | 400 | app | `error.app.expert.version` | — | Invalid expert version. |
| `app.factory.settings` | 400 | app | `error.app.factory.settings` | — | Invalid Factory path or activation setting. |
| `app.fusion.change` | 409 | app | `error.app.fusion.change` | — | The session is not ready to change the Fusion main model. |
| `app.fusion.grant` | 409 | app | `error.app.fusion.grant` | — | The session is not ready for model authorization. |
| `app.fusion.missing` | 503 | app | `error.app.fusion.missing` | — | The main model is unavailable. No other model was selected automatically. |
| `app.fusion.mode` | 400 | app | `error.app.fusion.mode` | — | Invalid Fusion mode setting. |
| `app.fusion.not_ready` | 409 | app | `error.app.fusion.not_ready` | — | Wait until the session is ready before switching Fusion. |
| `app.fusion.reasoning` | 400 | app | `error.app.fusion.reasoning` | — | Invalid Fusion reasoning level. |
| `app.fusion.stale` | 409 | app | `error.app.fusion.stale` | — | The session closed or changed. The main model is unchanged. |
| `app.fusion.transfer` | 409 | app | `error.app.fusion.transfer` | — | The session is not ready to transfer to an expert. |
| `app.fusion.unavailable` | 503 | app | `error.app.fusion.unavailable` | — | The Fusion main model is unavailable. No other model will be selected automatically. |
| `app.grok.unavailable` | 503 | app | `error.app.grok.unavailable` | — | Grok subscription sign-in is unavailable in this build. |
| `app.handoff.cancelled` | 499 | app | `error.app.handoff.cancelled` | — | The switch stopped. The message and pending selection were retained without an automatic retry. |
| `app.handoff.declined` | 409 | app | `error.app.handoff.declined` | — | The selected model could not receive the handoff. The message and pending selection were retained. Please retry. |
| `app.handoff.reasoning` | 409 | app | `error.app.handoff.reasoning` | — | The target reasoning setting did not take effect. The message was not sent. |
| `app.history.expert` | 507 | app | `error.app.history.expert` | — | Cannot index the expert history locally. The original records are unchanged. |
| `app.history.index` | 507 | app | `error.app.history.index` | — | Cannot create a page index. The original archive was not changed and no message was sent. |
| `app.history.offline` | 503 | app | `error.app.history.offline` | — | The original session is offline. History was not imported. |
| `app.history.task` | 404 | app | `error.app.history.task` | — | This subtask no longer exists. |
| `app.host.bridge` | 503 | app | `error.app.host.bridge` | — | Cannot connect to the WittyCode service. The desktop bridge is unavailable. |
| `app.host.disconnected` | 503 | app | `error.app.host.disconnected` | — | The desktop service disconnected. No action was resent. Reopen the app and check the conversation. |
| `app.host.frame` | 502 | app | `error.app.host.frame` | — | The desktop service sent an invalid reply. No action was resent. |
| `app.host.invalid` | 400 | app | `error.app.host.invalid` | — | Invalid desktop command source or arguments. |
| `app.host.size` | 413 | app | `error.app.host.size` | — | The request is too large for the desktop service. |
| `app.host.start_failed` | 503 | app | `error.app.host.start_failed` | — | Desktop startup failed |
| `app.import.unavailable` | 503 | app | `error.app.import.unavailable` | — | Importing from other apps is unavailable in this build. |
| `app.internal` | 500 | app | `error.app.internal` | — | Application internal error |
| `app.memory.unavailable` | 503 | app | `error.app.memory.unavailable` | — | Shared memory is unavailable in this build. |
| `app.model.cancelled` | 499 | app | `error.app.model.cancelled` | — | Model selection stopped. The message was not sent. |
| `app.model.effort` | 400 | app | `error.app.model.effort` | — | This model does not support the selected reasoning effort. |
| `app.model.empty` | 503 | app | `error.app.model.empty` | — | No models are available. Sign in or add an API provider in Settings → Accounts and models. |
| `app.model.pending` | 503 | app | `error.app.model.pending` | — | The selected model is unavailable. The original model and pending selection are unchanged. |
| `app.model.reasoning` | 400 | app | `error.app.model.reasoning` | — | This model does not support the selected reasoning level. |
| `app.model.refreshing` | 409 | app | `error.app.model.refreshing` | — | The model catalog is updating. Select the model again. |
| `app.model.speed` | 409 | app | `error.app.model.speed` | — | The selected ChatGPT speed is unavailable. Select the model again. |
| `app.model.stale` | 409 | app | `error.app.model.stale` | — | The session or model changed. The earlier selection was not applied. |
| `app.model.unavailable` | 503 | app | `error.app.model.unavailable` | — | The selected model is unavailable. The original model is unchanged. |
| `app.open.fusion` | 503 | app | `error.app.open.fusion` | — | The Fusion main model is unavailable. No substitute model will be chosen. |
| `app.open.mode` | 400 | app | `error.app.open.mode` | — | Invalid mode for the new session. |
| `app.open.model` | 400 | app | `error.app.open.model` | — | Invalid model for the new session. |
| `app.open.settings` | 400 | app | `error.app.open.settings` | — | Invalid temporary settings for the new session. |
| `app.open.stale` | 409 | app | `error.app.open.stale` | — | The selected model changed. The session was not opened. |
| `app.order.invalid` | 400 | app | `error.app.order.invalid` | — | Invalid session order. |
| `app.order.missing` | 409 | app | `error.app.order.missing` | — | Only sessions still in the list can be moved. |
| `app.order.pinned` | 409 | app | `error.app.order.pinned` | — | Move sessions within the same pinned or unpinned section. |
| `app.order.project` | 409 | app | `error.app.order.project` | — | Move only listed sessions within the same project. |
| `app.pin.invalid` | 400 | app | `error.app.pin.invalid` | — | Invalid pin parameters. |
| `app.pin.limit` | 409 | app | `error.app.pin.limit` | — | The maximum number of pinned sessions has been reached. |
| `app.pin.unsaved` | 409 | app | `error.app.pin.unsaved` | — | Only saved sessions from this project's list can be pinned. |
| `app.plan.unavailable` | 503 | app | `error.app.plan.unavailable` | — | ChatGPT Plan is unavailable in this build. |
| `app.rename.empty` | 409 | app | `error.app.rename.empty` | — | Send the first message before renaming this session. |
| `app.rename.invalid` | 400 | app | `error.app.rename.invalid` | — | Invalid name. |
| `app.send.restored` | 499 | app | `error.app.send.restored` | — | Preparation stopped. The message was returned to the composer without an automatic retry. |
| `app.send.stopped` | 499 | app | `error.app.send.stopped` | — | Preparation stopped. Check the transcript. There was no automatic retry. |
| `app.settings.busy` | 409 | app | `error.app.settings.busy` | — | A model handoff is being summarized. Change settings later. |
| `app.settings.percent` | 400 | app | `error.app.settings.percent` | — | The percentages must add up to 100%. |
| `app.settings.save` | 507 | app | `error.app.settings.save` | — | Could not save settings to disk. |
| `app.settings.sidebar` | 507 | app | `error.app.settings.sidebar` | — | Cannot save session list settings. The original records are unchanged. |
| `app.settings.stale` | 409 | app | `error.app.settings.stale` | — | The session closed or changed. The previous settings were not applied. |
| `app.settings.unknown` | 404 | app | `error.app.settings.unknown` | — | Unknown setting. |
| `app.switch.active` | 409 | app | `error.app.switch.active` | — | Finish the active turn, queued messages and goal before switching models or Fusion. |
| `app.switch.cancelled` | 499 | app | `error.app.switch.cancelled` | — | The model switch stopped. The original model and history were retained. |
| `app.switch.failed` | 500 | app | `error.app.switch.failed` | — | The model switch failed. |
| `app.switch.not_ready` | 409 | app | `error.app.switch.not_ready` | — | The session is not ready. Switch engines later. |
| `app.switch.plan` | 409 | app | `error.app.switch.plan` | — | Resolve the pending plan before switching Fusion. |
| `app.switch.running` | 409 | app | `error.app.switch.running` | — | Wait for the turn to finish before switching engines. |
| `app.switch.stale` | 409 | app | `error.app.switch.stale` | — | The selected model changed or became unavailable during handoff. The original session is unchanged. |
| `app.switch.summary` | 500 | app | `error.app.switch.summary` | — | Summarization did not finish. The original model is still selected. |
| `archive.ambiguous` | 422 | archive | `error.archive.ambiguous` | — | A session event position is ambiguous. |
| `archive.binding` | 409 | archive | `error.archive.binding` | — | The archive belongs to another session or backend. |
| `archive.boundary` | 409 | archive | `error.archive.boundary` | — | The summary or retained range does not match the session log. |
| `archive.changed` | 409 | archive | `error.archive.changed` | — | The archive changed while it was being read. Reopen the session. |
| `archive.event` | 422 | archive | `error.archive.event` | — | The session event log contains an invalid record. |
| `archive.gap` | 422 | archive | `error.archive.gap` | — | The session event log has a gap. |
| `archive.generation` | 422 | archive | `error.archive.generation` | — | A committed session snapshot is missing or damaged. |
| `archive.handoff` | 422 | archive | `error.archive.handoff` | — | The native handoff record is missing or invalid. |
| `archive.index` | 422 | archive | `error.archive.index` | — | The session archive index version is not supported. |
| `archive.invalid` | 400 | archive | `error.archive.invalid` | — | Invalid session archive request. |
| `archive.ledger` | 422 | archive | `error.archive.ledger` | — | The session budget ledger is invalid. |
| `archive.manifest` | 422 | archive | `error.archive.manifest` | — | The session archive manifest is missing or invalid. |
| `archive.path` | 400 | archive | `error.archive.path` | — | Invalid archive path. Check the folder name, length and links. |
| `archive.recovery` | 409 | archive | `error.archive.recovery` | — | Reopen the session to recover its event log before writing again. |
| `archive.repack` | 422 | archive | `error.archive.repack` | — | The reorganized session log could not be verified. |
| `archive.rollback` | 507 | archive | `error.archive.rollback` | — | Could not save the checkpoint or restore the previous archive manifest. |
| `archive.seal` | 422 | archive | `error.archive.seal` | — | A session event log seal is invalid. |
| `archive.snapshot` | 422 | archive | `error.archive.snapshot` | — | The staged session snapshot failed verification. |
| `archive.stale` | 409 | archive | `error.archive.stale` | — | The staged session snapshot is no longer current. |
| `archive.storage` | 507 | archive | `error.archive.storage` | — | Could not access the session archive. Check disk space and permissions. |
| `archive.too_large` | 413 | archive | `error.archive.too_large` | — | The archive file exceeds the size limit. |
| `archive.volume_full` | 507 | archive | `error.archive.volume_full` | — | The session has no event log volumes left. |
| `archive.volume_limit` | 413 | archive | `error.archive.volume_limit` | — | A session event is too large for a log volume. |
| `archive.volume_missing` | 422 | archive | `error.archive.volume_missing` | — | A session event log volume is missing. |
| `attachment.archive.compression` | 422 | attachment | `error.attachment.archive.compression` | — | This ZIP compression method is not supported. |
| `attachment.archive.duplicate` | 422 | attachment | `error.attachment.archive.duplicate` | — | The archive contains duplicate names. No attachment was added. |
| `attachment.archive.empty` | 422 | attachment | `error.attachment.archive.empty` | — | The archive contains no text files to attach. |
| `attachment.archive.expanded` | 413 | attachment | `error.attachment.archive.expanded` | limit | The archive expands to more than {limit} MB. |
| `attachment.archive.invalid` | 422 | attachment | `error.attachment.archive.invalid` | — | The archive is damaged or its format is unsupported. No attachment was added. |
| `attachment.archive.length` | 422 | attachment | `error.attachment.archive.length` | — | A file in the archive has an invalid length. No attachment was added. |
| `attachment.archive.limit` | 413 | attachment | `error.attachment.archive.limit` | count, limit | Archives may contain up to {count} entries and expand to at most {limit} MB. |
| `attachment.archive.password` | 422 | attachment | `error.attachment.archive.password` | — | Password-protected archives are not supported. |
| `attachment.archive.path` | 422 | attachment | `error.attachment.archive.path` | — | The archive contains unsafe file names. No attachment was added. |
| `attachment.archive.source` | 413 | attachment | `error.attachment.archive.source` | limit | The archive exceeds {limit} MB. |
| `attachment.archive.special` | 422 | attachment | `error.attachment.archive.special` | — | The archive contains links or special files. No attachment was added. |
| `attachment.archive.text` | 413 | attachment | `error.attachment.archive.text` | limit | Extracted text exceeds {limit} MB. Split it into smaller archives. |
| `attachment.binary` | 400 | attachment | `error.attachment.binary` | — | This binary file is not an image, PDF or text. The model cannot read it. |
| `attachment.count` | 413 | attachment | `error.attachment.count` | limit | Attach up to {limit} files at a time. |
| `attachment.data` | 422 | attachment | `error.attachment.data` | — | The data is damaged. |
| `attachment.empty` | 400 | attachment | `error.attachment.empty` | — | The file is empty. |
| `attachment.folder` | 400 | attachment | `error.attachment.folder` | — | This is a folder. Only files can be attached. |
| `attachment.image` | 422 | attachment | `error.attachment.image` | — | The image is damaged or its format was not recognized. |
| `attachment.image_size` | 413 | attachment | `error.attachment.image_size` | limit | The image still exceeds {limit} MB after compression. |
| `attachment.missing` | 404 | attachment | `error.attachment.missing` | — | File not found or access denied. |
| `attachment.pdf_size` | 413 | attachment | `error.attachment.pdf_size` | limit, size | This PDF is {size}, over the {limit} MB limit. |
| `attachment.read` | 507 | attachment | `error.attachment.read` | — | Cannot read the file. Check permissions and whether it is in use. |
| `attachment.size` | 413 | attachment | `error.attachment.size` | limit, size | File too large ({size}, limit {limit} MB). |
| `attachment.special` | 400 | attachment | `error.attachment.special` | — | This is not a regular file. |
| `attachment.text_size` | 413 | attachment | `error.attachment.text_size` | limit, size | This text file is {size}, over the {limit} MB limit. |
| `attachment.total` | 413 | attachment | `error.attachment.total` | limit, size | Attachments cannot exceed {limit} MB in total ({size} already attached). |
| `budget.seconds` | 409 | fusion | `error.budget.seconds` | — | Expert round reached its time budget |
| `budget.steps` | 409 | fusion | `error.budget.steps` | — | Expert round reached its step budget |
| `budget.tokens` | 409 | fusion | `error.budget.tokens` | — | The user-specified token limit was reached |
| `catalog.arguments` | 422 | catalog | `error.catalog.arguments` | base, entry, locale | {locale}: arguments of {entry} differ from {base} |
| `catalog.base` | 404 | catalog | `error.catalog.base` | base | The base catalog {base} is missing. |
| `catalog.json` | 422 | catalog | `error.catalog.json` | line | Invalid JSON string on line {line} |
| `catalog.key` | 422 | catalog | `error.catalog.key` | line | Invalid or duplicate key on line {line} |
| `catalog.keys` | 422 | catalog | `error.catalog.keys` | base, locale | {locale}: keys differ from {base} |
| `catalog.name` | 422 | catalog | `error.catalog.name` | locale | Invalid catalog name: {locale} |
| `catalog.text` | 422 | catalog | `error.catalog.text` | line | Invalid text or placeholder on line {line} |
| `connection.args` | 400 | connection | `error.connection.args` | — | MCP args must be an array of strings. |
| `connection.changed` | 409 | connection | `error.connection.changed` | — | The source changed after preview. Review and confirm it again. |
| `connection.command` | 400 | connection | `error.connection.command` | — | MCP requires a command or HTTPS service URL. |
| `connection.config_parse` | 400 | connection | `error.connection.config_parse` | — | MCP configuration must be valid JSON or TOML. |
| `connection.config_read` | 507 | connection | `error.connection.config_read` | — | Cannot access this configuration. Check file permissions. |
| `connection.config_size` | 400 | connection | `error.connection.config_size` | — | MCP configuration is invalid or too long. |
| `connection.config_type` | 400 | connection | `error.connection.config_type` | — | MCP configuration must be an object. |
| `connection.configuration` | 400 | connection | `error.connection.configuration` | — | Connection configuration must be a JSON object. |
| `connection.confirm_command` | 403 | connection | `error.connection.confirm_command` | — | Confirm the command before enabling or changing executable configuration. |
| `connection.confirm_import` | 403 | connection | `error.connection.confirm_import` | — | Confirm the executable commands in this import first. |
| `connection.confirm_mcp` | 403 | connection | `error.connection.confirm_mcp` | — | Confirm this MCP command or URL first. |
| `connection.connector_name` | 409 | connection | `error.connection.connector_name` | — | This MCP name is reserved for a built-in connector. Choose another name. |
| `connection.directory_read` | 507 | connection | `error.connection.directory_read` | — | Cannot access the plugin directory. Check file permissions. |
| `connection.duplicate` | 409 | connection | `error.connection.duplicate` | — | There is already an MCP server with this name in this scope. Edit it instead. |
| `connection.empty` | 404 | connection | `error.connection.empty` | — | No skill, plugin, hook or MCP configuration was found to import. |
| `connection.enabled` | 400 | connection | `error.connection.enabled` | — | Enabled must be a boolean. |
| `connection.env` | 400 | connection | `error.connection.env` | — | MCP env must map names to environment variable references. |
| `connection.env_vars` | 400 | connection | `error.connection.env_vars` | — | MCP env_vars must be an array of environment variable names. |
| `connection.existing` | 409 | connection | `error.connection.existing` | — | An MCP configuration file with this name already exists. It was not overwritten. |
| `connection.expired` | 409 | connection | `error.connection.expired` | — | Import preview expired. Preview it again. |
| `connection.hook_command` | 400 | connection | `error.connection.hook_command` | — | Hook command must not be empty. |
| `connection.hook_denied` | 403 | connection | `error.connection.hook_denied` | — | An enabled hook denied this operation. |
| `connection.hook_event` | 400 | connection | `error.connection.hook_event` | — | Local hooks support command handlers for SessionStart, SessionEnd, UserPromptSubmit, PreToolUse, PostToolUse and Stop. |
| `connection.hook_expired` | 408 | connection | `error.connection.hook_expired` | — | The hook timed out and was stopped. The tool did not run. |
| `connection.hook_failed` | 500 | connection | `error.connection.hook_failed` | — | The hook failed. The tool did not run. |
| `connection.hook_matcher` | 400 | connection | `error.connection.hook_matcher` | — | Hook matcher must be a regular expression of up to 500 characters. |
| `connection.hook_regex` | 400 | connection | `error.connection.hook_regex` | — | Hook matcher is not a valid regular expression. |
| `connection.hook_timeout` | 400 | connection | `error.connection.hook_timeout` | — | Hook timeout must be between 0 and 120 seconds. |
| `connection.inactive` | 409 | connection | `error.connection.inactive` | — | Import and enable this MCP server before testing the connection. |
| `connection.manifest.directory` | 400 | connection | `error.connection.manifest.directory` | — | A plugin directory needs .codex-plugin/plugin.json. A skill directory needs SKILL.md. |
| `connection.manifest.events` | 400 | connection | `error.connection.manifest.events` | — | Plugin hooks must be an event configuration object. |
| `connection.manifest.group` | 400 | connection | `error.connection.manifest.group` | — | Each plugin hook group must include a hooks array. |
| `connection.manifest.handler` | 400 | connection | `error.connection.manifest.handler` | — | Each plugin hook handler must be an object. |
| `connection.manifest.hooks` | 400 | connection | `error.connection.manifest.hooks` | — | Each hook group must include a hooks array. |
| `connection.manifest.mcp` | 400 | connection | `error.connection.manifest.mcp` | — | MCP configuration must be an object keyed by server name. |
| `connection.manifest.missing` | 404 | connection | `error.connection.manifest.missing` | — | Local configuration file or plugin directory not found. |
| `connection.manifest.path` | 403 | connection | `error.connection.manifest.path` | — | The plugin manifest path points outside its directory. |
| `connection.manifest.relative` | 400 | connection | `error.connection.manifest.relative` | — | Use paths relative to the plugin directory in the plugin manifest. |
| `connection.manifest.skills` | 400 | connection | `error.connection.manifest.skills` | — | Plugin skills must be a relative directory or an array of directories. |
| `connection.memory_name` | 409 | connection | `error.connection.memory_name` | — | This MCP name is reserved for shared memory. Choose another name. |
| `connection.missing` | 404 | connection | `error.connection.missing` | — | Connection not found. |
| `connection.multiple` | 400 | connection | `error.connection.multiple` | — | Add one MCP server at a time. |
| `connection.name` | 400 | connection | `error.connection.name` | — | Use only letters, digits, dots, hyphens or underscores in the MCP name. |
| `connection.options` | 400 | connection | `error.connection.options` | options | Unsupported MCP options: {options}. The server was not enabled. |
| `connection.plugin_read` | 507 | connection | `error.connection.plugin_read` | — | Cannot access the plugin configuration. Check file permissions. |
| `connection.preview` | 400 | connection | `error.connection.preview` | — | Invalid import preview ID. Preview the import again. |
| `connection.preview_required` | 409 | connection | `error.connection.preview_required` | — | Update this plugin through the import preview to confirm all commands together. |
| `connection.project` | 403 | connection | `error.connection.project` | — | This connection belongs to another project. |
| `connection.reference` | 400 | connection | `error.connection.reference` | — | Use environment variable references in MCP env, not literal secrets. |
| `connection.registry` | 422 | connection | `error.connection.registry` | — | The connections file is damaged. Back it up and repair it before saving. |
| `connection.secret` | 403 | connection | `error.connection.secret` | — | The configuration may contain a secret. Reference an environment variable instead. |
| `connection.server_name` | 400 | connection | `error.connection.server_name` | — | The name does not match the server name in the configuration. |
| `connection.skill_config` | 400 | connection | `error.connection.skill_config` | — | Provide a valid path to SKILL.md. |
| `connection.skill_path` | 404 | connection | `error.connection.skill_path` | — | The skill path must point to an existing SKILL.md file. |
| `connection.skill_read` | 507 | connection | `error.connection.skill_read` | — | Cannot read the skill source. Check the path, directory links and permissions. |
| `connection.skill_scope` | 403 | connection | `error.connection.skill_scope` | — | The skill path is outside its plugin directory. |
| `connection.source.access` | 507 | connection | `error.connection.source.access` | — | Cannot access the connection source. Check the folder and permissions. |
| `connection.source.directory_link` | 403 | connection | `error.connection.source.directory_link` | — | The plugin contains a directory link. Provide a local copy without links. |
| `connection.source.file_link` | 403 | connection | `error.connection.source.file_link` | — | The plugin contains a symbolic link. Provide a local copy without links. |
| `connection.source.limit` | 413 | connection | `error.connection.source.limit` | — | Plugin exceeds the local import limit (1,000 files or 12 MB). |
| `connection.source.link` | 403 | connection | `error.connection.source.link` | — | The connection source contains a directory link. Provide a local copy without links. |
| `connection.source.local` | 400 | connection | `error.connection.source.local` | — | Import connections from local files only. |
| `connection.source.missing` | 404 | connection | `error.connection.source.missing` | — | The connection source no longer exists. Select it again. |
| `connection.source.read` | 422 | connection | `error.connection.source.read` | — | Cannot read the connection file. Check JSON or TOML syntax and file permissions. |
| `connection.source.size` | 413 | connection | `error.connection.source.size` | — | The connection file is too large. |
| `connection.source_changed` | 409 | connection | `error.connection.source_changed` | — | The connection source changed. Preview and confirm the import again. |
| `connection.stdio` | 400 | connection | `error.connection.stdio` | — | Unsupported stdio MCP option or transport. The server was not enabled. |
| `connection.variable` | 400 | connection | `error.connection.variable` | variable | MCP environment variable {variable} is not set. |
| `data.busy` | 423 | data | `error.data.busy` | — | Another installer is preparing the profile layout. |
| `data.changed` | 409 | data | `error.data.changed` | — | Original profile data changed during migration. |
| `data.changed_before_commit` | 409 | data | `error.data.changed_before_commit` | — | Profile data changed before layout commit. |
| `data.conflict` | 409 | data | `error.data.conflict` | — | Legacy expert overrides conflict with the expert catalog. |
| `data.copy_conflict` | 409 | data | `error.data.copy_conflict` | — | Existing candidate profile data do not match the original. |
| `data.folder` | 400 | data | `error.data.folder` | — | A dedicated profile directory is required. |
| `data.invalid_layout` | 422 | data | `error.data.invalid_layout` | — | Cannot confirm the active profile data layout. |
| `data.link` | 409 | data | `error.data.link` | — | The profile root must not resolve through a link. |
| `data.new_link` | 409 | data | `error.data.new_link` | — | The new profile path resolves through a link. |
| `data.override_link` | 409 | data | `error.data.override_link` | — | The expert override directory resolves through a link. |
| `data.special` | 409 | data | `error.data.special` | — | Profile migration encountered a link or a special file. |
| `data.verify` | 507 | data | `error.data.verify` | — | A copied profile directory failed verification. |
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
| `fusion.catalog.bodies` | 507 | fusion | `error.fusion.catalog.bodies` | — | Expert catalog bodies must be a directory. |
| `fusion.catalog.body_missing` | 422 | fusion | `error.fusion.catalog.body_missing` | — | The controlled expert body is missing. |
| `fusion.catalog.builtin` | 422 | fusion | `error.fusion.catalog.builtin` | — | A built-in Fusion identity is missing. |
| `fusion.catalog.capabilities_protected` | 403 | fusion | `error.fusion.catalog.capabilities_protected` | — | Built-in Fusion capabilities are protected. |
| `fusion.catalog.changed` | 409 | fusion | `error.fusion.catalog.changed` | — | An immutable expert body already has different content. |
| `fusion.catalog.conflict` | 409 | fusion | `error.fusion.catalog.conflict` | — | The expert version changed; refresh before saving. |
| `fusion.catalog.create` | 507 | fusion | `error.fusion.catalog.create` | — | Cannot create the expert catalog folder. |
| `fusion.catalog.disabled` | 409 | fusion | `error.fusion.catalog.disabled` | — | This expert is disabled; resolve a previously frozen version explicitly instead. |
| `fusion.catalog.encoding` | 422 | fusion | `error.fusion.catalog.encoding` | — | The controlled expert body must be UTF-8. |
| `fusion.catalog.hash` | 422 | fusion | `error.fusion.catalog.hash` | — | Cannot publish bytes under a different expert body identity. |
| `fusion.catalog.index` | 507 | fusion | `error.fusion.catalog.index` | — | Could not initialize the expert catalog index. |
| `fusion.catalog.inspect` | 507 | fusion | `error.fusion.catalog.inspect` | — | Cannot inspect the expert catalog root. |
| `fusion.catalog.integrity` | 422 | fusion | `error.fusion.catalog.integrity` | — | The controlled expert body failed its integrity check. |
| `fusion.catalog.links` | 403 | fusion | `error.fusion.catalog.links` | — | Expert catalog storage links are not allowed. |
| `fusion.catalog.missing` | 404 | fusion | `error.fusion.catalog.missing` | — | No visible expert matches this stable id. |
| `fusion.catalog.outside` | 403 | fusion | `error.fusion.catalog.outside` | — | The controlled expert body escapes the catalog. |
| `fusion.catalog.path_invalid` | 422 | fusion | `error.fusion.catalog.path_invalid` | — | The controlled expert body path is invalid. |
| `fusion.catalog.protected` | 403 | fusion | `error.fusion.catalog.protected` | — | Built-in Fusion identities are protected. |
| `fusion.catalog.read` | 507 | fusion | `error.fusion.catalog.read` | — | Cannot read the controlled expert body. |
| `fusion.catalog.root` | 507 | fusion | `error.fusion.catalog.root` | — | Expert catalog root must be a directory. |
| `fusion.catalog.schema` | 422 | fusion | `error.fusion.catalog.schema` | — | Unsupported expert catalog schema version. |
| `fusion.catalog.tombstone` | 409 | fusion | `error.fusion.catalog.tombstone` | — | This version is a deletion tombstone, not a runnable expert. |
| `fusion.catalog.too_large` | 413 | fusion | `error.fusion.catalog.too_large` | — | The controlled expert body is too large. |
| `fusion.catalog.version` | 404 | fusion | `error.fusion.catalog.version` | — | No such expert version. |
| `fusion.debate.empty` | 502 | fusion | `error.fusion.debate.empty` | — | L2 returned an empty challenge. |
| `fusion.debate.failed` | 502 | fusion | `error.fusion.debate.failed` | — | The debate seat failed. |
| `fusion.debate.fields` | 502 | fusion | `error.fusion.debate.fields` | — | L1 must return only hypothesis and open_issue. |
| `fusion.debate.json` | 502 | fusion | `error.fusion.debate.json` | — | L1 returned no JSON decision. |
| `fusion.debate.object` | 502 | fusion | `error.fusion.debate.object` | — | L1 returned a non-object decision. |
| `fusion.debate.reply` | 502 | fusion | `error.fusion.debate.reply` | — | The debate seat did not produce a usable reply. |
| `fusion.debate.size` | 413 | fusion | `error.fusion.debate.size` | — | The debate seat exceeded the reply limit. |
| `fusion.debate.stopped` | 499 | fusion | `error.fusion.debate.stopped` | — | The debate was stopped. |
| `fusion.debate.values` | 502 | fusion | `error.fusion.debate.values` | — | L1 decision fields must be strings. |
| `fusion.detail.inference` | 502 | fusion | `error.fusion.detail.inference` | — | Evidence request failed |
| `fusion.detail.protocol` | 502 | fusion | `error.fusion.detail.protocol` | — | Evidence response did not match the requested protocol |
| `fusion.discussion.inactive` | 409 | fusion | `error.fusion.discussion.inactive` | — | A debate only runs in Fusion mode. |
| `fusion.discussion.main` | 409 | fusion | `error.fusion.discussion.main` | — | The configured L1 is unavailable for discussion. |
| `fusion.discussion.topic` | 422 | fusion | `error.fusion.discussion.topic` | — | A debate needs a topic. |
| `fusion.discussion.workers` | 409 | fusion | `error.fusion.discussion.workers` | — | No configured L2 is available for discussion. |
| `fusion.drive.aliases` | 409 | fusion | `error.fusion.drive.aliases` | — | This session's storage path aliases another session. |
| `fusion.drive.cleaned` | 404 | fusion | `error.fusion.drive.cleaned` | — | Drive page was cleaned. |
| `fusion.drive.index` | 507 | fusion | `error.fusion.drive.index` | — | Could not initialize the Drive index. |
| `fusion.drive.links` | 403 | fusion | `error.fusion.drive.links` | — | Drive storage links are not allowed. |
| `fusion.drive.map` | 403 | fusion | `error.fusion.drive.map` | — | Project map access is no longer enabled. |
| `fusion.drive.missing_or_integrity` | 422 | fusion | `error.fusion.drive.missing_or_integrity` | — | Drive page is missing or failed its integrity check. |
| `fusion.drive.other` | 403 | fusion | `error.fusion.drive.other` | — | This Drive record belongs to another conversation. |
| `fusion.drive.other_private` | 403 | fusion | `error.fusion.drive.other_private` | — | This Drive record belongs to another conversation and sharing is off. |
| `fusion.drive.page_missing` | 404 | fusion | `error.fusion.drive.page_missing` | — | Unknown Drive page. |
| `fusion.drive.record_missing` | 404 | fusion | `error.fusion.drive.record_missing` | — | Unknown Drive record. |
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
| `fusion.order.acknowledgement` | 409 | fusion | `error.fusion.order.acknowledgement` | — | The acknowledgement does not match the reserved native binding |
| `fusion.order.active_delivery` | 409 | fusion | `error.fusion.order.active_delivery` | — | A task is still in flight. |
| `fusion.order.active_graph` | 409 | fusion | `error.fusion.order.active_graph` | — | Cannot revise a contract graph during an active delivery |
| `fusion.order.adapter` | 409 | fusion | `error.fusion.order.adapter` | — | The adapter could not confirm the existing expert and session |
| `fusion.order.allowance` | 409 | fusion | `error.fusion.order.allowance` | — | Task exceeds the current authorization or execution allowance |
| `fusion.order.approach` | 409 | fusion | `error.fusion.order.approach` | — | Use resume(1, task_id, approach=...) to change the expert's approach |
| `fusion.order.artifact` | 409 | fusion | `error.fusion.order.artifact` | — | A contract artifact is missing or changed. |
| `fusion.order.assembling` | 409 | fusion | `error.fusion.order.assembling` | — | The work-order binding changed while assembling its packet |
| `fusion.order.auto_check` | 403 | fusion | `error.fusion.order.auto_check` | — | WittyCode starts this check itself, on another model, once the task it checks completes; wait for its work-order notification |
| `fusion.order.batch_changed` | 409 | fusion | `error.fusion.order.batch_changed` | — | The enqueue batch no longer owns this task |
| `fusion.order.batch_mismatch` | 409 | fusion | `error.fusion.order.batch_mismatch` | — | This task is not running in the supplied execution batch |
| `fusion.order.binding` | 409 | fusion | `error.fusion.order.binding` | — | The existing expert binding could not be verified |
| `fusion.order.bound` | 409 | fusion | `error.fusion.order.bound` | — | This task already has an execution binding. |
| `fusion.order.budget_held` | 409 | fusion | `error.fusion.order.budget_held` | — | Reconcile this plan before changing its task budget |
| `fusion.order.busy` | 409 | fusion | `error.fusion.order.busy` | — | The native session still owns a different delivery |
| `fusion.order.check_pending` | 409 | fusion | `error.fusion.order.check_pending` | — | A required contract check has not passed. |
| `fusion.order.checkpoint` | 409 | fusion | `error.fusion.order.checkpoint` | — | The paused task checkpoint is not valid for dispatch |
| `fusion.order.checkpoint_missing` | 409 | fusion | `error.fusion.order.checkpoint_missing` | — | The original work-order checkpoint is unavailable |
| `fusion.order.closed` | 409 | fusion | `error.fusion.order.closed` | — | The work-order driver has been closed |
| `fusion.order.complexity` | 400 | fusion | `error.fusion.order.complexity` | — | Task complexity details are invalid. |
| `fusion.order.constraints` | 400 | fusion | `error.fusion.order.constraints` | — | The plan constraints are invalid. |
| `fusion.order.constraints_fields` | 400 | fusion | `error.fusion.order.constraints_fields` | — | constraints may contain only tasks, complexity_detail and user_limits |
| `fusion.order.constraints_size` | 413 | fusion | `error.fusion.order.constraints_size` | — | constraints are too long |
| `fusion.order.context` | 413 | fusion | `error.fusion.order.context` | — | The work-order packet exceeds its initial context limit |
| `fusion.order.contract_changed` | 409 | fusion | `error.fusion.order.contract_changed` | — | An existing contract changed. Obtain new evidence. |
| `fusion.order.contract_check` | 409 | fusion | `error.fusion.order.contract_check` | — | No check is available for a contract producer. |
| `fusion.order.contract_read` | 409 | fusion | `error.fusion.order.contract_read` | — | An existing contract file could not be verified. |
| `fusion.order.contradiction` | 409 | fusion | `error.fusion.order.contradiction` | — | The declared absence contradicts an accepted execution |
| `fusion.order.dependency` | 409 | fusion | `error.fusion.order.dependency` | — | A dependency is not complete. |
| `fusion.order.enqueue_first` | 409 | fusion | `error.fusion.order.enqueue_first` | — | Join this task before sending a push |
| `fusion.order.estimate` | 409 | fusion | `error.fusion.order.estimate` | — | A current task budget estimate is required before push |
| `fusion.order.estimate_state` | 409 | fusion | `error.fusion.order.estimate_state` | — | The task cannot be re-estimated in its current state |
| `fusion.order.estimator` | 500 | fusion | `error.fusion.order.estimator` | — | Budget estimator did not return finite nonnegative resource amounts |
| `fusion.order.expert_changed` | 409 | fusion | `error.fusion.order.expert_changed` | — | An in-flight expert changed during reconciliation |
| `fusion.order.expert_unavailable` | 409 | fusion | `error.fusion.order.expert_unavailable` | — | The prepared expert is not available to this Main session |
| `fusion.order.finding_committed` | 409 | fusion | `error.fusion.order.finding_committed` | — | The Observer finding for this turn has already been committed. |
| `fusion.order.generation` | 409 | fusion | `error.fusion.order.generation` | — | An inactive enqueue generation cannot acquire a new task turn |
| `fusion.order.goal` | 400 | fusion | `error.fusion.order.goal` | — | goal must be nonempty text of at most 32000 characters |
| `fusion.order.graph` | 409 | fusion | `error.fusion.order.graph` | — | No computed dependency graph for this plan; submit a verified plan |
| `fusion.order.graph_stale` | 409 | fusion | `error.fusion.order.graph_stale` | — | The dependency graph is missing or stale. |
| `fusion.order.handoff_committed` | 409 | fusion | `error.fusion.order.handoff_committed` | — | The handoff for this turn has already been committed. |
| `fusion.order.handoff_result` | 400 | fusion | `error.fusion.order.handoff_result` | — | A budget handoff must match its paused result |
| `fusion.order.id` | 400 | fusion | `error.fusion.order.id` | — | An identifier must contain 16 ASCII letters or digits. |
| `fusion.order.identity` | 400 | fusion | `error.fusion.order.identity` | — | Task identity must be an enabled expert's stable id |
| `fusion.order.immutable` | 409 | fusion | `error.fusion.order.immutable` | — | The formal result for this turn has already been committed. |
| `fusion.order.independent` | 409 | fusion | `error.fusion.order.independent` | — | A required check has no independent seat. |
| `fusion.order.initial` | 409 | fusion | `error.fusion.order.initial` | — | Initial estimation requires an enqueued task with no prior turns |
| `fusion.order.invalid_batch` | 409 | fusion | `error.fusion.order.invalid_batch` | — | The enqueue batch is no longer valid or must be reconciled |
| `fusion.order.json` | 400 | fusion | `error.fusion.order.json` | — | Expected finite JSON data |
| `fusion.order.last_mismatch` | 409 | fusion | `error.fusion.order.last_mismatch` | — | last_run_result does not match this task's latest formal result |
| `fusion.order.last_required` | 400 | fusion | `error.fusion.order.last_required` | — | last_run_result is required for a repeat estimate |
| `fusion.order.ledger_io` | 507 | fusion | `error.fusion.order.ledger_io` | — | Failed to persist or read Fusion task state |
| `fusion.order.ledger_path` | 507 | fusion | `error.fusion.order.ledger_path` | — | Fusion ledger path is not a local file |
| `fusion.order.limits_object` | 400 | fusion | `error.fusion.order.limits_object` | — | user_limits requires an object with the user's quote |
| `fusion.order.limits_quote` | 400 | fusion | `error.fusion.order.limits_quote` | — | user_limits requires a verbatim quote from this conversation |
| `fusion.order.limits_source` | 400 | fusion | `error.fusion.order.limits_source` | — | user_limits quote not found in a user message in this conversation |
| `fusion.order.limits_values` | 400 | fusion | `error.fusion.order.limits_values` | — | Specify user_limits as nonnegative steps, seconds, tokens or continuations |
| `fusion.order.lost_run` | 502 | fusion | `error.fusion.order.lost_run` | — | Expert execution was interrupted |
| `fusion.order.main_changed` | 409 | fusion | `error.fusion.order.main_changed` | — | The expert's Main session changed during setup |
| `fusion.order.newrun` | 400 | fusion | `error.fusion.order.newrun` | — | is_newrun must be 0 or 1 |
| `fusion.order.no_candidate` | 409 | fusion | `error.fusion.order.no_candidate` | — | No configured expert is eligible for this work order |
| `fusion.order.no_handle` | 502 | fusion | `error.fusion.order.no_handle` | — | The submitted expert did not expose its execution handle |
| `fusion.order.no_planner` | 409 | fusion | `error.fusion.order.no_planner` | — | Neither the L1 nor the L2 model can be requested directly to draft the plan |
| `fusion.order.no_progress` | 409 | fusion | `error.fusion.order.no_progress` | — | Two handoffs without progress. Decide on a changed approach before resuming. |
| `fusion.order.no_result` | 409 | fusion | `error.fusion.order.no_result` | — | A task ended without a formal result. |
| `fusion.order.no_seat` | 409 | fusion | `error.fusion.order.no_seat` | — | This work order has no frozen seat; create a new plan |
| `fusion.order.not_accepting` | 409 | fusion | `error.fusion.order.not_accepting` | — | This plan cannot accept queued work now |
| `fusion.order.not_joined` | 409 | fusion | `error.fusion.order.not_joined` | — | Task is not joined to its plan |
| `fusion.order.not_queued` | 409 | fusion | `error.fusion.order.not_queued` | — | Only queued tasks may be pushed |
| `fusion.order.not_submitted` | 409 | fusion | `error.fusion.order.not_submitted` | — | The expert session did not submit the work-order prompt |
| `fusion.order.observation` | 400 | fusion | `error.fusion.order.observation` | — | An observation needs a call, path, fingerprint and evidence reference |
| `fusion.order.observations_committed` | 409 | fusion | `error.fusion.order.observations_committed` | — | The observations for this turn have already been committed. |
| `fusion.order.observer` | 400 | fusion | `error.fusion.order.observer` | — | An Observer report requires its pause reason and Drive reference |
| `fusion.order.outcome` | 400 | fusion | `error.fusion.order.outcome` | — | Formal result requires an execution outcome and concrete reason |
| `fusion.order.overlap` | 409 | fusion | `error.fusion.order.overlap` | — | Write paths overlap with a running task. Nothing was sent. Wait for completion before queuing again. |
| `fusion.order.paths` | 409 | fusion | `error.fusion.order.paths` | — | Work-order paths must be contained in the project |
| `fusion.order.paths_changed` | 409 | fusion | `error.fusion.order.paths_changed` | — | The work-order paths changed during preparation |
| `fusion.order.paused` | 409 | fusion | `error.fusion.order.paused` | — | Only a paused task with a valid checkpoint may continue |
| `fusion.order.permission` | 409 | fusion | `error.fusion.order.permission` | — | This task does not match the current authorization. |
| `fusion.order.plan_missing` | 404 | fusion | `error.fusion.order.plan_missing` | — | Plan not found. |
| `fusion.order.preview` | 400 | fusion | `error.fusion.order.preview` | — | preview must be a boolean |
| `fusion.order.queue_state` | 409 | fusion | `error.fusion.order.queue_state` | — | The current task state does not permit queuing. |
| `fusion.order.receipt` | 502 | fusion | `error.fusion.order.receipt` | — | The expert ended without an authoritative start receipt |
| `fusion.order.reconcile` | 409 | fusion | `error.fusion.order.reconcile` | — | This plan must be reconciled and writable before dispatch |
| `fusion.order.reservation` | 409 | fusion | `error.fusion.order.reservation` | — | The reserved enqueue batch is no longer available |
| `fusion.order.result_fields` | 400 | fusion | `error.fusion.order.result_fields` | — | Formal result has unsupported fields |
| `fusion.order.result_list` | 400 | fusion | `error.fusion.order.result_list` | — | A formal result field requires a list of strings. |
| `fusion.order.result_size` | 413 | fusion | `error.fusion.order.result_size` | — | Formal result is too large; retain large evidence by reference |
| `fusion.order.resume_approach` | 400 | fusion | `error.fusion.order.resume_approach` | — | Describe the changed approach before continuing an Observer pause |
| `fusion.order.resume_state` | 409 | fusion | `error.fusion.order.resume_state` | — | Resume requires a paused execution with a formal result |
| `fusion.order.resume_type` | 400 | fusion | `error.fusion.order.resume_type` | — | typeid must be 0 for a plan or 1 for a task |
| `fusion.order.review` | 400 | fusion | `error.fusion.order.review` | — | A check's review needs a passed or failed status and a result |
| `fusion.order.running` | 409 | fusion | `error.fusion.order.running` | — | The requested turn is still running. Wait for its work-order notification. |
| `fusion.order.seat_unavailable` | 409 | fusion | `error.fusion.order.seat_unavailable` | — | The frozen work-order model or reasoning level is no longer available |
| `fusion.order.stopped` | 499 | fusion | `error.fusion.order.stopped` | — | The Main turn that requested this dispatch was stopped |
| `fusion.order.takeover` | 409 | fusion | `error.fusion.order.takeover` | — | Only a planning or active plan can be taken over |
| `fusion.order.takeover_required` | 409 | fusion | `error.fusion.order.takeover_required` | — | Take over the plan before joining in another user turn |
| `fusion.order.task_missing` | 404 | fusion | `error.fusion.order.task_missing` | — | Task not found. |
| `fusion.order.tasks` | 400 | fusion | `error.fusion.order.tasks` | — | Submit explicit tasks |
| `fusion.order.ticket` | 409 | fusion | `error.fusion.order.ticket` | — | Dispatch ticket no longer exists |
| `fusion.order.turn` | 400 | fusion | `error.fusion.order.turn` | — | run_turn must be a nonnegative integer |
| `fusion.order.turn_missing` | 404 | fusion | `error.fusion.order.turn_missing` | — | Turn not found. Check the task and turn in the work-order notification. |
| `fusion.order.uncommitted` | 409 | fusion | `error.fusion.order.uncommitted` | — | This batch has no committed execution turn |
| `fusion.order.unconfirmed` | 409 | fusion | `error.fusion.order.unconfirmed` | — | An in-flight expert is unconfirmed; new dispatch remains paused |
| `fusion.order.undelivered` | 409 | fusion | `error.fusion.order.undelivered` | — | A dependency has not delivered for this graph version. |
| `fusion.order.usage` | 400 | fusion | `error.fusion.order.usage` | — | Formal result usage must have nonnegative integer amounts |
| `fusion.order.user_limit` | 429 | fusion | `error.fusion.order.user_limit` | — | The user-specified limit is exhausted or usage cannot be confirmed. Review the limit before continuing. |
| `fusion.order.wrapup` | 400 | fusion | `error.fusion.order.wrapup` | — | Wrapup usage must have nonnegative integer amounts |
| `fusion.order.writable` | 409 | fusion | `error.fusion.order.writable` | — | Plan is not writable in this user turn; reconcile or resume it first |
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
| `goal.busy` | 409 | goal | `error.goal.busy` | — | Wait until the session is ready and the current turn has finished before setting a goal. |
| `goal.changed` | 409 | goal | `error.goal.changed` | — | The session, pending plan or mode changed. The goal was not sent. |
| `goal.closed` | 409 | goal | `error.goal.closed` | — | The session closed. The goal was not started. |
| `goal.exhausted` | 409 | goal | `error.goal.exhausted` | — | The saved goal has no rounds left. Check the results and explicitly start a new batch with /goal. |
| `goal.missing` | 404 | goal | `error.goal.missing` | — | No saved goal to resume. Set one with /goal followed by a goal. |
| `goal.offline` | 408 | goal | `error.goal.offline` | — | The session did not connect in time. The goal was not sent. |
| `goal.plan` | 409 | goal | `error.goal.plan` | — | Plan mode only makes plans. Use /plan to switch back to Auto before starting a goal. |
| `goal.preparing` | 409 | goal | `error.goal.preparing` | — | The goal is being prepared and was not started twice. |
| `goal.queued` | 409 | goal | `error.goal.queued` | — | Wait for queued messages to be sent before setting a goal. |
| `goal.receipt` | 409 | goal | `error.goal.receipt` | — | The previous delivery is uncertain. Check the transcript before explicitly setting a new goal. |
| `goal.storage` | 507 | goal | `error.goal.storage` | — | Failed to save the session. Check storage and permissions. |
| `goal.usage` | 400 | goal | `error.goal.usage` | — | Use /goal followed by a goal, for example /goal Make all tests pass. |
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
| `harness.binding.archive` | 409 | harness | `error.harness.binding.archive` | — | The saved expert context is missing or belongs to another conversation. |
| `harness.checkpoint.changed` | 409 | harness | `error.harness.checkpoint.changed` | — | The work order checkpoint changed. Cannot resume. |
| `harness.checkpoint.closed` | 409 | harness | `error.harness.checkpoint.closed` | — | The replacement session closed. The switch was not committed. |
| `harness.checkpoint.unsettled` | 409 | harness | `error.harness.checkpoint.unsettled` | — | The work order checkpoint has unsettled actions. Cannot resume. |
| `harness.checkpoint.write_failed` | 507 | harness | `error.harness.checkpoint.write_failed` | — | Could not save the session. Check disk space and permissions. Further requests and writes are paused. |
| `harness.context.full` | 413 | harness | `error.harness.context.full` | model, need, window | The next request needs about {need}, beyond the context of {model} ({window}). It was not sent. History was kept. Shorten the message or choose a larger context window. |
| `harness.context.refused` | 413 | harness | `error.harness.context.refused` | model, need, window | The server rejected the context as too long. The next request needs about {need}, beyond the context of {model} ({window}). It was not sent. History was kept. Shorten the message or choose a larger context window. |
| `harness.loop.internal` | 500 | harness | `error.harness.loop.internal` | — | Loop control internal error |
| `harness.model.guarded` | 503 | harness | `error.harness.model.guarded` | — | The controlled model is unavailable. No substitute was selected. |
| `harness.model.transport` | 400 | harness | `error.harness.model.transport` | — | The selected backend cannot use the Plan transport. No request was sent. |
| `harness.output.count` | 507 | harness | `error.harness.output.count` | limit | The tool finished but this session reached its limit of {limit} retained outputs. Paused without deleting earlier results. Continue in a new session. |
| `harness.output.disk` | 507 | harness | `error.harness.output.disk` | — | The tool finished but there was not enough disk space to save the full output. Paused. Free up space before continuing. |
| `harness.output.permission` | 403 | harness | `error.harness.output.permission` | — | The tool finished but access to the output store was denied. Paused. Check write permissions and whether another program is holding the file open. |
| `harness.output.quota` | 507 | harness | `error.harness.output.quota` | limit | The tool finished but saving the result would exceed this session's output quota of {limit} MiB. Paused without deleting earlier results. Request less output or start a new session. |
| `harness.output.size` | 413 | harness | `error.harness.output.size` | limit | The tool finished but exceeded the limit of {limit} MiB per output. Paused without saving the full result. Request a smaller range. |
| `harness.output.storage` | 507 | harness | `error.harness.output.storage` | — | The tool finished but its full output could not be saved. Paused to preserve evidence. Check the result before repeating the action. |
| `harness.output.verify` | 507 | harness | `error.harness.output.verify` | failure | The tool finished but output verification failed. Paused to preserve evidence. {failure} |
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
| `harness.stream.delivery` | 502 | harness | `error.harness.stream.delivery` | — | Could not decode the response. Your message may have arrived. It was not sent again. |
| `harness.stream.echo` | 502 | harness | `error.harness.stream.echo` | — | The response contained a request credential. Reception stopped. |
| `harness.stream.idle` | 504 | harness | `error.harness.stream.idle` | — | The model stopped responding. The request may still be in progress and was not resent. |
| `harness.stream.interrupted` | 502 | harness | `error.harness.stream.interrupted` | — | The response stream ended before completion. The request was not resent. |
| `harness.stream.items` | 502 | harness | `error.harness.stream.items` | — | The server opened too many output items. Reception stopped. |
| `harness.stream.length` | 502 | harness | `error.harness.stream.length` | — | Invalid Bedrock stream frame length. |
| `harness.summary.blank` | 400 | harness | `error.harness.summary.blank` | — | There is no conversation text to summarize. |
| `harness.summary.empty` | 502 | harness | `error.harness.summary.empty` | — | The summary came back empty. |
| `harness.summary.failed` | 502 | harness | `error.harness.summary.failed` | — | Summarization paused. History and evidence were kept. Retry or use a larger context window. |
| `harness.summary.handoff` | 413 | harness | `error.harness.summary.handoff` | — | The handoff summary could not fit the target window or cover history. The original model and history were kept. |
| `harness.summary.large` | 413 | harness | `error.harness.summary.large` | — | The summary request exceeds the model context budget. Nothing was sent. |
| `harness.summary.not_ready` | 409 | harness | `error.harness.summary.not_ready` | — | The session is not ready. The model was not switched. |
| `harness.summary.pending` | 409 | harness | `error.harness.summary.pending` | — | There is an unfinished tool call in the conversation. |
| `harness.summary.previous` | 413 | harness | `error.harness.summary.previous` | — | The previous summary and instructions leave no room for more evidence. Use a larger context window. |
| `harness.summary.truncated` | 502 | harness | `error.harness.summary.truncated` | — | The summary was cut short. |
| `harness.summary.unfinished` | 502 | harness | `error.harness.summary.unfinished` | — | The summary ended without a terminal response. |
| `harness.thinking.effort` | 400 | harness | `error.harness.thinking.effort` | effort | The model does not support {effort} reasoning. Choose low, medium, high or max. |
| `harness.thinking.required` | 400 | harness | `error.harness.thinking.required` | — | This model requires thinking. Choose low reasoning effort or another model. |
| `import.claude.missing` | 404 | import | `error.import.claude.missing` | — | The Claude Code conversation file was not found. Its retention period may have expired. |
| `import.claude.read` | 507 | import | `error.import.claude.read` | — | Could not read the Claude Code conversation file. |
| `import.codex.compression` | 422 | import | `error.import.codex.compression` | — | Could not decompress this Codex conversation. Its data may be incomplete or use an unsupported format. |
| `import.codex.missing` | 404 | import | `error.import.codex.missing` | — | The Codex conversation file was archived, compressed or deleted. Refresh the list. |
| `import.codex.read` | 507 | import | `error.import.codex.read` | — | Could not read the Codex conversation file. |
| `import.devin.database` | 404 | import | `error.import.devin.database` | — | The Devin conversation database was not found. |
| `import.devin.locked` | 423 | import | `error.import.devin.locked` | — | The Devin conversation database is busy. Try again later or close Devin before importing. |
| `import.devin.missing` | 404 | import | `error.import.devin.missing` | — | This conversation is no longer in Devin. It may have been deleted. |
| `import.devin.read` | 507 | import | `error.import.devin.read` | — | Could not read the Devin conversation database. |
| `import.devin.schema` | 422 | import | `error.import.devin.schema` | — | The Devin conversation database has an unrecognized schema. |
| `import.factory.missing` | 404 | import | `error.import.factory.missing` | — | The Droid conversation file was not found. It may have been deleted. |
| `import.factory.read` | 507 | import | `error.import.factory.read` | — | Could not read the Droid conversation file. |
| `import.memory.busy` | 423 | import | `error.import.memory.busy` | — | Another process is writing to memory. Try again later. |
| `import.memory.duplicate` | 409 | import | `error.import.memory.duplicate` | — | This matches another note in this import. |
| `import.memory.exists` | 409 | import | `error.import.memory.exists` | — | An identical memory already exists. |
| `import.memory.gone` | 404 | import | `error.import.memory.gone` | — | The source changed. This note was not found. |
| `import.session.exists` | 409 | import | `error.import.session.exists` | — | This conversation has already been imported. The existing record was kept. |
| `import.session.gone` | 404 | import | `error.import.session.gone` | — | The source changed. This conversation was not found. |
| `import.session.project` | 422 | import | `error.import.session.project` | — | No project was found for this conversation. It would not appear in the sidebar. |
| `import.session.save` | 507 | import | `error.import.session.save` | — | Could not save the local WittyHarness conversation archive. Try again later. |
| `import.session.unavailable` | 503 | import | `error.import.session.unavailable` | — | WittyHarness is not included in this build. Imported conversations cannot be saved. |
| `import.zstd.bit` | 422 | import | `error.import.zstd.bit` | — | Invalid Zstandard stream: a frame with a reserved bit set. |
| `import.zstd.block` | 422 | import | `error.import.zstd.block` | — | Invalid Zstandard stream: a block too large. |
| `import.zstd.dictionary` | 422 | import | `error.import.zstd.dictionary` | — | Invalid Zstandard stream: a frame that needs a dictionary. |
| `import.zstd.end` | 422 | import | `error.import.zstd.end` | — | Invalid Zstandard stream: a bit stream without its end mark. |
| `import.zstd.format` | 422 | import | `error.import.zstd.format` | — | Invalid Zstandard stream: not zstd data. |
| `import.zstd.frame` | 422 | import | `error.import.zstd.frame` | — | Invalid Zstandard stream: the data ends in the middle of a frame. |
| `import.zstd.fse` | 422 | import | `error.import.zstd.fse` | — | Invalid Zstandard stream: a damaged FSE table. |
| `import.zstd.fse_size` | 422 | import | `error.import.zstd.fse_size` | — | Invalid Zstandard stream: an FSE table too large. |
| `import.zstd.huffman_end` | 422 | import | `error.import.zstd.huffman_end` | — | Invalid Zstandard stream: a Huffman stream without its end mark. |
| `import.zstd.huffman_stream` | 422 | import | `error.import.zstd.huffman_stream` | — | Invalid Zstandard stream: a damaged Huffman stream. |
| `import.zstd.literal_size` | 422 | import | `error.import.zstd.literal_size` | — | Invalid Zstandard stream: literals past the end of the block. |
| `import.zstd.literals` | 422 | import | `error.import.zstd.literals` | — | Invalid Zstandard stream: damaged literals. |
| `import.zstd.match` | 422 | import | `error.import.zstd.match` | — | Invalid Zstandard stream: a match before the start of the data. |
| `import.zstd.sequence` | 422 | import | `error.import.zstd.sequence` | — | Invalid Zstandard stream: a damaged sequence. |
| `import.zstd.sequence_size` | 422 | import | `error.import.zstd.sequence_size` | — | Invalid Zstandard stream: a sequence past the end of the literals. |
| `import.zstd.sequences` | 422 | import | `error.import.zstd.sequences` | — | Invalid Zstandard stream: a block without its sequences. |
| `import.zstd.stream` | 422 | import | `error.import.zstd.stream` | — | Invalid Zstandard stream: a damaged sequence stream. |
| `import.zstd.table` | 422 | import | `error.import.zstd.table` | — | Invalid Zstandard stream: a damaged sequence table. |
| `import.zstd.table_missing` | 422 | import | `error.import.zstd.table_missing` | — | Invalid Zstandard stream: sequences that reuse a table there is none of. |
| `import.zstd.tree` | 422 | import | `error.import.zstd.tree` | — | Invalid Zstandard stream: a damaged Huffman tree. |
| `import.zstd.tree_depth` | 422 | import | `error.import.zstd.tree_depth` | — | Invalid Zstandard stream: a Huffman tree too deep. |
| `import.zstd.tree_missing` | 422 | import | `error.import.zstd.tree_missing` | — | Invalid Zstandard stream: literals that reuse a Huffman tree there is none of. |
| `import.zstd.tree_size` | 422 | import | `error.import.zstd.tree_size` | — | Invalid Zstandard stream: a Huffman tree past the end of the block. |
| `import.zstd.type` | 422 | import | `error.import.zstd.type` | — | Invalid Zstandard stream: a reserved block type. |
| `import.zstd.window` | 422 | import | `error.import.zstd.window` | — | Invalid Zstandard stream: a frame with a window too large. |
| `input.attachments.changed` | 409 | input | `error.input.attachments.changed` | — | The selected attachments changed. Confirm them again before sending. |
| `input.attachments.closed` | 409 | input | `error.input.attachments.closed` | — | The session closed or changed. No attachments were added. |
| `input.attachments.harness_pdf` | 422 | input | `error.input.attachments.harness_pdf` | name | WittyHarness could not extract text from “{name}”. Send images or a text file instead. |
| `input.attachments.images` | 400 | input | `error.input.attachments.images` | model | The model “{model}” does not accept images. Remove them or choose a model with image support. |
| `input.attachments.invalid` | 400 | input | `error.input.attachments.invalid` | — | Invalid attachment list. |
| `input.attachments.limit` | 413 | input | `error.input.attachments.limit` | count, limit, mb, size | A message can have at most {limit} attachments and {mb} MB. This one has {count} attachments and {size}. Split it into several messages. |
| `input.attachments.pdf` | 422 | input | `error.input.attachments.pdf` | name | No text was extracted from “{name}”. Send images or a text file instead. |
| `input.attachments.stale` | 409 | input | `error.input.attachments.stale` | — | The session or selected attachments changed. Confirm again before sending. |
| `input.carry.ambiguous` | 409 | input | `error.input.carry.ambiguous` | — | The selected attachment ID is ambiguous. Select the file again. |
| `input.carry.blank` | 422 | input | `error.input.carry.blank` | — | This file contains only whitespace. There is no text to transfer. |
| `input.carry.confirm_both` | 409 | input | `error.input.carry.confirm_both` | count, extra, files, limit, mb, size | This message has {files} more files and {extra} more data than usual ({count} attachments, {size}; usually at most {limit} and {mb} MB). Confirm the transfer in the list. |
| `input.carry.confirm_files` | 409 | input | `error.input.carry.confirm_files` | count, files, limit, mb, size | This message has {files} more files than usual ({count} attachments, {size}; usually at most {limit} and {mb} MB). Confirm the transfer in the list. |
| `input.carry.confirm_size` | 409 | input | `error.input.carry.confirm_size` | count, extra, limit, mb, size | This message has {extra} more data than usual ({count} attachments, {size}; usually at most {limit} and {mb} MB). Confirm the transfer in the list. |
| `input.carry.image` | 400 | input | `error.input.carry.image` | model | “{model}” does not support image input. |
| `input.carry.image_missing` | 422 | input | `error.input.carry.image_missing` | — | The saved session did not retain this image. |
| `input.carry.missing` | 404 | input | `error.input.carry.missing` | — | The selected attachment was not found. The conversation may have changed. Select it again. |
| `input.carry.no_mode` | 409 | input | `error.input.carry.no_mode` | name | No transfer method is available for “{name}”. |
| `input.carry.pdf_missing` | 422 | input | `error.input.carry.pdf_missing` | — | Neither the PDF nor extracted text was retained. |
| `input.carry.scan` | 422 | input | `error.input.carry.scan` | — | Only extracted PDF text can be transferred. No text was extracted from this PDF. |
| `input.carry.text_missing` | 422 | input | `error.input.carry.text_missing` | — | The text of this attachment was not retained. |
| `input.carry.unavailable` | 409 | input | `error.input.carry.unavailable` | failure, name | Cannot transfer “{name}”: {failure} |
| `input.confirmation` | 400 | input | `error.input.confirmation` | — | Invalid confirmation flag. |
| `input.delivery.changed` | 409 | input | `error.input.delivery.changed` | — | The session or pending message changed. The message was not sent. |
| `input.delivery.empty` | 400 | input | `error.input.delivery.empty` | — | There is nothing to send. |
| `input.delivery.not_ready` | 409 | input | `error.input.delivery.not_ready` | — | Cannot send now. The session is not ready. |
| `input.delivery.speed` | 409 | input | `error.input.delivery.speed` | — | The session or speed selection changed. The message was not sent. |
| `input.delivery.switching` | 409 | input | `error.input.delivery.switching` | — | The model is changing. Send the message later. |
| `input.delivery.unknown` | 502 | input | `error.input.delivery.unknown` | — | Message delivery is uncertain. Check the transcript. There was no automatic retry. |
| `input.goal.receipt` | 507 | input | `error.input.goal.receipt` | — | The goal message was submitted but the receipt could not be saved. Check the transcript and do not resend. |
| `input.goal.unknown` | 502 | input | `error.input.goal.unknown` | — | Goal message delivery is uncertain. Check the transcript. There was no automatic retry. |
| `input.plan.pending` | 409 | input | `error.input.plan.pending` | — | A plan is awaiting confirmation. Return to Plan to approve or revise it. Changing modes or replying normally does not approve the plan. |
| `input.preparation.busy` | 409 | input | `error.input.preparation.busy` | — | The session is preparing another message. Try again later. |
| `input.queue.edit` | 400 | input | `error.input.queue.edit` | — | Invalid queued message or content. |
| `input.queue.empty` | 400 | input | `error.input.queue.empty` | — | A message cannot be empty. Choose Cancel to discard it. |
| `input.queue.id` | 400 | input | `error.input.queue.id` | — | Invalid queued message ID. |
| `input.queue.not_ready` | 409 | input | `error.input.queue.not_ready` | — | The session is not ready. |
| `input.queue.switch` | 409 | input | `error.input.queue.switch` | — | Complete the model switch first. The queued message was returned to the composer. |
| `input.queue.unknown` | 502 | input | `error.input.queue.unknown` | — | Queued message delivery is uncertain. Check the transcript. There was no automatic retry. |
| `input.route` | 400 | input | `error.input.route` | — | Invalid sending method. |
| `input.steer.changed` | 409 | input | `error.input.steer.changed` | — | The session binding changed. The steering message was not accepted or retried. |
| `input.steer.rebound` | 409 | input | `error.input.steer.rebound` | — | The binding changed. Check the original turn's steering record. There was no automatic retry. |
| `input.steer.unknown` | 502 | input | `error.input.steer.unknown` | — | Steering delivery is uncertain. Check the transcript. There was no automatic retry. |
| `input.text` | 400 | input | `error.input.text` | — | Invalid message text. |
| `input.title.changed` | 409 | input | `error.input.title.changed` | — | The session changed. The first message was not sent. |
| `input.title.failed` | 502 | input | `error.input.title.failed` | attempts | Automatic naming failed after {attempts} attempts. The first message was not sent. |
| `input.title.provider` | 502 | input | `error.input.title.provider` | attempts, failure | Automatic naming failed after {attempts} attempts. The first message was not sent. {failure} |
| `input.title.running` | 409 | input | `error.input.title.running` | — | The session title is being generated. The first message has not been sent. |
| `input.withdraw.id` | 400 | input | `error.input.withdraw.id` | — | Invalid ID for the message to withdraw. |
| `mcp.cache` | 422 | mcp | `error.mcp.cache` | — | The cached MCP tool list is invalid. |
| `mcp.closed` | 503 | mcp | `error.mcp.closed` | — | The MCP connection is closed. |
| `mcp.contract` | 502 | mcp | `error.mcp.contract` | — | The MCP server returned an invalid tool list. |
| `mcp.disconnected` | 503 | mcp | `error.mcp.disconnected` | — | The MCP server disconnected. |
| `mcp.pagination` | 502 | mcp | `error.mcp.pagination` | — | The MCP tool list could not be fully loaded. |
| `mcp.rpc` | 502 | mcp | `error.mcp.rpc` | — | The MCP server returned an error. |
| `mcp.start` | 503 | mcp | `error.mcp.start` | — | Could not start the MCP server. Check the command and environment. |
| `mcp.start_denied` | 403 | mcp | `error.mcp.start_denied` | — | MCP connection failed: permission denied to run the program or access its working folder. |
| `mcp.start_exited` | 503 | mcp | `error.mcp.start_exited` | — | The MCP server exited during initialization or tool discovery. Check its dependencies and environment. |
| `mcp.start_missing` | 404 | mcp | `error.mcp.start_missing` | — | MCP connection failed: program not found. Install its dependencies or enter the full executable path. |
| `mcp.timeout` | 408 | mcp | `error.mcp.timeout` | — | Timed out waiting for the MCP server to start. |
| `media.file.action` | 400 | media | `error.media.file.action` | — | Invalid file opening method. |
| `media.file.binary` | 422 | media | `error.media.file.binary` | — | This is not a text file. Open it in the default app. |
| `media.file.folder` | 400 | media | `error.media.file.folder` | — | This is a folder, not a file. Show it in its parent folder instead. |
| `media.file.missing` | 404 | media | `error.media.file.missing` | path, project | Could not find “{path}” in project folder {project}. |
| `media.file.network` | 403 | media | `error.media.file.network` | — | Network and device paths cannot be opened here. Use File Explorer instead. |
| `media.file.read` | 422 | media | `error.media.file.read` | — | Cannot read this file. |
| `media.file.render` | 422 | media | `error.media.file.render` | — | This file cannot be rendered in the side panel. |
| `media.file.required` | 400 | media | `error.media.file.required` | — | No file specified. |
| `media.file.size` | 413 | media | `error.media.file.size` | size | This {size} MB file is too large for the side panel. Open it in the default app. |
| `media.image.expanded` | 413 | media | `error.media.image.expanded` | — | This image is too large after decompression. Open it in the default app. |
| `media.image.pixels` | 413 | media | `error.media.image.pixels` | — | This image has too many pixels for the side panel. Open it in the default app. |
| `media.image.read` | 422 | media | `error.media.image.read` | — | Cannot preview this image in the side panel. Open it in the default app. |
| `media.image.unsupported` | 422 | media | `error.media.image.unsupported` | suffix | Cannot preview {suffix} images in the side panel. Open in the default app. |
| `media.inline.container` | 422 | media | `error.media.inline.container` | — | This local video container is not supported for inline preview. |
| `media.inline.corrupt` | 422 | media | `error.media.inline.corrupt` | — | The image format does not match or the file is damaged. Inline preview is unavailable. |
| `media.inline.format` | 400 | media | `error.media.inline.format` | — | Unsupported inline media format. |
| `media.inline.gif` | 422 | media | `error.media.inline.gif` | — | Cannot read the GIF's first frame for inline preview. |
| `media.inline.image` | 422 | media | `error.media.inline.image` | — | Cannot read this image in the session's project. |
| `media.inline.limit` | 413 | media | `error.media.inline.limit` | limit | Files over {limit} MiB cannot be previewed inline. |
| `media.inline.missing` | 404 | media | `error.media.inline.missing` | — | This media file was not found in the session's project. |
| `media.inline.path` | 400 | media | `error.media.inline.path` | — | Inline media must be a regular local file in the project, not an absolute path, link or network location. |
| `media.inline.pixels` | 413 | media | `error.media.inline.pixels` | — | This image has too many pixels for inline preview. |
| `media.inline.read` | 422 | media | `error.media.inline.read` | — | Cannot read this media file in the session's project. |
| `media.inline.size` | 413 | media | `error.media.inline.size` | — | This image is too large for inline preview. |
| `media.inline.video` | 422 | media | `error.media.inline.video` | — | Cannot read this video in the session's project. |
| `media.office.excel` | 422 | media | `error.media.office.excel` | — | Invalid Excel workbook. Open it in the default app. |
| `media.office.invalid` | 422 | media | `error.media.office.invalid` | — | This Office document is invalid, damaged or encrypted. Open it in the default app. |
| `media.office.legacy` | 422 | media | `error.media.office.legacy` | suffix, target | Legacy Office files ({suffix}) cannot be previewed. Open in the default app or save as {target}. |
| `media.office.size` | 413 | media | `error.media.office.size` | — | This Office document expands to too much data or too many files. Open it in the default app. |
| `media.pdf.arguments` | 400 | media | `error.media.pdf.arguments` | — | Invalid page number or width. |
| `media.pdf.dimensions` | 422 | media | `error.media.pdf.dimensions` | — | Cannot read PDF page dimensions. |
| `media.pdf.invalid` | 422 | media | `error.media.pdf.invalid` | — | This file is not a valid PDF or cannot be opened in the side panel. |
| `media.pdf.page` | 400 | media | `error.media.pdf.page` | — | Invalid page number. |
| `media.pdf.page_size` | 422 | media | `error.media.pdf.page_size` | — | This page has invalid dimensions and cannot be rendered. |
| `media.pdf.pages` | 422 | media | `error.media.pdf.pages` | — | The PDF has no previewable pages or too many pages. |
| `media.pdf.password` | 403 | media | `error.media.pdf.password` | — | This PDF is password protected. Open it in the default app. |
| `media.pdf.range` | 400 | media | `error.media.pdf.range` | count, page | The PDF has {count} pages. Page {page} does not exist. |
| `media.pdf.read` | 422 | media | `error.media.pdf.read` | — | Cannot read this PDF. |
| `media.pdf.render` | 422 | media | `error.media.pdf.render` | — | Cannot render this page. |
| `media.pdf.size` | 413 | media | `error.media.pdf.size` | — | This PDF is too large for the side panel. Open it in the default app. |
| `media.session.required` | 400 | media | `error.media.session.required` | — | Specify the session that owns this media. |
| `media.sound.encoding` | 422 | media | `error.media.sound.encoding` | — | Select an MP3 or a mono or stereo 8/16-bit PCM WAV file. |
| `media.sound.incomplete` | 422 | media | `error.media.sound.incomplete` | — | Incomplete sound file. Select another WAV or MP3 file. |
| `media.sound.invalid` | 422 | media | `error.media.sound.invalid` | — | Invalid sound file. Select another WAV or MP3 file. |
| `media.sound.kind` | 400 | media | `error.media.sound.kind` | — | Unknown notification sound. |
| `media.sound.local` | 400 | media | `error.media.sound.local` | — | Choose a local WAV or MP3 file, not a network path. |
| `media.sound.play` | 422 | media | `error.media.sound.play` | — | Cannot play this sound. Check the sound path. |
| `media.sound.read` | 422 | media | `error.media.sound.read` | — | Cannot read this sound. Select another WAV or MP3 file. |
| `media.sound.size` | 400 | media | `error.media.sound.size` | — | Choose a valid WAV or MP3 file up to 10 MB. |
| `media.svg.encoding` | 422 | media | `error.media.svg.encoding` | — | This SVG is not valid UTF-8 XML. Inline preview is unavailable. |
| `media.svg.invalid` | 422 | media | `error.media.svg.invalid` | — | This SVG is damaged, invalid or contains unsupported content. Inline preview is unavailable. |
| `media.svg.limit` | 413 | media | `error.media.svg.limit` | — | This SVG exceeds the inline preview resource limit. |
| `media.svg.pixels` | 422 | media | `error.media.svg.pixels` | — | Invalid SVG dimensions or too many pixels for inline preview. |
| `media.video.action` | 400 | media | `error.media.video.action` | — | Invalid video action. |
| `media.video.closed` | 409 | media | `error.media.video.closed` | — | The video preview has closed. |
| `media.video.decode` | 422 | media | `error.media.video.decode` | — | Cannot decode this video. Open it in the default app. |
| `media.video.format` | 422 | media | `error.media.video.format` | — | This video format cannot be previewed in the side panel. Open it in the default app. |
| `media.video.local` | 422 | media | `error.media.video.local` | — | This file cannot be previewed as a local video. |
| `media.video.player` | 409 | media | `error.media.video.player` | — | The desktop player handles video playback controls. |
| `media.video.position` | 400 | media | `error.media.video.position` | — | Invalid video position. |
| `media.video.preview` | 422 | media | `error.media.video.preview` | — | This video cannot be previewed in the side panel. |
| `media.video.read` | 422 | media | `error.media.video.read` | — | Cannot read this video. |
| `media.video.required` | 400 | media | `error.media.video.required` | — | No video preview specified. |
| `media.video.type` | 400 | media | `error.media.video.type` | — | Invalid video preview type. |
| `media.video.volume` | 400 | media | `error.media.video.volume` | — | Invalid video volume. |
| `media.video.width` | 400 | media | `error.media.video.width` | — | Invalid video preview width. |
| `memory.bad_kind` | 400 | memory | `error.memory.bad_kind` | — | Invalid note type. |
| `memory.bad_request` | 400 | memory | `error.memory.bad_request` | — | The review is invalid. No notes were changed. |
| `memory.bad_scope` | 400 | memory | `error.memory.bad_scope` | — | Invalid scope. Project notes require a project. |
| `memory.busy` | 423 | memory | `error.memory.busy` | — | Another program is writing to memory. Try again shortly. |
| `memory.changed` | 409 | memory | `error.memory.changed` | — | The note has changed since it was imported. |
| `memory.duplicate` | 409 | memory | `error.memory.duplicate` | — | A similar note already exists. |
| `memory.empty` | 400 | memory | `error.memory.empty` | — | Both the title and the note text are required. |
| `memory.limit` | 429 | memory | `error.memory.limit` | limit | This scope already has {limit} notes. Forget some before adding more. |
| `memory.not_found` | 404 | memory | `error.memory.not_found` | — | The note or change could not be found. |
| `memory.rate` | 429 | memory | `error.memory.rate` | — | Too many changes in this conversation. Try again later. |
| `memory.secret` | 403 | memory | `error.memory.secret` | — | This looks like a key or password and cannot be saved in memory. |
| `memory.text_long` | 413 | memory | `error.memory.text_long` | limit | The note is too long. Use up to {limit} characters. |
| `memory.title_long` | 413 | memory | `error.memory.title_long` | limit | The title is too long. Use up to {limit} characters. |
| `plugin.auth.account` | 422 | plugin | `error.plugin.auth.account` | — | The account configuration is damaged. It was not overwritten. |
| `plugin.auth.bearer` | 502 | plugin | `error.plugin.auth.bearer` | — | The service did not return valid Bearer authorization. Check the OAuth client configuration. |
| `plugin.auth.cancelled` | 499 | plugin | `error.plugin.auth.cancelled` | — | Authorization was cancelled. |
| `plugin.auth.client` | 400 | plugin | `error.plugin.auth.client` | — | Invalid client ID. |
| `plugin.auth.client_damaged` | 422 | plugin | `error.plugin.auth.client_damaged` | — | The connector client configuration is damaged. It was not overwritten. |
| `plugin.auth.config` | 422 | plugin | `error.plugin.auth.config` | — | Could not read the plugin account configuration. The original file was not overwritten. |
| `plugin.auth.config_damaged` | 422 | plugin | `error.plugin.auth.config_damaged` | — | The connector configuration is damaged. It was not overwritten. |
| `plugin.auth.connector` | 400 | plugin | `error.plugin.auth.connector` | — | Invalid connector configuration. |
| `plugin.auth.damaged` | 422 | plugin | `error.plugin.auth.damaged` | — | The credentials are damaged. Authorize the account again. |
| `plugin.auth.denied` | 403 | plugin | `error.plugin.auth.denied` | — | Account authorization was denied. |
| `plugin.auth.device_expired` | 401 | plugin | `error.plugin.auth.device_expired` | — | Device authorization expired. Try again. |
| `plugin.auth.device_failed` | 502 | plugin | `error.plugin.auth.device_failed` | — | GitHub device authorization failed. Try again. |
| `plugin.auth.device_invalid` | 502 | plugin | `error.plugin.auth.device_invalid` | — | GitHub returned invalid device authorization data. |
| `plugin.auth.device_missing` | 502 | plugin | `error.plugin.auth.device_missing` | — | GitHub did not return valid device authorization data. |
| `plugin.auth.editing` | 409 | plugin | `error.plugin.auth.editing` | — | Cancel the pending authorization before editing client settings. |
| `plugin.auth.expired` | 401 | plugin | `error.plugin.auth.expired` | — | Account authorization expired. Reconnect the account. |
| `plugin.auth.identity` | 401 | plugin | `error.plugin.auth.identity` | — | The app identity for this account is unavailable. Reconnect the account. |
| `plugin.auth.incomplete` | 403 | plugin | `error.plugin.auth.incomplete` | — | Account authorization was not completed or was denied. |
| `plugin.auth.invalid` | 502 | plugin | `error.plugin.auth.invalid` | — | The authorization credentials or expiry returned by the service are invalid. |
| `plugin.auth.missing` | 404 | plugin | `error.plugin.auth.missing` | — | Built-in connector not found. |
| `plugin.auth.pending` | 409 | plugin | `error.plugin.auth.pending` | — | This connector is waiting for browser authorization. |
| `plugin.auth.port` | 400 | plugin | `error.plugin.auth.port` | — | Use a port between 1024 and 65535 and a boolean for the enabled state. |
| `plugin.auth.port_busy` | 423 | plugin | `error.plugin.auth.port_busy` | — | The callback port is unavailable. Change it or close the program using it. |
| `plugin.auth.protection` | 507 | plugin | `error.plugin.auth.protection` | — | Windows DPAPI could not read or protect the credentials. Reauthorize as the original Windows user. |
| `plugin.auth.refresh_secret` | 400 | plugin | `error.plugin.auth.refresh_secret` | — | The client secret environment variable needed to refresh authorization is not set. |
| `plugin.auth.registration` | 503 | plugin | `error.plugin.auth.registration` | — | This connector is unavailable until WittyCode has registered with the service. |
| `plugin.auth.registration_secret` | 503 | plugin | `error.plugin.auth.registration_secret` | — | The original client secret variable is unset. Wait for WittyCode to finish registration. |
| `plugin.auth.required` | 401 | plugin | `error.plugin.auth.required` | — | Authorize this connector in Settings → Plugins first. |
| `plugin.auth.secret_missing` | 400 | plugin | `error.plugin.auth.secret_missing` | — | Set the client secret environment variable and try again. |
| `plugin.auth.secret_name` | 400 | plugin | `error.plugin.auth.secret_name` | — | Enter the environment variable name, not the client secret itself. |
| `plugin.auth.storage` | 422 | plugin | `error.plugin.auth.storage` | — | The credentials file is damaged. It was not overwritten. |
| `plugin.auth.timeout` | 408 | plugin | `error.plugin.auth.timeout` | — | Account authorization timed out. Try again. |
| `plugin.busy` | 423 | plugin | `error.plugin.busy` | — | Plugin configuration is in use. Try again shortly. |
| `plugin.http.deadline` | 504 | plugin | `error.plugin.http.deadline` | — | The service did not respond in time. |
| `plugin.http.interrupted` | 502 | plugin | `error.plugin.http.interrupted` | — | The connection was interrupted. Try again. |
| `plugin.http.json` | 502 | plugin | `error.plugin.http.json` | — | The service returned invalid JSON. |
| `plugin.http.port` | 400 | plugin | `error.plugin.http.port` | — | Invalid service URL or port. |
| `plugin.http.request` | 502 | plugin | `error.plugin.http.request` | status | Service request failed (HTTP {status}). Check authorization and service settings. |
| `plugin.http.scheme` | 400 | plugin | `error.plugin.http.scheme` | — | Use HTTPS or loopback HTTP without credentials or URL fragments. |
| `plugin.http.size` | 413 | plugin | `error.plugin.http.size` | — | The service response is too large. |
| `plugin.http.stream` | 502 | plugin | `error.plugin.http.stream` | — | The MCP stream did not return valid JSON. |
| `plugin.http.timeout` | 504 | plugin | `error.plugin.http.timeout` | — | The MCP response stream timed out. |
| `plugin.http.unavailable` | 503 | plugin | `error.plugin.http.unavailable` | — | Could not connect to the service. Check your network or proxy. |
| `plugin.http.url` | 400 | plugin | `error.plugin.http.url` | — | Invalid service URL. |
| `plugin.mcp.authorization` | 403 | plugin | `error.plugin.mcp.authorization` | — | Set authorization headers via env_http_headers or bearer_token_env_var. |
| `plugin.mcp.bearer` | 400 | plugin | `error.plugin.mcp.bearer` | — | For Bearer credentials, enter only the environment variable name. |
| `plugin.mcp.bearer_variable` | 400 | plugin | `error.plugin.mcp.bearer_variable` | — | The MCP Bearer variable is missing or invalid. |
| `plugin.mcp.credentials` | 403 | plugin | `error.plugin.mcp.credentials` | — | Do not include credentials in URLs. Use environment variables. |
| `plugin.mcp.header` | 400 | plugin | `error.plugin.mcp.header` | — | Invalid HTTP header configuration. |
| `plugin.mcp.header_variable` | 400 | plugin | `error.plugin.mcp.header_variable` | — | Values in env_http_headers must be environment variable names. |
| `plugin.mcp.headers` | 400 | plugin | `error.plugin.mcp.headers` | — | HTTP headers must be an object. |
| `plugin.mcp.options` | 400 | plugin | `error.plugin.mcp.options` | — | The HTTP MCP configuration contains unsupported options. |
| `plugin.mcp.request` | 502 | plugin | `error.plugin.mcp.request` | status | HTTP MCP request failed (HTTP {status}). Check the URL and authorization. |
| `plugin.mcp.reserved` | 403 | plugin | `error.plugin.mcp.reserved` | — | This HTTP header cannot be overridden in MCP configuration. |
| `plugin.mcp.response` | 502 | plugin | `error.plugin.mcp.response` | — | HTTP MCP did not return a matching JSON-RPC response. |
| `plugin.mcp.session` | 502 | plugin | `error.plugin.mcp.session` | — | The MCP service returned an invalid session ID. |
| `plugin.mcp.transport` | 400 | plugin | `error.plugin.mcp.transport` | — | Use Streamable HTTP rather than the legacy SSE transport. |
| `plugin.mcp.url` | 400 | plugin | `error.plugin.mcp.url` | — | HTTP MCP requires an HTTPS service URL. |
| `plugin.mcp.variable` | 400 | plugin | `error.plugin.mcp.variable` | — | The MCP authorization variable is missing or invalid. |
| `plugin.server.arguments` | 400 | plugin | `error.plugin.server.arguments` | — | Tool arguments must be an object. |
| `plugin.server.disabled` | 409 | plugin | `error.plugin.server.disabled` | — | The connector is disabled. |
| `plugin.skill.catalog` | 502 | plugin | `error.plugin.skill.catalog` | — | The official repository listing is incomplete. Try again later. |
| `plugin.skill.changed` | 409 | plugin | `error.plugin.skill.changed` | — | The skill changed during preview. Try again. |
| `plugin.skill.closing` | 499 | plugin | `error.plugin.skill.closing` | — | The app is closing. Skill download cancelled. |
| `plugin.skill.confirmation` | 403 | plugin | `error.plugin.skill.confirmation` | — | Preview and confirm the source, license and executable content first. |
| `plugin.skill.conflict` | 409 | plugin | `error.plugin.skill.conflict` | — | The installation target exists or the preview changed. Nothing was overwritten. |
| `plugin.skill.disabled` | 403 | plugin | `error.plugin.skill.disabled` | — | This skill is disabled or prevents invocation and cannot be enabled in WittyCode. |
| `plugin.skill.download` | 503 | plugin | `error.plugin.skill.download` | — | Skill download failed. Check network and repository access. |
| `plugin.skill.duplicate` | 422 | plugin | `error.plugin.skill.duplicate` | — | The skill archive contains duplicate files. The skill was not installed. |
| `plugin.skill.exists` | 409 | plugin | `error.plugin.skill.exists` | — | The skill directory already exists. It was not overwritten. |
| `plugin.skill.expired` | 409 | plugin | `error.plugin.skill.expired` | — | The installation preview expired. Preview and confirm again. |
| `plugin.skill.installed` | 409 | plugin | `error.plugin.skill.installed` | — | This skill is already installed and enabled. |
| `plugin.skill.invalid` | 422 | plugin | `error.plugin.skill.invalid` | — | The downloaded skill is invalid. It was not installed. |
| `plugin.skill.manifest` | 422 | plugin | `error.plugin.skill.manifest` | — | The skill directory has no SKILL.md file. |
| `plugin.skill.metadata` | 422 | plugin | `error.plugin.skill.metadata` | — | The skill is missing its name or description. |
| `plugin.skill.missing` | 404 | plugin | `error.plugin.skill.missing` | — | This skill was not found in the official catalog. |
| `plugin.skill.name` | 400 | plugin | `error.plugin.skill.name` | — | Invalid skill source or name. |
| `plugin.skill.read` | 503 | plugin | `error.plugin.skill.read` | — | Could not load the official skill catalog. Check your connection and GitHub access limits. |
| `plugin.skill.size` | 413 | plugin | `error.plugin.skill.size` | — | The skill exceeds the installation limit (1,000 files or 12 MB). |
| `plugin.skill.source` | 400 | plugin | `error.plugin.skill.source` | — | The skill store uses official public repositories from OpenAI and Anthropic only. |
| `plugin.skill.unreadable` | 422 | plugin | `error.plugin.skill.unreadable` | — | The existing skill is unreadable or unsafe. It was not enabled. |
| `plugin.skill.unsafe` | 422 | plugin | `error.plugin.skill.unsafe` | — | The archive contains an unsafe path, link or encrypted file. The skill was not installed. |
| `plugin.skill.version` | 502 | plugin | `error.plugin.skill.version` | — | The official repository returned an invalid revision. |
| `plugin.tool.arguments` | 400 | plugin | `error.plugin.tool.arguments` | — | Invalid tool arguments. |
| `plugin.tool.disabled` | 409 | plugin | `error.plugin.tool.disabled` | — | The connector is disabled. Enable it in Settings → Plugins. |
| `plugin.tool.document` | 400 | plugin | `error.plugin.tool.document` | — | This file is not a supported text file or Google document. |
| `plugin.tool.encoding` | 422 | plugin | `error.plugin.tool.encoding` | — | The file is not valid UTF-8 text. |
| `plugin.tool.file` | 400 | plugin | `error.plugin.tool.file` | — | This location does not contain a small readable text file. |
| `plugin.tool.missing` | 400 | plugin | `error.plugin.tool.missing` | — | Required tool arguments are missing or have the wrong type. |
| `plugin.tool.page` | 400 | plugin | `error.plugin.tool.page` | — | GitHub search page must be between 1 and 50. |
| `plugin.tool.path` | 400 | plugin | `error.plugin.tool.path` | — | Use a path relative to the repository root. |
| `plugin.tool.request` | 502 | plugin | `error.plugin.tool.request` | status | Connector request failed (HTTP {status}). Check account permissions, API access and arguments. |
| `plugin.tool.unknown` | 400 | plugin | `error.plugin.tool.unknown` | — | Unknown connector tool or invalid arguments. |
| `project.folder.add` | 400 | project | `error.project.folder.add` | — | Add this folder as a project first. |
| `project.folder.duplicate` | 409 | project | `error.project.folder.duplicate` | — | This folder is already in the project list. |
| `project.folder.invalid` | 400 | project | `error.project.folder.invalid` | folder | Invalid folder: {folder} |
| `project.folder.required` | 400 | project | `error.project.folder.required` | — | Add a project folder first. |
| `project.missing` | 404 | project | `error.project.missing` | — | Project not found. |
| `project.open.changed` | 409 | project | `error.project.open.changed` | — | The project changed or is being removed. No session was opened. |
| `project.order.invalid` | 400 | project | `error.project.order.invalid` | — | Invalid project order. |
| `project.order.missing` | 409 | project | `error.project.order.missing` | — | Only projects in the list can be moved. |
| `project.path.invalid` | 400 | project | `error.project.path.invalid` | — | Invalid project path. |
| `project.removing` | 409 | project | `error.project.removing` | — | The project is being removed. |
| `protection.failed` | 507 | protection | `error.protection.failed` | — | Windows could not protect or recover this credential. |
| `protection.unavailable` | 503 | protection | `error.protection.unavailable` | — | Windows credential protection is unavailable. |
| `rules.changed` | 409 | rules | `error.rules.changed` | — | Another program changed the file. Reload it before saving. |
| `rules.content` | 413 | rules | `error.rules.content` | — | Rules must not exceed 32 KiB. |
| `rules.encoding` | 422 | rules | `error.rules.encoding` | — | The rules file must be UTF-8 or UTF-16 with a BOM. The original was not converted. |
| `rules.link` | 403 | rules | `error.rules.link` | — | The rules file path contains a link. No changes were made. |
| `rules.local` | 400 | rules | `error.rules.local` | — | Rules files must be local. |
| `rules.read` | 507 | rules | `error.rules.read` | — | Could not read the rules file. Check permissions. |
| `rules.save_size` | 413 | rules | `error.rules.save_size` | — | The saved rules file must not exceed 32 KiB. |
| `rules.size` | 413 | rules | `error.rules.size` | — | The rules file exceeds 32 KiB or is not a regular file. |
| `rules.write` | 507 | rules | `error.rules.write` | — | Could not save the rules file. Check permissions. |
| `session.binding.changed` | 409 | session | `error.session.binding.changed` | — | The binding changed. Execution was not resumed. |
| `session.binding.engine` | 422 | session | `error.session.binding.engine` | — | Unrecognized session engine. |
| `session.binding.foreign` | 409 | session | `error.session.binding.foreign` | — | The binding changed. Another session cannot be taken over. |
| `session.binding.stale` | 409 | session | `error.session.binding.stale` | — | The binding changed. The original request was not executed. |
| `session.binding.uncommitted` | 409 | session | `error.session.binding.uncommitted` | — | This record is not a committed binding. Open the current session from the project list. |
| `session.binding.unreadable` | 404 | session | `error.session.binding.unreadable` | — | No readable session in the current project. |
| `session.closed` | 409 | session | `error.session.closed` | — | This session has closed. |
| `session.engine.unavailable` | 503 | session | `error.session.engine.unavailable` | — | The selected engine is unavailable. |
| `session.history.project` | 409 | session | `error.session.history.project` | — | The history snapshot belongs to another project. No records changed. |
| `session.history.receipt` | 422 | session | `error.session.history.receipt` | — | The cross-engine record or archive commit receipt is unreadable. Execution was not resumed. |
| `session.import.failed` | 503 | session | `error.session.import.failed` | — | The original engine did not provide the session history. |
| `session.import.in_use` | 423 | session | `error.session.import.in_use` | — | The source session is in use. No history was imported. |
| `session.limit.eviction` | 409 | session | `error.session.limit.eviction` | — | The idle session did not close. No new session slot was taken. |
| `session.limit.open` | 409 | session | `error.session.limit.open` | limit | Up to {limit} sessions can be open at once. Stop or close one first. |
| `session.missing` | 404 | session | `error.session.missing` | — | Session not found. |
| `session.open.closing` | 409 | session | `error.session.open.closing` | — | The app is closing. No session was opened. |
| `session.open.foreign` | 409 | session | `error.session.open.foreign` | — | The engine returned a session that does not belong to this request. |
| `session.open.model` | 409 | session | `error.session.open.model` | — | The engine did not open the selected model. No substitute was used. |
| `session.open.registration` | 409 | session | `error.session.open.registration` | — | The session was not registered or the engine and project do not match. |
| `session.open.start` | 503 | session | `error.session.open.start` | — | The session did not start. |
| `session.resume.busy` | 409 | session | `error.session.resume.busy` | — | The session is being restored. Try again later. |
| `session.resume.changed` | 409 | session | `error.session.resume.changed` | — | The session closed or changed. |
| `session.resume.failed` | 503 | session | `error.session.resume.failed` | — | The session could not be restored. The message was not sent. |
| `session.resume.offline` | 503 | session | `error.session.resume.offline` | — | This engine is unavailable. Local history is still readable. |
| `session.scope.closed_during_start` | 409 | session | `error.session.scope.closed_during_start` | — | The main session closed while preparing the expert. |
| `session.scope.duplicate` | 409 | session | `error.session.scope.duplicate` | — | This expert session ID is already in use. The original archive was not overwritten. |
| `session.scope.held` | 423 | session | `error.session.scope.held` | — | Other owners still hold this session. |
| `session.scope.parent_closed` | 409 | session | `error.session.scope.parent_closed` | — | The expert's main session has closed. |
| `session.scope.project` | 403 | session | `error.session.scope.project` | — | This session belongs to another project or is an expert session that cannot be opened separately. |
| `session.scope.rebound` | 409 | session | `error.session.scope.rebound` | — | The expert session was rebound. The task cannot continue. |
| `session.selection.incomplete` | 400 | session | `error.session.selection.incomplete` | — | The pending model selection is incomplete. |
| `session.selection.read` | 422 | session | `error.session.selection.read` | — | Cannot read the pending model. Select it again. The message was not sent. |
| `session.selection.save` | 507 | session | `error.session.selection.save` | — | Cannot save the model selection. Check storage and retry. The message was not sent. |
| `session.selection.verify` | 409 | session | `error.session.selection.verify` | — | Cannot verify the original model selection. The message was not sent. |
| `session.setting.invalid` | 400 | session | `error.session.setting.invalid` | — | Invalid setting value. |
| `session.summary.commit` | 409 | session | `error.session.summary.commit` | — | The session closed or changed. The handoff summary was not committed. |
| `session.summary.declined` | 409 | session | `error.session.summary.declined` | — | The original model did not accept the summary request. |
| `session.summary.failed` | 502 | session | `error.session.summary.failed` | — | The original model's summary request failed or stopped. |
| `session.summary.not_ready` | 409 | session | `error.session.summary.not_ready` | — | The source session closed, changed or is not ready. The model was not switched. |
| `session.summary.permissions` | 403 | session | `error.session.summary.permissions` | — | Could not restrict permissions. No summary request was sent. |
| `session.summary.prepare` | 409 | session | `error.session.summary.prepare` | — | The session closed or changed. The handoff summary was not prepared. |
| `session.summary.restore` | 500 | session | `error.session.summary.restore` | — | Could not restore permissions after summarizing. The session retains restricted permissions and the original model. |
| `session.summary.save` | 507 | session | `error.session.summary.save` | — | The handoff summary was not saved. The model was not switched. |
| `session.summary.tool` | 409 | session | `error.session.summary.tool` | — | The summary request attempted a tool call. The summary was not accepted and the model was not switched. |
| `session.summary.window` | 422 | session | `error.session.summary.window` | — | The summary is empty or exceeds the target context window. The model was not switched. |
| `session.switch.busy` | 409 | session | `error.session.switch.busy` | — | A model switch is in progress. Try again later. |
| `session.switch.candidate` | 409 | session | `error.session.switch.candidate` | — | The replacement did not return the expected session. |
| `session.switch.changed` | 409 | session | `error.session.switch.changed` | — | The session closed or changed. The model was not switched. |
| `session.switch.identity` | 409 | session | `error.session.switch.identity` | — | The session closed, changed or no longer matches the target identity. The model was not switched. |
| `session.switch.owned` | 409 | session | `error.session.switch.owned` | — | The target controller already belongs to another session. |
| `session.switch.pending` | 409 | session | `error.session.switch.pending` | — | The handoff record is not ready. The model was not switched. |
| `session.switch.rebound` | 409 | session | `error.session.switch.rebound` | — | The candidate identity changed. The model was not switched. |
| `session.switch.record` | 409 | session | `error.session.switch.record` | — | The new binding did not use this switch's session record. |
| `session.switch.start` | 503 | session | `error.session.switch.start` | — | The model switch failed. The new session did not start. |
| `storage.over_category` | 507 | storage | `error.storage.over_category` | — | The archive exceeds this category’s storage allocation. |
| `storage.over_global` | 507 | storage | `error.storage.over_global` | — | The archive exceeds the total storage allocation. |
| `storage.unknown_category` | 400 | storage | `error.storage.unknown_category` | — | The storage category or write size is invalid. |
| `storage.usage_unknown` | 507 | storage | `error.storage.usage_unknown` | — | Cannot verify storage usage. The archive was not written. |
| `tool.arguments` | 400 | tool | `error.tool.arguments` | — | Check the tool arguments and try again. |
| `tool.cancelled` | 499 | tool | `error.tool.cancelled` | — | Tool execution was stopped. |
| `tool.conflict` | 409 | tool | `error.tool.conflict` | — | The file or selection has changed. Read it again before editing. |
| `tool.denied` | 403 | tool | `error.tool.denied` | — | The tool does not have permission for this operation. |
| `tool.failed` | 500 | tool | `error.tool.failed` | — | The tool failed to complete. |
| `tool.format` | 400 | tool | `error.tool.format` | — | The file type or encoding does not match the operation. |
| `tool.git.folders` | 413 | tool | `error.tool.git.folders` | — | more Git folders than one check looks at |
| `tool.git.remote` | 403 | tool | `error.tool.git.remote` | — | a network or device path in the repository's Git metadata |
| `tool.git.unreadable` | 507 | tool | `error.tool.git.unreadable` | — | unreadable Git metadata |
| `tool.io` | 507 | tool | `error.tool.io` | — | The tool could not access local storage. |
| `tool.not_found` | 404 | tool | `error.tool.not_found` | — | The requested file or folder was not found. |
| `tool.output.integrity` | 422 | tool | `error.tool.output.integrity` | — | The retained output failed verification. |
| `tool.output.unavailable` | 404 | tool | `error.tool.output.unavailable` | — | The retained output is unavailable. |
| `tool.timeout` | 408 | tool | `error.tool.timeout` | — | The tool did not finish in time. |
| `tool.too_large` | 413 | tool | `error.tool.too_large` | — | The input exceeds the size this tool can process. |
| `tool.unavailable` | 503 | tool | `error.tool.unavailable` | — | The tool could not start. |
