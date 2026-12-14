// Main-process only. A client belongs to one child and never reuses a request on a new pipe.
import type { EventEmitter } from "node:events";
import type { Readable, Writable } from "node:stream";
import { TextDecoder } from "node:util";

const MAX_FRAME = 280 * 1024 * 1024;
const MAX_CALLS = 128;
const utf8 = new TextDecoder("utf-8", { fatal: true });
type EventSink = (name: string, payload: unknown) => void;
type HostAction = (method: string, params: unknown) => Promise<unknown>;
type Pending = { resolve: (value: unknown) => void; reject: (reason: Error) => void };
type ErrorPayload = { ErrorCode: number; ErrorMsg: string; ErrorDetail: string };

function errorPayload(value: unknown): value is ErrorPayload {
  return value !== null && typeof value === "object" && "ErrorCode" in value && Number.isInteger(value.ErrorCode)
    && "ErrorMsg" in value && typeof value.ErrorMsg === "string"
    && "ErrorDetail" in value && typeof value.ErrorDetail === "string";
}

export type HostReason = "app.host.disconnected" | "app.host.frame" | "app.host.invalid" | "app.host.size"
  | "app.command.failed" | "app.command.busy";

export class HostError extends Error {
  readonly reason: HostReason;

  constructor(reason: HostReason) {
    super(reason);
    this.reason = reason;
  }
}

export class ServiceError extends Error {
  readonly payload: ErrorPayload;

  constructor(payload: ErrorPayload) {
    super(`[${payload.ErrorCode}] ${payload.ErrorMsg}`);
    this.payload = payload;
  }
}

export type ServicePipe = Pick<EventEmitter, "on" | "once"> & {
  stdin: Writable; stdout: Readable; stderr: Readable;
};

export class ServiceClient {
  private readonly child: ServicePipe;
  private readonly publish: EventSink;
  private readonly notify: (reason: HostReason) => void;
  private readonly hostAction: HostAction;
  private hostSequence = 0;
  private readonly pending = new Map<number, Pending>();
  private sequence = 0;
  private closed = false;
  private header = Buffer.alloc(4);
  private body: Buffer | null = null;
  private offset = 0;

  constructor(child: ServicePipe, publish: EventSink, notify: (reason: HostReason) => void, hostAction: HostAction) {
    this.child = child;
    this.publish = publish;
    this.notify = notify;
    this.hostAction = hostAction;
    const lost = () => this.disconnect("app.host.disconnected");
    child.on("error", lost);
    child.once("close", lost);
    child.stdin.on("error", lost);
    child.stdout.on("error", lost);
    child.stdout.once("end", lost);
    child.stdout.on("data", (chunk: Buffer) => {
      try { this.receive(chunk); } catch { this.disconnect("app.host.frame"); }
    });
    // Drain diagnostics, but never send process output (potentially private) to the page.
    child.stderr.resume();
  }

  call(method: string, params: object = {}): Promise<unknown> {
    if (this.closed) return Promise.reject(new HostError("app.host.disconnected"));
    if (this.pending.size >= MAX_CALLS) return Promise.reject(new HostError("app.command.busy"));
    const id = ++this.sequence;
    return new Promise((resolve, reject) => {
      const data = Buffer.from(JSON.stringify({ kind: "call", id, method, params }));
      if (data.length > MAX_FRAME) throw new HostError("app.host.size");
      if (this.child.stdin.writableLength + data.length > MAX_FRAME) throw new HostError("app.command.busy");
      this.pending.set(id, { resolve, reject });
      this.send(data);
    });
  }

  close(): void {
    this.disconnect("app.host.disconnected", false);
  }

  private disconnect(reason: HostReason, unexpected = true): void {
    if (this.closed) return;
    this.closed = true;
    this.body = null;
    for (const waiter of this.pending.values()) waiter.reject(new HostError(reason));
    this.pending.clear();
    this.child.stdin.end(); // EOF lets the service cancel calls and shut its engines down.
    if (unexpected) this.notify(reason);
  }

  private send(data: Buffer): void {
    const header = Buffer.alloc(4);
    header.writeUInt32BE(data.length);
    try {
      this.child.stdin.write(header);
      this.child.stdin.write(data);
    } catch {
      this.disconnect("app.host.disconnected");
    }
  }

  private async answerHost(id: number, method: string, params: unknown): Promise<void> {
    let reply: object;
    try {
      reply = { kind: "hostReply", id, ok: true, payload: await this.hostAction(method, params) ?? null };
    } catch {
      reply = { kind: "hostReply", id, ok: false, payload: "app.command.failed" };
    }
    if (!this.closed) this.send(Buffer.from(JSON.stringify(reply)));
  }

  private receive(chunk: Buffer): void {
    for (let start = 0; !this.closed && start < chunk.length;) {
      const target = this.body ?? this.header;
      const copied = chunk.copy(target, this.offset, start, start + target.length - this.offset);
      start += copied;
      this.offset += copied;
      if (this.offset !== target.length) continue;
      this.offset = 0;
      if (!this.body) {
        const size = this.header.readUInt32BE();
        if (size === 0 || size > MAX_FRAME) throw new Error("Invalid frame length");
        this.body = Buffer.allocUnsafe(size);
      } else {
        const msg = JSON.parse(utf8.decode(this.body));
        this.body = null;
        if (msg.kind === "event" && typeof msg.name === "string" && Object.hasOwn(msg, "payload")) {
          this.publish(msg.name, msg.payload);
        } else if (msg.kind === "reply" && Number.isSafeInteger(msg.id) && typeof msg.ok === "boolean"
            && Object.hasOwn(msg, "payload") && (msg.ok || typeof msg.payload === "string" || errorPayload(msg.payload))) {
          const waiter = this.pending.get(msg.id);
          if (!waiter) throw new Error("Unknown reply");
          this.pending.delete(msg.id);
          if (msg.ok) waiter.resolve(msg.payload);
          else waiter.reject(errorPayload(msg.payload) ? new ServiceError(msg.payload) : new HostError("app.command.failed"));
        } else if (msg.kind === "hostNotify" && typeof msg.method === "string") {
          void this.hostAction(msg.method, msg.params).catch(() => this.publish("notice", { reason: "app.command.failed" }));
        } else if (msg.kind === "hostCall" && typeof msg.method === "string" && Number.isSafeInteger(msg.id) && msg.id > this.hostSequence) {
          this.hostSequence = msg.id;
          void this.answerHost(msg.id, msg.method, msg.params);
        } else throw new Error("Invalid frame");
      }
    }
  }
}
