import { useEffect, useRef, useState } from "react";

/** The element follows the inspector's DOM bounds (including splitters, menus and dialogs).
 * Its document, storage and permissions belong to a sandboxed guest, not to this React page. */
export function WebPreview({ src, local, onNavigate }: { src: string; local: boolean; onNavigate: (url: string) => void }) {
  const mount = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const guest = document.createElement("webview");
    if (!("getWebContentsId" in guest)) {
      setError("网页预览需要桌面窗口。也可以用默认程序打开。");
      return;
    }
    const failed = (e: Event) => {
      const { isMainFrame, errorCode, errorDescription } = e as Event & { isMainFrame: boolean; errorCode: number; errorDescription: string };
      if (isMainFrame && errorCode !== -3) setError(`网页未能加载：${errorDescription}`);
    };
    const navigated = (e: Event) => {
      const { url, isMainFrame } = e as Event & { url: string; isMainFrame?: boolean };
      if (isMainFrame === false) return;
      setError("");
      if (!local && /^https?:\/\//i.test(url)) onNavigate(url);
    };
    guest.addEventListener("did-fail-load", failed);
    guest.addEventListener("did-navigate", navigated);
    guest.addEventListener("did-navigate-in-page", navigated);
    guest.setAttribute("partition", local ? "wittycode-html" : "wittycode-web");
    guest.setAttribute("src", src);
    mount.current?.append(guest);
    return () => { guest.remove(); };
  }, [src, local, onNavigate]);
  return <>
    {error && <div className="fp-state fp-error" role="alert">{error}</div>}
    <div className="fp-web" ref={mount} style={error ? { display: "none" } : undefined} />
  </>;
}
