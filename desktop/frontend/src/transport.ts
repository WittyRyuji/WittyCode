// The live page calls named operations on the sandboxed Electron preload.
export interface Transport {
  call<T>(method: string, params?: object): Promise<T>;
  onEvent(cb: (name: string, payload: unknown) => void): void;
}

export type ErrorPayload = { ErrorCode: number; ErrorMsg: string; ErrorDetail: string };
export type DesktopReply = { ok: true; value: unknown } | { ok: false; error: string | ErrorPayload };

/** A call the host or service refused, or that did not return a reply before its deadline. */
export class CallError extends Error {
  override name = "CallError";
  readonly payload?: ErrorPayload;

  constructor(error: string | ErrorPayload) {
    super(typeof error === "string" ? error : `[${error.ErrorCode}] ${error.ErrorMsg}`);
    if (typeof error !== "string") this.payload = error;
  }
}

/** A plain design preview has no desktop host. */
export interface DesktopBridge {
  readonly buildId?: string;
  commands: Readonly<Record<string, (params: object) => Promise<DesktopReply>>>;
  onEvent(listener: (name: string, payload: unknown) => void): () => void;
}

declare global {
  interface Window {
    wittycode?: DesktopBridge;
  }
}

export const CALL_TIMEOUT_MS = 120_000;
const WAITS_FOR_USER = new Set([
  "devin.login", "chatgpt.login", "connectors.login", "project.add", "attachments.pick", "sounds.pick",
]);

export class ElectronTransport implements Transport {
  private readonly desktop: DesktopBridge;

  constructor(desktop: DesktopBridge) {
    this.desktop = desktop;
  }

  async call<T>(method: string, params: object = {}): Promise<T> {
    if (!Object.hasOwn(this.desktop.commands, method)) throw new CallError(`没有这个桌面操作：${method}`);
    const reply = this.desktop.commands[method](params).then(response => {
      if (!response.ok) throw new CallError(response.error);
      return response.value as T;
    });
    // Sending or switching an open model can compact first; sign-ins and dialogs wait for the user.
    if (WAITS_FOR_USER.has(method) || method === "session.send" || method === "fusion.changeMain"
        || (method === "session.choose" && "id" in params && "field" in params && params.field === "model")) {
      return await reply;
    }
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new CallError(`WittyCode 后台 ${CALL_TIMEOUT_MS / 1000} 秒没有回应（${method}）。`)),
          CALL_TIMEOUT_MS);
      });
      // An expired UI request may already have committed in the service. Never resend it here.
      return await Promise.race([reply, timeout]);
    } finally {
      clearTimeout(timer);
    }
  }

  onEvent(cb: (name: string, payload: unknown) => void): void {
    this.desktop.onEvent((name, payload) => {
      try { cb(name, payload); }
      catch (error) { console.error(`handling the "${name}" event failed`, error); }
    });
  }
}
