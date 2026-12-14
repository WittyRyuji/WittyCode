import { t } from "../lib/locale";
import { Copy, MoreHorizontal, Minus, Square, X } from "lucide-react";
import { useStore } from "../store";
import { LIVE } from "../mode";
import { AppIcon } from "./Brand";
import { MenuButton, type MenuItem } from "./ui";

export function useAppMenu(): MenuItem[] {
  const s = useStore();
  const cur = s.currentId ? s.sessions[s.currentId] : null;
  const running = cur?.mark === "running" || cur?.mark === "attention";
  return [
    { id: "new", label: t("shortcut.new"), shortcut: "Ctrl+N", onSelect: () => s.newSession() },
    { id: "add", label: t("projects.add"), shortcut: "Ctrl+O", onSelect: s.addProject },
    { id: "close", label: t("shortcut.close"), shortcut: "Ctrl+W", disabled: !cur, onSelect: () => cur && s.closeTab(cur.id) },
    { id: "sep1", separator: true },
    { id: "stop", label: t("shortcut.stop"), shortcut: "Esc", disabled: !running, onSelect: () => cur && s.stop(cur.id) },
    { id: "reconnect", label: t("common.reconnect"), disabled: cur?.mark !== "dead", onSelect: () => cur && s.reconnect(cur.id) },
    { id: "focus", label: t("shortcut.focus"), shortcut: "Ctrl+L", disabled: !cur, onSelect: () => window.dispatchEvent(new Event("wc:focus-composer")) },
    { id: "end", label: t("shortcut.latest"), shortcut: "Ctrl+End", disabled: !cur, onSelect: () => window.dispatchEvent(new Event("wc:scroll-end")) },
    { id: "refresh", label: t("shortcut.refresh"), shortcut: "F5", onSelect: () => s.refreshProjects() },
    { id: "sep2", separator: true },
    { id: "settings", label: t("menu.settings"), shortcut: "Ctrl+,", onSelect: () => s.openSettings("appearance") },
    { id: "quit", label: t("menu.quit"), shortcut: "Ctrl+Q", onSelect: s.quit },
  ];
}

/** Electron provides native drag through CSS; the design preview can still simulate a double click. */
export function TitleBar({ menu = true }: { menu?: boolean }) {
  const appMenu = useAppMenu();
  const maximized = useStore((s) => s.maximized);
  const minimize = useStore((s) => s.minimizeWindow);
  const toggle = useStore((s) => s.toggleMaximize);
  const quit = useStore((s) => s.quit);

  const dragZone = (e: React.MouseEvent) => e.target instanceof HTMLElement && e.target.hasAttribute("data-drag");
  return (
    <header
      className="titlebar"
      data-drag
      onDoubleClick={LIVE ? undefined : (e) => dragZone(e) && void toggle()}
    >
      <span className="tb-brand" data-drag>
        <AppIcon size={20} />
        <span className="tb-title">WittyCode</span>
      </span>
      {menu && (
        <MenuButton className="icon-btn sm tb-menu" title={t("menu.title")} items={appMenu} minWidth={240}>
          <MoreHorizontal size={16} />
        </MenuButton>
      )}
      <span className="tb-drag" data-drag />
      <button type="button" className="tb-btn" aria-label={t("window.minimize")} title={t("window.minimize")} onClick={minimize}>
        <Minus size={15} />
      </button>
      <button type="button" className="tb-btn" aria-label={maximized ? t("window.restore") : t("window.maximize")} title={maximized ? t("window.restore") : t("window.maximize")} onClick={() => void toggle()}>
        {maximized ? <Copy size={12} /> : <Square size={11} />}
      </button>
      <button type="button" className="tb-btn close" aria-label={t("common.close")} title={t("common.close")} onClick={quit}>
        <X size={16} />
      </button>
    </header>
  );
}
