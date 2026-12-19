import { t } from "../lib/locale";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { messageOf } from "../lib/errors";
import type { DisplayMessage } from "../../types";
import { Message } from "./Message";
import { AppWindow, ClipboardCopy, ExternalLink, FileText, FolderOpen, Loader2, X } from "lucide-react";
import { currentSession, useStore } from "../store";
import type { FileView } from "../../types";
import { highlight } from "../lib/highlight";
import { Markdown } from "./blocks/Markdown";
import { OfficePreview } from "./OfficePreview";
import { MediaPreview } from "./MediaPreview";
import { WebPreview } from "./WebPreview";
import { Menu, type MenuItem } from "./ui";

/** Height of one line of the code view: the highlight of the named lines is placed by it. */
const LINE = 20;
const PAD = 8;

function size(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function Code({ file }: { file: FileView }) {
  const box = useRef<HTMLDivElement>(null);
  const lines = useMemo(() => file.text.split("\n"), [file.text]);
  const numbers = useMemo(() => lines.map((_, i) => i + 1).join("\n"), [lines]);
  // (highlighting keeps every newline, so the lines stay where the gutter counts them)
  const html = useMemo(() => (file.text.length <= 300_000 ? highlight(file.text, /\.([\w+-]+)$/.exec(file.name)?.[1] ?? "") : null), [file.text, file.name]);
  const first = file.line;
  const last = file.lineEnd ?? file.line;
  useLayoutEffect(() => {
    const el = box.current;
    if (el) el.scrollTop = first ? Math.max(0, (first - 1) * LINE - 3 * LINE) : 0;
  }, [file.path, first]);
  return (
    <div ref={box} className="fp-scroll">
      <div className="fp-rows">
        {first && last && first <= lines.length && <div className="fp-mark" style={{ top: PAD + (first - 1) * LINE, height: (Math.min(last, lines.length) - first + 1) * LINE }} />}
        <pre className="fp-gutter" aria-hidden>
          {numbers}
        </pre>
        <pre className="fp-text selectable">{html !== null ? <code className="hljs" dangerouslySetInnerHTML={{ __html: html }} /> : file.text}</pre>
      </div>
    </div>
  );
}

/** The width Python draws a page at: the panel's own width in device pixels, in steps so that a small change does not matter. */
function drawWidth(el: HTMLElement | null): number {
  const wide = (el?.clientWidth ?? 600) * (window.devicePixelRatio || 1);
  return Math.min(1800, Math.max(700, Math.ceil(wide / 100) * 100));
}

/** The pages of a PDF, stacked. Python draws them; each is asked for when it comes near the visible part. */
function Pdf({ file, fileRef }: { file: FileView; fileRef: string }) {
  const filePage = useStore((s) => s.filePage);
  const box = useRef<HTMLDivElement>(null);
  // (undefined: not asked for yet, null: could not be drawn)
  const [urls, setUrls] = useState<Record<number, string | null>>({});
  const [current, setCurrent] = useState(0);
  const asked = useRef(new Set<number>());
  const width = useRef(0);
  const request = useCallback(
    (n: number) => {
      asked.current.add(n);
      void filePage(fileRef, n, width.current).then((url) => setUrls((u) => ({ ...u, [n]: url })));
    },
    [fileRef, filePage],
  );
  useEffect(() => {
    const root = box.current;
    if (!root) return;
    width.current = drawWidth(root);
    const watcher = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const n = Number((entry.target as HTMLElement).dataset.page);
          if (entry.isIntersecting && !asked.current.has(n)) request(n);
        }
      },
      { root, rootMargin: "900px 0px" },
    );
    root.querySelectorAll(".fp-sheet").forEach((sheet) => watcher.observe(sheet));
    return () => watcher.disconnect();
  }, [file.path, request]);
  const onScroll = () => {
    const root = box.current;
    if (!root) return;
    const sheets = Array.from(root.querySelectorAll<HTMLElement>(".fp-sheet"));
    const line = root.scrollTop + root.clientHeight * 0.35;
    let at = 0;
    sheets.forEach((sheet, i) => {
      if (sheet.offsetTop <= line) at = i;
    });
    setCurrent(at);
  };
  return (
    <div className="fp-pdf">
      <div ref={box} className="fp-pages" onScroll={onScroll}>
        {file.pages.map((p, i) => (
          <div key={i} className="fp-sheet" data-page={i} style={{ aspectRatio: `${p.w} / ${p.h}` }} aria-label={t("file.page", { number: i + 1 })}>
            {urls[i] ? (
              <img src={urls[i]!} alt={t("file.page", { number: i + 1 })} draggable={false} />
            ) : urls[i] === null ? (
              <button type="button" className="fp-wait linkbtn" onClick={() => request(i)}>
                {t("file.page_failed")}
              </button>
            ) : (
              <div className="fp-wait">{t("file.rendering")}</div>
            )}
          </div>
        ))}
      </div>
      {file.pages.length > 1 && (
        <div className="fp-pagepill" aria-live="off">
          {current + 1} / {file.pages.length}
        </div>
      )}
    </div>
  );
}

