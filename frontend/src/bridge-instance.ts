// Use the Electron preload in the live app and the in-memory bridge in the design review.
import type { Bridge } from "../../desktop/frontend/bridge";
import { liveBridge } from "./liveBridge";
import { mockBridge } from "./mock/bridge";
import { LIVE } from "./mode";

export const bridge: Bridge = LIVE ? liveBridge : mockBridge;
