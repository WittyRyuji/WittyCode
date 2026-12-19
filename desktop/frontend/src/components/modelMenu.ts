import type { ApiProvider, ChatGPTAccount, DevinAccount, Engine, ModelChoice } from "../../types";
import { backendRegistry, runtimeEngine, sourceOf } from "../lib/sources.ts";
import { t } from "../lib/locale.ts";
import { baseModelForChoice, engineLabel, engineOfSource, GROK_SUBSCRIPTION_SOURCE, savedPlanSpeed } from "../lib/models.ts"; // (with the extension: check/unit.mjs runs this file in Node)
import type { MenuItem } from "./ui";

export interface ModelMenuInput {
  models: ModelChoice[];
  providers: ApiProvider[];
  devin: DevinAccount;
  chatgpt: ChatGPTAccount;
  current: string;
  /** model ids the user chose to leave out (settings → 账号与模型). The model in use (`current`) is offered anyway. */
  hidden?: string[];
  /** The engine of the open session. A model of the other engine changes the conversation's engine: the earlier text
   *  is handed over, which cannot happen while a turn is running. */
  engine?: Engine;
  running?: boolean;
  /** Session picks keep their account scope; saved picks are resolved against the current account at use time. */
  planSpeeds?: "session" | "saved";
  /** the session has no messages yet: changing engine loses nothing */
  fresh?: boolean;
  /** Composer-only mode, selectable in an idle conversation; not a provider's model id. */
  fusion?: { selected: boolean; disabled?: boolean; onSelect: () => void; onConfigure?: () => void; onChangeMain?: (id: string) => void };
  onPick: (id: string) => void;
  /** open the settings page where accounts and providers are managed */
  onManage: (providerEdit?: string | null) => void;
  /** start "Continue with ChatGPT" (the browser opens); without it the item opens the settings page instead */
  onChatGPTLogin?: (forceConsent: boolean) => void;
}

