// Only renderer methods in this registry can reach Python. Domain validation remains in the Python services.
type Check = (value: unknown) => boolean;
const text: Check = value => typeof value === "string";
const flag: Check = value => typeof value === "boolean";
const strings: Check = value => Array.isArray(value) && value.every(text);
const number: Check = value => Number.isSafeInteger(value) && (value as number) >= 0;
const finite: Check = value => typeof value === "number" && Number.isFinite(value);
function record(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== "object") return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}
function fields(required: Record<string, Check>, optional: Record<string, Check> = {}): Check {
  return p => {
    if (!record(p)) return false;
    return Object.keys(required).every(k => Object.hasOwn(p, k)) && Object.keys(p).every(k =>
      Object.hasOwn(required, k) ? required[k](p[k]) : Object.hasOwn(optional, k) && (p[k] === undefined || optional[k](p[k])));
  };
}
const oneOf = (...allowed: string[]): Check => value => typeof value === "string" && allowed.includes(value);
const empty = fields({});
const session = fields({ id: text });
const namedFile = fields({ id: text, path: text });
const sound = fields({ kind: oneOf("question", "complete", "error") });
const settingScalar: Check = value => text(value) || flag(value) || finite(value);
const settingValue: Check = value => settingScalar(value) || strings(value)
  || (record(value) && Object.values(value).every(settingScalar));
