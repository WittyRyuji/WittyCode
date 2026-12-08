// Serve only opaque, live media leases from Python, never paths or generic file reads.
import { protocol, type Session } from "electron";
import type { ServiceClient } from "./serviceClient";

const scheme = "witty-media";
const url = /^witty-media:\/\/video\/([a-f0-9]{48})$/;
const chunkBytes = 256 * 1024; // Match desktop.ui.video_files.

protocol.registerSchemesAsPrivileged([{ scheme, privileges: {
  standard: true, secure: true, corsEnabled: true, stream: true,
} }]);

function bounds(value: string | null, size: number): [number, number] | null {
  if (value === null) return [0, size - 1];
  const match = /^bytes=(\d*)-(\d*)$/.exec(value);
  if (!match || (!match[1] && !match[2])) return null;
  const first = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
  const last = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1;
  return Number.isSafeInteger(first) && Number.isSafeInteger(last) && first <= last && first < size
    ? [first, last] : null;
}

export function installVideoProtocol(profile: Session, service: ServiceClient): () => void {
  profile.protocol.handle(scheme, async request => {
    const key = url.exec(request.url)?.[1];
    if (key === undefined || (request.method !== "GET" && request.method !== "HEAD")) {
      return new Response(null, { status: 404 });
    }
    const description = await service.call("media.describe", { key }).catch(() => null) as
      { size: number; mime: string } | null;
    if (!description || !Number.isSafeInteger(description.size) || description.size <= 0) {
      return new Response(null, { status: 404 });
    }
    const { size, mime } = description;
    const range = request.headers.get("range");
    const result = bounds(range, size);
    const headers = new Headers({
      "Accept-Ranges": "bytes", "Cache-Control": "no-store", "Content-Type": mime,
      "Access-Control-Allow-Origin": "*", "X-Content-Type-Options": "nosniff",
    });
    if (!result) {
      headers.set("Content-Range", `bytes */${size}`);
      return new Response(null, { status: 416, headers });
    }
    let [start, end] = result;
    if (range !== null) headers.set("Content-Range", `bytes ${start}-${end}/${size}`);
    headers.set("Content-Length", String(end - start + 1));
    let cancelled = false;
    const body = request.method === "HEAD" ? null : new ReadableStream<Uint8Array>({
      async pull(controller) {
        const length = Math.min(chunkBytes, end - start + 1);
        try {
          const reply = await service.call("media.read", { key, start, length }) as { data: string } | null;
          if (cancelled) return;
          const bytes = reply && Buffer.from(reply.data, "base64");
          if (!bytes || bytes.length !== length) throw new Error("Media descriptor closed or truncated");
          controller.enqueue(bytes);
          start += length;
          if (start > end) controller.close();
        } catch (error) {
          if (!cancelled) controller.error(error);
        }
      },
      cancel() { cancelled = true; },
    });
    return new Response(body, { status: range === null ? 200 : 206, headers });
  });
  return () => profile.protocol.unhandle(scheme);
}
