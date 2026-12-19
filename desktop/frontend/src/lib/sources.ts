import type { BackendRegistry, BackendSource, Engine } from "../../types";
import { readBackendRegistry } from "../../build/backend-sources.mjs";

declare const __BACKEND_SOURCES__: BackendRegistry;

let registry: BackendRegistry = typeof __BACKEND_SOURCES__ !== "undefined" ? __BACKEND_SOURCES__ : readBackendRegistry();

export function installBackendRegistry(value: BackendRegistry): void {
  registry = value;
}

export const backendRegistry = (): BackendRegistry => registry;
export const ownEngine = (): Engine => registry.ownEngine;
/** Only engine fields accept the old id. Source ids and historical author records are not rewritten. */
export const runtimeEngine = (engine: Engine): Engine => engine === "chatgpt" ? ownEngine() : engine;
export const memoryEngines = (): Engine[] => [...new Set(registry.sources.map((source) => source.engine))];
export const memoryAuthor = (engine: string): string => registry.memoryAuthors[engine] ?? engine;
export const runtimeSource = (engine: Engine): BackendSource | undefined => registry.sources.find((source) => source.engine === runtimeEngine(engine));

export function sourceOf(value: string): BackendSource | undefined {
  return registry.sources.filter((source) => value === source.id || value === source.prefix.replace(/:$/, "") || value.startsWith(source.prefix))
    .sort((a, b) => b.prefix.length - a.prefix.length)[0];
}