/** A picture: fitted to the panel, a click shows it at its own size. */
function Picture({ file, fileRef, renderError }: { file: FileView; fileRef: string; renderError: (message: DisplayMessage) => ReactNode }) {
  const filePage = useStore((s) => s.filePage);
  const [url, setUrl] = useState<string | null | undefined>(undefined);
  const [error, setError] = useState<DisplayMessage>("");
  const [actual, setActual] = useState(false);
  useEffect(() => {
    let current = true;
    void filePage(fileRef, 0, 0, true).then((u) => current && setUrl(u), (e) => current && setError(messageOf(e)));
    return () => { current = false; };
  }, [fileRef, filePage]);
  const unreadable = t("file.image_failed");
  if (error || url === null) return renderError(error || unreadable);
  if (url === undefined) return <div className="fp-state"><Loader2 size={15} className="spin" /> {t("file.reading")}</div>;
  return (
    <div className={`fp-picture${actual ? " actual" : ""}`}>
      <img src={url} alt={file.name} draggable={false} onError={() => setError(unreadable)} onClick={() => setActual(!actual)} title={actual ? t("file.fit") : t("file.actual")} />
    </div>
  );
}

/** The right-hand panel for a file the conversation named: a text file's text (a Markdown file as a document, with the source a
 *  click away; the lines the reference named marked), the pages of a PDF, a picture, and the other ways to open the file. */
