import type { Nodes, RootContent } from "mdast";
import { findAndReplace } from "mdast-util-find-and-replace";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { chatPaths, webAddress } from "./pathref.ts";

// GFM recognizes ordinary websites, but not a developer's bare localhost:port address.
const loopbackLinks = () => (tree: Parameters<typeof findAndReplace>[0]) => {
  const address = /(?<![\w@./:-])(?:https?:\/\/)?(?:localhost|127\.0\.0\.1|\[::1\]):\d+(?:[/?#][^\s<>"'`()，。；！？]*)?/gi;
  findAndReplace(tree, [address, (text: string) => {
    const url = webAddress(text);
    return url ? { type: "link", url, children: [{ type: "text", value: text }] } : false;
  }], { ignore: ["link", "linkReference"] });
};

function proseLinks(streaming: boolean) {
  return () => (tree: Nodes) => {
    function walk(node: Nodes, linked = false) {
      if (linked && node.type === "inlineCode") node.data = { hProperties: { className: ["linked-code"] } };
      if (!("children" in node)) return;
      const inLink = linked || node.type === "link" || node.type === "linkReference";
      node.children = node.children.flatMap((child): RootContent[] => {
        if (inLink || child.type !== "text") {
          walk(child, inLink);
          return [child];
        }
        const tail = streaming && child.position?.end.offset === tree.position?.end.offset;
        return chatPaths(child.value, tail).map(part => typeof part === "string"
          ? { type: "text", value: part }
          : { type: "text", value: part.path, data: { hName: "span", hProperties: { className: ["chat-path"] } } });
      });
    }
    walk(tree);
  };
}

export const plugins = [remarkGfm, remarkMath, loopbackLinks];
export const chatPlugins = [remarkGfm, remarkMath, proseLinks(false), loopbackLinks];
export const streamingPlugins = [remarkGfm, remarkMath, proseLinks(true), loopbackLinks];
