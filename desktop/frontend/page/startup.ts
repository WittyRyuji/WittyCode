// Project a first snapshot before its session deltas. Window controls work while the page is loading.
type Receive = (name: string, payload: unknown) => void;

export async function initializePage<T>(page: {
  listen: (receive: Receive) => void;
  load: () => Promise<T>;
  snapshot: (value: T) => void;
  deliver: Receive;
  ready: () => void;
  failed: (error: unknown) => void;
}): Promise<void> {
  let pending: [string, unknown][] | null = [];
  let stopped = false;
  const stop = (error: unknown) => {
    if (stopped) return;
    stopped = true;
    if (pending) page.failed(error);
    pending = null;
  };
  try {
    page.listen((name, payload) => {
      if (name === "host.disconnected") {
        stop(new Error((payload as { text: string }).text));
        page.deliver(name, payload);
      } else if (name === "closeRequested" || name === "window") page.deliver(name, payload);
      else if (!stopped) {
        if (pending && (name === "session" || name === "turns")) pending.push([name, payload]);
        else page.deliver(name, payload);
      }
    });
    if (stopped) return;
    const snapshot = await page.load();
    if (stopped) return;
    page.snapshot(snapshot);
    if (stopped) return;
    for (const [name, payload] of pending) {
      if (stopped) return;
      page.deliver(name, payload);
    }
    if (!stopped) {
      pending = null;
      page.ready();
    }
  } catch (error) {
    stop(error);
  }
}
