import type { Store } from "../../../desktop/frontend/page/state";
import type { ApiProvider } from "../../../desktop/frontend/types";
import { quitWarning } from "./quit";

/** Closing the window asks first while a session is still working, a message waits to be sent or a goal is in progress. */
export function confirmQuit(st: Store<File>, close: () => void) {
  const body = quitWarning(Object.values(st.sessions));
  if (!body) return close();
  st.openDialog({ title: "退出 WittyCode？", body, confirmLabel: "退出", danger: true, onConfirm: close });
}

/** Closing a tab whose turn is running asks first. */
export function confirmClose(st: Store<File>, id: string, close: () => void) {
  const s = st.sessions[id];
  if (!s) return;
  if (s.mark !== "running") return close();
  st.openDialog({
    title: "关闭正在运行的会话？",
    body: `「${s.title}」还在运行。关闭会中断当前任务，已经完成的修改不会撤销。`,
    confirmLabel: "中断并关闭",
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
    title: `从列表中移除「${p.name}」？`,
    body: open.length ? `它有 ${open.length} 个打开的会话，会一并关闭。磁盘上的文件夹和已保存的会话不会被删除。` : "磁盘上的文件夹和已保存的会话不会被删除。",
    confirmLabel: "移除",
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
    title: `删除「${p.name}」？`,
    body: `${p.models.length} 个模型会从模型菜单里消失，并从 WittyCode 的模型文件（models.json）里删除。${inUse ? `有 ${inUse} 个打开的会话正在用它，它们会继续用到结束。` : ""}密钥如果是环境变量，变量本身不会动。`,
    confirmLabel: "删除",
    danger: true,
    onConfirm: () => void remove(p),
  });
}