export function FilePanel() {
  const panel = useStore((s) => s.filePanel);
  const session = useStore(currentSession);
  const close = useStore((s) => s.closeFile);
  const openFile = useStore((s) => s.openFile);
  const copyPath = useStore((s) => s.copyPath);
  // (null: not chosen yet. A reference to lines is about the lines of the source, so a Markdown file opens as source then.)
  const [chosen, setSource] = useState<boolean | null>(null);
  const shown = !!panel && !!session && session.id === panel.sessionId;
  useEffect(() => setSource(null), [panel?.ref]);
  const source = chosen ?? !!panel?.file?.line;
  useEffect(() => {
    if (!shown) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector(".menu") && close();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [shown, close]);
  const [navigation, setNavigation] = useState<{ start?: string; url: string }>();
  const start = panel?.webUrl;
  const onNavigate = useCallback((url: string) => setNavigation({ start, url }), [start]);
  if (!panel || !shown) return null;
  const webUrl = start && (navigation?.start === start ? navigation.url : start);
  const file = panel.file;
  const kind = file?.kind;
  const office = kind === "word" || kind === "sheet" || kind === "slides" ? kind : null;
  const title = webUrl ? new URL(webUrl).host : file?.name ?? panel.ref.replace(/:\d+(-\d+)?$/, "").split(/[\\/]/).pop() ?? panel.ref;
  const renderError = (message: DisplayMessage) => (
    <div className="fp-state fp-error" role="alert">
      <div><Message value={message} /></div>
      <div className="fp-actions">
        <button type="button" className="btn small" onClick={() => openFile(panel.ref, "default")}>{t("file.open_default")}</button>
        <button type="button" className="btn small" onClick={() => openFile(panel.ref, "reveal")}>{t("file.reveal")}</button>
      </div>
    </div>
  );
  return (
    <aside className="filepanel" aria-label={t("file.title", { name: title })}>
      <header className="fp-head">
        <FileText size={16} className="fp-icon" />
        <div className="fp-title">
          <div className="fp-name selectable">{title}</div>
          {(file || webUrl) && (
            <div className="fp-dir selectable" title={webUrl ?? file?.path}>
              {webUrl ?? file?.dir}
            </div>
          )}
        </div>
        <button type="button" className="icon-btn sm" title={t("file.open_default")} aria-label={t("file.open_default")} onClick={() => openFile(webUrl ?? panel.ref, "default")}>
          <ExternalLink size={15} />
        </button>
        {!webUrl && <>
          <button type="button" className="icon-btn sm" title={t("file.choose_more")} aria-label={t("file.choose")} onClick={() => openFile(panel.ref, "choose")}>
            <AppWindow size={15} />
          </button>
          <button type="button" className="icon-btn sm" title={t("file.reveal")} aria-label={t("file.reveal")} onClick={() => openFile(panel.ref, "reveal")}>
            <FolderOpen size={15} />
          </button>
          <button type="button" className="icon-btn sm" title={t("file.copy_path")} aria-label={t("file.copy_path")} onClick={() => copyPath(panel.ref)}>
            <ClipboardCopy size={15} />
          </button>
        </>}
        <button type="button" className="icon-btn sm" title={t("file.close")} aria-label={t("file.close_panel")} onClick={close}>
          <X size={15} />
        </button>
      </header>
      {file && !office && kind !== "video" && (
        <div className="fp-facts">
          <span>
            {file.kind === "pdf" ? t("file.pages", { count: file.pages.length.toLocaleString(), size: size(file.size) }) : file.kind === "html" ? t("file.web", { size: size(file.size) }) : file.kind === "image" ? size(file.size) : t("file.lines", { count: file.lines.toLocaleString(), size: size(file.size), encoding: file.encoding })}
          </span>
          {file.line && (
            <span>
              {t("file.line", { range: file.lineEnd ? `${file.line}–${file.lineEnd}` : file.line })}
            </span>
          )}
          {file.markdown && (
            <button type="button" className="linkbtn" onClick={() => setSource(!source)}>
              {source ? t("file.document") : t("file.source")}
            </button>
          )}
        </div>
      )}
      {file?.truncated && <div className="fp-note">{t("file.truncated")}</div>}
      <div className="fp-body">
        {panel.status === "loading" && (
          <div className="fp-state">
            <Loader2 size={15} className="spin" /> {t("file.reading")}
          </div>
        )}
        {panel.status === "error" && renderError(panel.error ?? t("file.failed"))}
        {(start || file?.previewUrl) && <WebPreview key={`${panel.sessionId}:${panel.ref}`} src={(start ?? file?.previewUrl)!} local={!start} onNavigate={onNavigate} />}
        {file?.kind === "html" && !file.previewUrl && renderError(t("file.web_failed"))}
        {office && file && <OfficePreview key={`${panel.sessionId}:${panel.ref}:${file.path}`} kind={office} fileRef={panel.ref} size={size(file.size)} renderError={renderError} />}
        {file?.kind === "video" && <MediaPreview key={`${panel.sessionId}:${panel.ref}:${file.path}`} sessionId={panel.sessionId} fileRef={panel.ref} size={size(file.size)} renderError={renderError} />}
        {file?.kind === "pdf" && <Pdf key={file.path} file={file} fileRef={panel.ref} />}
        {file?.kind === "image" && <Picture key={`${panel.sessionId}:${panel.ref}:${file.path}`} file={file} fileRef={panel.ref} renderError={renderError} />}
        {file?.kind === "text" && (file.markdown && !source ? <div className="fp-doc"><Markdown source={file.text} /></div> : <Code file={file} />)}
      </div>
    </aside>
  );
}

/** The menu of a path in the conversation, opened by a right click. */
export function PathMenuHost() {
  const menu = useStore((s) => s.pathMenu);
  const hide = useStore((s) => s.hidePathMenu);
  const openFile = useStore((s) => s.openFile);
  const copyPath = useStore((s) => s.copyPath);
  if (!menu) return null;
  const items: MenuItem[] = [
    { id: "panel", label: t("file.right"), icon: <FileText size={14} />, onSelect: () => openFile(menu.ref, "panel") },
    { id: "default", label: t("file.open_default"), shortcut: t("file.ctrl_click"), icon: <ExternalLink size={14} />, onSelect: () => openFile(menu.ref, "default") },
    { id: "choose", label: t("file.choose_more"), icon: <AppWindow size={14} />, onSelect: () => openFile(menu.ref, "choose") },
    { id: "reveal", label: t("file.reveal"), icon: <FolderOpen size={14} />, onSelect: () => openFile(menu.ref, "reveal") },
    { id: "sep", separator: true },
    { id: "copy", label: t("file.copy_path"), icon: <ClipboardCopy size={14} />, onSelect: () => copyPath(menu.ref) },
  ];
  return <Menu items={items} anchor={{ x: menu.x, y: menu.y }} onClose={hide} minWidth={210} />;
}
