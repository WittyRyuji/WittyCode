// The host uses the same append/rotation implementation and OS lock even after the service dies.
// Only stable reason codes cross this boundary: never pass stderr, provider replies or Error.message.
import { execFile } from "node:child_process";

export type HostErrorReason = "app.host.disconnected" | "app.host.start_failed";

export function writeHostError(python: string, settings: string, reason: HostErrorReason): Promise<void> {
  return new Promise((resolve, reject) => {
    execFile(python, ["-B", "-m", "core.error.log", "--settings", settings, "--reason", reason],
      { windowsHide: true }, error => error ? reject(error) : resolve());
  });
}
