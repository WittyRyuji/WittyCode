import { t } from "../../lib/locale";
import { useCallback, useEffect, useRef, useState } from "react";
import { Play } from "lucide-react";
import type { DisplayMessage } from "../../../types";
import { Message } from "../Message";
import { messageOf } from "../../lib/errors";
import { INLINE_IMAGE_DATA } from "../../lib/inlineMedia";
import { prepareVideo } from "../../lib/nativeVideo";
import { useStore } from "../../store";
import { MediaPreview, videoWidth, VIDEO_FRAME } from "../MediaPreview";
import { useImageMenu } from "../ImageMenu";

type Props = { sessionId: string; path: string; label: string };
const errorText = (message: DisplayMessage) => <span className="inline-media-error" role="status"><Message value={message} /></span>;
let posterQueue = Promise.resolve();

/** The decoded byte count of a `data:` URI's base64 payload, for the lightbox's caption line. */
function dataBytes(url: string): number {
  const b64 = url.slice(url.indexOf(",") + 1);
  return Math.floor(b64.length / 4) * 3 - (b64.endsWith("==") ? 2 : b64.endsWith("=") ? 1 : 0);
}

function useVisibleMedia<T>(load: (node: HTMLSpanElement, signal: AbortSignal) => Promise<T>, serial = false) {
  const box = useRef<HTMLSpanElement>(null);
  const [result, setResult] = useState<{ data: T } | { error: DisplayMessage }>();
  useEffect(() => {
    const node = box.current;
    if (!node) return;
    const scope = new AbortController();
    let current = true, visible = false, queued = false, started = false;
    const request = async () => {
      queued = false;
      if (!current || !visible) return;
      started = true;
      watcher.disconnect();
      try {
        const data = await load(node, scope.signal);
        if (current) setResult({ data });
      } catch (error) {
        if (current) setResult({ error: messageOf(error) });
      }
    };
    const watcher = new IntersectionObserver((entries) => {
      visible = entries[entries.length - 1]?.isIntersecting ?? false;
      if (!visible || started || queued) return;
      queued = true;
      // Don't send a backlog of poster RPCs for items that could have scrolled away by their turn.
      if (serial) posterQueue = posterQueue.then(request);
      else void request();
    });
    watcher.observe(node);
    return () => { current = false; scope.abort(); watcher.disconnect(); };
  }, [load, serial]);
  return { box, result, setResult };
}

export function InlinePicture({ sessionId, path, label }: Props) {
  const read = useStore((s) => s.inlineImage);
  const openLightbox = useStore((s) => s.openLightbox);
  const load = useCallback(async () => {
    const image = await read(sessionId, path);
    if (!INLINE_IMAGE_DATA.test(image.url) || (image.animation &&
      (!image.url.startsWith("data:image/png;base64,") || !image.animation.startsWith("data:image/gif;base64,")))) {
      return null;
    }
    return image;
  }, [read, sessionId, path]);
  const { box, result, setResult } = useVisibleMedia(load);
  const [started, setStarted] = useState(false);
  const image = result && "data" in result ? result.data : undefined;
  const { show, menu } = useImageMenu();
  const picture = image && <img src={(started && image.animation) || image.url} alt={label} draggable={false}
    onContextMenu={show} onError={() => setResult({ data: null })} />;
  const surface = image && <button type="button" className="inline-zoom" title={t("transcript.zoom", { label })} onClick={(e) => {
    const img = e.currentTarget.querySelector("img");
    const url = image.animation ?? image.url;
    openLightbox({ id: `inline:${path}`, kind: "image", name: label, url, size: dataBytes(url),
      width: img?.naturalWidth, height: img?.naturalHeight });
  }}>{picture}</button>;
  const action = t("transcript.play_gif", { label });
  return <span className="inline-media inline-picture" ref={box} title={path}>
    {menu}
    {image?.animation ? <span className="inline-gif">
      {surface}
      {!started && <button type="button" className="inline-gif-toggle" aria-label={action} title={action} onClick={() => setStarted(true)}>
        <Play size={19} aria-hidden="true" />
      </button>}
    </span> : surface ?? <><span className="inline-media-label">{label}</span>{result && errorText("error" in result ? result.error : t("transcript.preview_image"))}</>}
  </span>;
}

export function InlineVideo({ sessionId, path, label }: Props) {
  const read = useStore((s) => s.inlineVideoPoster);
  const load = useCallback(async (node: HTMLSpanElement, signal: AbortSignal) => {
    const width = videoWidth(node);
    const opened = await read(sessionId, path, width);
    const poster = "source" in opened ? (await prepareVideo(opened.source, width, { signal, poster: true })).info : opened;
    if (!poster.frame.startsWith(VIDEO_FRAME)) return null;
    return poster;
  }, [read, sessionId, path]);
  const { box, result } = useVisibleMedia(load, true);
  return <span className="inline-media inline-video" ref={box} title={path}>
    {result && "data" in result && result.data ? <MediaPreview sessionId={sessionId} fileRef={path} label={label} poster={result.data} renderError={errorText} /> :
      <><span className="inline-media-label">{label}</span>{result && errorText("error" in result ? result.error : t("transcript.preview_video"))}</>}
  </span>;
}
