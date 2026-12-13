import type { CSSProperties } from "react";
import { AGENT_STATE } from "../lib/agentTeam";
import { DRAGON_FPS, DRAGON_SIZE, dragonColours, dragonFrames, type DragonIdentity, type DragonPalette, type DragonStatus } from "../lib/dragonSprites";

const sheets = new Map<string, { url: string; count: number }>();

function sheetOf(identity: DragonIdentity, palette: DragonPalette, status: DragonStatus) {
  const key = `${identity}:${status === "stopped" ? "grey" : palette}:${status}`;
  const cached = sheets.get(key);
  if (cached) return cached;
  const frames = dragonFrames(identity, status);
  // Encode the source rows directly: a failed canvas export can otherwise cache an empty image for a whole role.
  const colours = dragonColours(palette, status);
  const paths = { K: "", B: "", L: "", A: "" };
  frames.forEach((frame, i) => frame.forEach((row, y) => {
    for (const run of row.matchAll(/([KBLA])\1*/g)) {
      const width = run[0].length;
      paths[run[1] as keyof typeof paths] += `M${i * DRAGON_SIZE + run.index} ${y}h${width}v1h-${width}Z`;
    }
  }));
  const width = DRAGON_SIZE * frames.length;
  const shapes = Object.entries(paths).map(([key, d]) => d && `<path fill="${colours[key as keyof typeof colours]}" d="${d}"/>`).join("");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${DRAGON_SIZE}" shape-rendering="crispEdges">${shapes}</svg>`;
  const sheet = { url: `data:image/svg+xml;base64,${btoa(svg)}`, count: frames.length };
  sheets.set(key, sheet);
  return sheet;
}

export function DragonSprite({ identity, palette, status, scale }: { identity: DragonIdentity; palette: DragonPalette; status: DragonStatus; scale: 2 | 3 }) {
  const { url, count } = sheetOf(identity, palette, status);
  const size = DRAGON_SIZE * scale;
  const style = {
    "--dragon-size": `${size}px`,
    "--dragon-strip": `${size * count}px`,
    "--dragon-frames": count,
    "--dragon-time": `${count / DRAGON_FPS}s`,
    backgroundImage: `url(${url})`,
  } as CSSProperties;
  return <span className={`dragon-sprite${count > 1 ? " playing" : ""}`} style={style} role="img" aria-label={AGENT_STATE[status].text} />;
}
