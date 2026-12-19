import type { DisplayMessage, ErrorPayload } from "../../types";
import { CallError } from "../transport.ts";

export function messageOf(error: unknown): DisplayMessage {
  if (error instanceof CallError && error.payload) return error.payload;
  return error instanceof Error ? error.message : String(error);
}

/** Import rows carry the three fields alongside the source or item, not in the command envelope. */
export function importMessage({ ErrorCode, ErrorMsg, ErrorDetail }: Partial<ErrorPayload>, text: string): DisplayMessage {
  return ErrorCode !== undefined && ErrorMsg !== undefined && ErrorDetail !== undefined
    ? { ErrorCode, ErrorMsg, ErrorDetail } : text;
}
