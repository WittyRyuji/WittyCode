import { t } from "./locale.ts";
import type { VideoInfo } from "../../protocol";

const sourcePattern = /^witty-media:\/\/video\/[a-f0-9]{48}$/;
const unavailable = () => t("video.unavailable");

export type NativeVideo = { element: HTMLVideoElement; info: VideoInfo; close: () => void };

/** Prepare a paused element; poster requests are silent and dispose of the decoder immediately. */
export async function prepareVideo(source: string, width: number,
  { signal, poster = false }: { signal?: AbortSignal; poster?: boolean } = {}): Promise<NativeVideo> {
  if (!sourcePattern.test(source) || signal?.aborted) throw new Error(unavailable());
  const element = document.createElement("video");
  element.preload = "auto";
  element.playsInline = true;
  element.disablePictureInPicture = true;
  element.disableRemotePlayback = true;
  element.setAttribute("aria-hidden", "true");
  element.crossOrigin = "anonymous"; // Required when drawing the first frame onto a canvas.
  element.muted = true;
  const close = () => {
    element.remove();
    element.removeAttribute("src");
    element.load();
  };
  try {
    await new Promise<void>((resolve, reject) => {
      const finish = (success = false) => {
        clearTimeout(timer);
        element.removeEventListener("loadeddata", ready);
        element.removeEventListener("error", failed);
        signal?.removeEventListener("abort", failed);
        if (success) resolve(); else reject(new Error(unavailable()));
      };
      const ready = () => finish(true);
      const failed = () => finish();
      const timer = window.setTimeout(failed, 9000);
      element.addEventListener("loadeddata", ready);
      element.addEventListener("error", failed);
      signal?.addEventListener("abort", failed);
      element.src = source;
    });
    const { videoWidth, videoHeight } = element;
    if (videoWidth <= 0 || videoHeight <= 0 || signal?.aborted) throw new Error(unavailable());
    let frame = "";
    if (poster) {
      const scale = Math.min(1, width / videoWidth, 1280 / videoHeight);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(videoWidth * scale));
      canvas.height = Math.max(1, Math.round(videoHeight * scale));
      const context = canvas.getContext("2d");
      if (!context) throw new Error(unavailable());
      context.drawImage(element, 0, 0, canvas.width, canvas.height);
      frame = canvas.toDataURL("image/jpeg", 0.85);
    }
    const duration = Number.isFinite(element.duration) ? Math.round(element.duration * 1000) : 0;
    // Read the selected audio track without starting playback or retaining capture tracks.
    const media = element as HTMLVideoElement & { captureStream?: () => MediaStream };
    const captured = media.captureStream?.();
    const hasAudio = captured ? captured.getAudioTracks().length > 0 : true;
    captured?.getTracks().forEach(track => track.stop());
    const info = { duration, width: videoWidth, height: videoHeight, frame,
      videoCodec: "", audioCodec: "", hasAudio, seekable: duration > 0 };
    if (poster) close();
    return { element, info, close };
  } catch {
    close();
    throw new Error(unavailable());
  }
}
