import { t } from "./locale.ts";
import type { Store } from "../../page/state";
import type { ApiProvider } from "../../types";
import { quitWarning } from "./quit";

/** Closing the window asks first while a session is still working, a message waits to be sent or a goal is in progress. */
export function confirmQuit(st: Store<File>, close: () => void) {
  const body = quitWarning(Object.values(st.sessions));
  if (!body) return close();
  st.openDialog({ title: t("dialog.quit_title"), body, confirmLabel: t("dialog.quit"), danger: true, onConfirm: close });
}

/** Closing a tab whose turn is running asks first. */
export function confirmClose(st: Store<File>, id: string, close: () => void) {
  const s = st.sessions[id];
  if (!s) return;
  if (s.mark !== "running") return close();
  st.openDialog({
    title: t("dialog.close_title"),
    body: t("dialog.close_text", { title: s.title }),
    confirmLabel: t("dialog.interrupt"),
    danger: true,
    onConfirm: close,
  });
}

/** Removing a project from the list always asks; `remove` gets its open conversations. */
export function confirmRemoveProject(st: Store<File>, id: string, remove: (open: string[]) => void) {
  const p = st.projects.find((x) => x.id === id);
  if (!p) return;
  const open = p.sessionIds.filter((sid) => st.tabs.includes(sid));
  st.openDialog({
    title: t("dialog.remove_project", { name: p.name }),
    body: open.length ? t("dialog.open_sessions", { count: open.length }) : t("dialog.keep"),
    confirmLabel: t("common.remove"),
    danger: true,
    onConfirm: () => remove(open),
  });
}

/** Deleting an API provider always asks, and says what goes with it. */
export function confirmDeleteProvider(st: Store<File>, id: string, remove: (p: ApiProvider) => void | Promise<void>) {
  const p = st.providers.find((x) => x.id === id);
  if (!p) return;
  const inUse = Object.values(st.sessions).filter((s) => s.mark && s.settings.model.startsWith(`api:${id}:`)).length;
  st.openDialog({
    title: t("dialog.delete_provider", { name: p.name }),
    body: t("dialog.delete_text", { count: p.models.length, active: inUse ? t("dialog.in_use", { count: inUse }) : "" }),
    confirmLabel: t("common.delete"),
    danger: true,
    onConfirm: () => void remove(p),
  });
}