const host = (url: string) => url.replace(/^https?:\/\//, "").replace(/\/.*$/, "");

/** The models of one maker under a small heading each, in the order the engine lists them. No headings when no model
 *  says who made it. */
function byGroup(models: ModelChoice[]): [string | null, ModelChoice[]][] {
  if (!models.some((m) => m.group)) return [[null, models]];
  const groups = new Map<string, ModelChoice[]>();
  for (const m of models) {
    const name = m.group ?? t("visibility.other");
    groups.set(name, [...(groups.get(name) ?? []), m]);
  }
  return [...groups];
}

/** The model menu: the composer's optional Fusion choice first, then ChatGPT Plan, Devin and each API provider's models.
 *  Models an engine lists as disabled are left out, and so are the ones the user hid (unless one is the model in use). */
export function buildModelMenu(i: ModelMenuInput): MenuItem[] {
  const items: MenuItem[] = [];
  if (i.fusion) items.push(
    { id: "h-wittycode", heading: true, label: "WittyCode" },
    { id: "fusion", label: "Fusion", checked: i.fusion.selected, disabled: i.fusion.disabled, onSelect: i.fusion.onSelect,
      configure: i.fusion.onConfigure ? { label: t("menu.fusion"), onSelect: i.fusion.onConfigure } : undefined },
  );
  const hidden = new Set(i.hidden ?? []);
  const available = i.models.filter((m) => !m.disabled);
  const currentBase = baseModelForChoice(available, i.current)?.id;
  const usable = available.filter((m) => !hidden.has(m.id) || m.id === currentBase);
  /** A group whose models are all hidden still says why it is empty, and where to change that. */
  const allHidden = (source: string) => !usable.some((m) => m.source === source) && available.some((m) => m.source === source);
  const noneShown = (source: string): MenuItem => ({
    id: `none-${source}`,
    label: t("menu.hidden"),
    description: t("menu.show"),
    disabled: true,
  });
  const foreign = (m: ModelChoice) => i.engine !== undefined && engineOfSource(m.source) !== runtimeEngine(i.engine);
  const crossing = (m: ModelChoice) => {
    const to = engineLabel(m.source);
    return i.running ? t("menu.wait", { target: to }) : undefined;
  };
  const modelItem = (m: ModelChoice): MenuItem => ({
    id: m.id,
    label: m.label,
    description: i.running ? (foreign(m) ? crossing(m) : t("menu.compact_wait")) : i.fusion?.selected ? t("menu.ordinary") : hidden.has(m.id) ? t("menu.current") : m.note,
    checked: !i.fusion?.selected && m.id === i.current,
    disabled: !!i.running,
    onSelect: () => i.onPick(m.id),
  });

  if (i.chatgpt.available && i.chatgpt.enabled) {
    const ready = i.chatgpt.auth === "signed-in" && i.chatgpt.planEnabled;
    const waiting = i.chatgpt.auth === "signing-in";
    const note = ready ? i.chatgpt.email : waiting ? t("menu.browser") : i.chatgpt.auth === "signed-in" ? t("menu.plan_denied") : t("account.signed_out");
    const changeMain = i.fusion?.selected ? i.fusion.onChangeMain : undefined;
    const savedSpeed = savedPlanSpeed(i.current);
    const main = changeMain && baseModelForChoice(available, savedSpeed?.baseId ?? i.current);
    if (ready && changeMain && main && main.source === "chatgpt" && (savedSpeed || main.speedChoices?.length)) {
      items.push({ id: "h-fusion-speed", heading: true, label: t("menu.speed") });
      const rows = [{ id: main.id, suffix: undefined }, ...(main.speedChoices ?? []).map(({ modelId, label }) => ({ id: modelId, suffix: label }))];
      for (const { id, suffix } of rows) {
        items.push({ id: `fusion-main:${id}`, label: main.label, labelSuffix: suffix,
          description: suffix ? t("menu.usage") : t("menu.base"), checked: i.current === id,
          disabled: i.running || i.fusion?.disabled, onSelect: () => changeMain(id) });
      }
    }
    items.push({ id: "h-chatgpt", heading: true, label: "CHATGPT PLAN", description: note });
    if (ready) {
      for (const model of usable.filter((m) => m.source === "chatgpt")) {
        const speeds = i.planSpeeds && !i.fusion?.selected ? model.speedChoices : undefined;
        const ordinary = modelItem(model);
        if (!speeds?.length) {
          items.push(ordinary);
          continue;
        }
        const nextTurn = !!i.running && !foreign(model) && model.id === currentBase;
        items.push({ ...ordinary, disabled: ordinary.disabled && !nextTurn, description: nextTurn ? t("menu.next") : ordinary.description });
        for (const speed of speeds) {
          const id = i.planSpeeds === "saved" ? speed.modelId : speed.id;
          items.push({ id, label: model.label, labelSuffix: speed.label, checked: i.current === speed.id || i.current === speed.modelId,
            description: t("menu.fast", { prefix: nextTurn ? t("menu.next") + t("common.clause") : ordinary.disabled ? ordinary.description + t("common.clause") : "" }),
            disabled: ordinary.disabled && !nextTurn, onSelect: () => i.onPick(id) });
        }
      }
      if (allHidden("chatgpt")) items.push(noneShown("chatgpt"));
    } else if (!waiting) {
      const again = i.chatgpt.auth === "signed-in"; // signed in without the permission to use the plan: ask for it again
      items.push({
        id: "chatgpt-login",
        label: again ? t("menu.consent") : t("chatgpt.brand_continue"),
        description: again ? t("menu.plan_missing") : t("menu.plan"),
        onSelect: () => (i.onChatGPTLogin ? i.onChatGPTLogin(again) : i.onManage(null)),
      });
    }
  }

  if (i.devin.enabled) {
    const checking = i.devin.auth === "checking";
    const ready = i.devin.auth === "signed-in";
    const note = checking ? t("account.checking") : ready ? i.devin.plan : t("account.signed_out");
    items.push({ id: "h-devin", heading: true, label: "DEVIN", description: note });
    if (ready) {
      // a model menu of fifty needs the makers as small headings, like a long model list does
      for (const [group, list] of byGroup(usable.filter((m) => m.source === "devin"))) {
        if (group) items.push({ id: `g-devin-${group}`, heading: true, sub: true, label: group });
        items.push(...list.map(modelItem));
      }
      if (allHidden("devin")) items.push(noneShown("devin"));
    } else if (!checking)
      items.push({
        id: "devin-login",
        label: i.devin.cli === "missing" ? t("menu.devin_missing") : t("menu.devin_login"),
        description: i.devin.cli === "missing" ? t("menu.devin_install") : t("menu.devin"),
        onSelect: () => i.onManage(null),
      });
  }

  for (const source of backendRegistry().sources.filter((source) => source.guarded && source.id !== "devin")) {
    if (!available.some((model) => sourceOf(model.source)?.id === source.id)) continue;
    const label = engineLabel(source.id);
    items.push({ id: `h-${source.id}`, heading: true, label: label.toUpperCase(), description: t("source.native.description", { name: label }) });
    items.push(...usable.filter((model) => sourceOf(model.source)?.id === source.id).map(modelItem));
    if (allHidden(source.id)) items.push(noneShown(source.id));
  }

  if (available.some((m) => m.source === GROK_SUBSCRIPTION_SOURCE)) {
    items.push({ id: "h-grok-subscription", heading: true, label: t("menu.grok"), description: "OAuth · WittyCode Harness" });
    items.push(...usable.filter((m) => m.source === GROK_SUBSCRIPTION_SOURCE).map(modelItem));
    if (allHidden(GROK_SUBSCRIPTION_SOURCE)) items.push(noneShown(GROK_SUBSCRIPTION_SOURCE));
  }

  const listed = new Set([GROK_SUBSCRIPTION_SOURCE, ...i.providers.map((p) => `api:${p.id}`)]);
  for (const p of i.providers) {
    const source = `api:${p.id}`;
    const own = usable.filter((m) => m.source === source);
    // a provider without any model has nothing to show; one whose models are all hidden still says so, like the other sources
    if (own.length === 0 && !allHidden(source)) continue;
    items.push({ id: `h-${p.id}`, heading: true, label: `API · ${p.name.toUpperCase()}`, description: host(p.baseUrl) });
    items.push(...own.map(modelItem));
    if (allHidden(source)) items.push(noneShown(source));
  }
  // Model entries that none of the providers owns (added by hand to the models file): Python names their source "api:other".
  const orphans = new Map<string, ModelChoice[]>();
  for (const m of available) if (m.source.startsWith("api:") && !listed.has(m.source) && !orphans.has(m.source)) orphans.set(m.source, []);
  for (const m of usable) if (orphans.has(m.source)) orphans.get(m.source)!.push(m);
  for (const [source, own] of orphans) {
    const name = source === "api:other" ? t("visibility.other") : source.slice(4).toUpperCase();
    items.push({ id: `h-${source}`, heading: true, label: `API · ${name}` });
    items.push(...own.map(modelItem));
    if (own.length === 0) items.push(noneShown(source));
  }

  items.push({ id: "sep-manage", separator: true, pinned: true });
  items.push({ id: "add-provider", label: t("menu.add"), pinned: true, onSelect: () => i.onManage("new") });
  items.push({ id: "manage", label: t("menu.manage"), pinned: true, onSelect: () => i.onManage(null) });
  return items;
}