const seatAffinity = fields({ identity: text, exclusive: flag });
const setAffinities = fields({ key: oneOf("fusionAffinities"), value: value => record(value) && Object.values(value).every(seatAffinity) });
const setPreference = fields({ key: text, value: settingValue });
const upload = fields({ name: text, type: text, data: text });
const settingsDraft = { model: text, reasoning: text, autonomy: text, mode: text };
const provider = fields({ draft: record });
const toggle = fields({ on: flag });
const source = oneOf("openai", "anthropic");
const connector = oneOf("github", "google-workspace");
const note = { title: text, text, scope: text, kind: text, tags: strings };
const answers: Check = value => value === null || (Array.isArray(value) && value.every(item => text(item) || strings(item)));
const expert = { name: text, workType: text, tags: text, enabled: flag, markdown: text };
const video = { id: text, token: text };
export const commands = {
  "app.init": empty,
  "session.new": fields({}, { projectId: text, modelId: text, fromId: text, fusion: flag,
    settings: fields({}, settingsDraft) }),
  "session.send": fields({ id: text, text }, { attachmentIds: strings, confirmOver: flag,
    how: value => value === "queue" || value === "steer" }),
  "session.stop": session,
  "session.close": session,
  "session.reconnect": session,
  "session.openSaved": fields({ id: text, projectId: text }, { title: text }),
  "session.olderTurns": fields({ id: text, generation: number, before: text }, { agentId: text }),
  "session.choose": fields({ field: oneOf("model", "reasoning", "autonomy", "mode"), value: text },
    { id: text, attachments: strings, overLimit: flag }),
  "session.rename": fields({ id: text, title: text }),
  "session.reorder": fields({ id: text, projectId: text, targetId: text, after: flag }),
  "session.pin": fields({ id: text, projectId: text, pinned: flag }),
  "session.archive": session,
  "session.unarchive": session,
  "session.compact": session,
  "session.unqueue": fields({ id: text }, { queueId: text }),
  "session.editQueued": fields({ id: text, queueId: text, text }),
  "session.sendQueued": fields({ id: text, queueId: text }),
  "project.add": fields({}, { path: text }),
  "project.remove": session,
  "project.refresh": fields({}, { id: text }),
  "project.reveal": session,
  "project.reorder": fields({ id: text, targetId: text, after: flag }),
  "files.read": namedFile,
  "files.resolve": namedFile,
  "files.inlineImage": namedFile,
  "files.page": fields({ id: text, path: text, page: number, width: number }),
  "files.open": fields({ id: text, path: text, how: oneOf("default", "choose", "reveal") }),
  "attachments.add": fields({ id: text, files: value => Array.isArray(value) && value.every(upload) }),
  "attachments.pick": session,
  "attachments.remove": fields({ id: text, attachmentId: text }),
  "attachments.full": fields({ id: text, attachmentId: text }),
  "settings.set": (params: unknown) => record(params) && params.key === "fusionAffinities" ? setAffinities(params) : setPreference(params),
  "sounds.pick": sound,
  "sounds.preview": sound,
  "window.minimize": empty,
  "window.toggleMaximize": empty,
  "window.close": empty,
  "window.isMaximized": empty,
  "shell.openExternal": fields({ url: text }),
  "session.goal": fields({ id: text, text }),
  "session.answerPermission": fields({ id: text, promptId: text, value: text }, { agentId: text }),
  "session.answerQuestion": fields({ id: text, promptId: text, answers }, { agentId: text }),
  "session.approvePlan": fields({ id: text, planId: text }),
  "agents.watch": fields({ id: text, agentId: text }),
  "agents.unwatch": session,
  "files.inlineVideoPoster": fields({ id: text, path: text, width: number }),
  "files.video": (value: unknown) => [
    fields({ ...video, action: oneOf("open"), path: text, width: number }, { inline: flag }),
    fields({ ...video, action: oneOf("play", "pause", "close") }),
    fields({ ...video, action: oneOf("seek"), position: finite }),
    fields({ ...video, action: oneOf("volume"), volume: finite, muted: flag }),
  ].some(check => check(value)),
  "storage.get": empty,
  "storage.set": fields({ key: text, value: settingValue }),
  "customization.read": fields({ projectId: text }),
  "customization.save": fields({ projectId: text, text, revision: text }),
  "models.setVisible": fields({ ids: strings, visible: flag }),
  "factory.account": fields({}, { refresh: flag }),
  "factory.configure": (value: unknown) => fields({ path: text }, { enabled: flag })(value)
    || fields({ enabled: flag }, { path: text })(value),
  "antigravity.account": fields({}, { refresh: flag }),
  "antigravity.configure": (value: unknown) => fields({ path: text }, { enabled: flag })(value)
    || fields({ enabled: flag }, { path: text })(value),
  "devin.account": empty,
  "devin.login": empty,
  "devin.cancelLogin": empty,
  "devin.logout": empty,
  "devin.setEnabled": toggle,
  "chatgpt.account": empty,
  "chatgpt.login": fields({}, { add: flag, forceConsent: flag }),
  "chatgpt.cancelLogin": empty,
  "chatgpt.logout": fields({}, { clientId: text }),
  "chatgpt.use": fields({ clientId: text }),
  "chatgpt.setEnabled": toggle,
  "chatgpt.welcomed": empty,
  "grok.account": empty,
  "grok.login": empty,
  "grok.reopen": empty,
  "grok.cancelLogin": empty,
  "grok.logout": empty,
  "providers.save": provider,
  "providers.remove": session,
  "providers.test": provider,
  "providers.listModels": provider,
  "providers.envStatus": fields({ names: strings }),
  "skills.list": fields({}, { id: text, projectId: text }),
  "marketplace.list": fields({ source }, { refresh: flag }),
  "marketplace.preview": fields({ source, name: text }),
  "marketplace.install": fields({ preview: text, confirmed: flag }),
  "marketplace.cancel": fields({ preview: text }),
  "connectors.list": empty,
  "connectors.configure": fields({ provider: connector, config: fields({}, {
    clientId: text, clientSecretEnv: text, port: number, enabled: flag,
  }) }),
  "connectors.login": fields({ provider: connector }),
  "connectors.cancel": fields({ provider: connector }),
  "connectors.disconnect": fields({ provider: connector }),
  "connections.addMcp": fields({ projectId: text, name: text, configText: text, confirmed: flag }),
  "connections.list": fields({}, { projectId: text }),
  "connections.preview": fields({ path: text }, { projectId: text }),
  "connections.import": fields({ preview: text, confirmed: flag }),
  "connections.update": fields({ id: text }, { projectId: text, enabled: flag, config: record, confirmed: flag }),
  "connections.test": fields({ id: text }, { projectId: text }),
  "memory.list": fields({}, { query: text, scope: text, project: text, kind: text, engine: text, status: text }),
  "memory.changes": fields({}, { since: number }),
  "memory.create": fields({ title: text, text, scope: text }, { kind: text, project: text, tags: strings }),
  "memory.update": fields({ id: text }, { ...note, project: text }),
  "memory.forget": session,
  "memory.restore": session,
  "memory.undo": fields({ seq: number }),
  "memory.markSeen": fields({}, { seq: number }),
  "memory.review": empty,
  "memory.reviewApply": fields({ keep: strings, drop: strings }, {
    edits: value => record(value) && Object.values(value).every(fields({}, note)),
  }),
  "import.scan": empty,
  "import.memories": fields({ apps: strings }),
  "import.sessions": fields({ apps: strings }),
  "import.commit": fields({ memories: strings, sessions: strings }),
  "import.undo": fields({ ids: strings }),
  "experts.list": empty,
  "experts.get": fields({ stableId: text }),
  "experts.create": fields({ stableId: text, ...expert }),
  "experts.update": fields({ stableId: text }, { ...expert, expectedVersion: number }),
  "experts.setEnabled": fields({ stableId: text, enabled: flag }),
  "experts.delete": fields({ stableId: text }),
  "fusion.transferExpert": fields({ id: text, agentId: text, model: text, role: oneOf("worker", "light") }),
  "fusion.resumeExpert": fields({ id: text, agentId: text }),
  "fusion.authorizeModel": fields({ id: text, model: text }),
  "fusion.changeMain": fields({ id: text, model: text }),
};
