// Tiny markdown subset for answers: paragraphs, numbered/bullet lists, **bold**, [p. N] citations.
// Produces plain data (no HTML strings), so model output can never inject markup.

export type Inline = { kind: "text"; text: string } | { kind: "bold"; text: string } | { kind: "cite"; page: number };
export type ListItem = { n: number; inlines: Inline[]; children: Inline[][] };
export type Block = { kind: "p"; inlines: Inline[] } | { kind: "ol" | "ul"; items: ListItem[] };

const CITE = /[\[【](?:p|pp|page)\.?\s*([\d,\s–\-]+)[\]】]/gi; // some models use 【】

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  const pushText = (t: string) => {
    // bold inside plain text
    const parts = t.split(/\*\*(.+?)\*\*/g);
    parts.forEach((p, i) => {
      if (!p) return;
      out.push(i % 2 ? { kind: "bold", text: p } : { kind: "text", text: p });
    });
  };
  let last = 0;
  for (const m of text.matchAll(CITE)) {
    pushText(text.slice(last, m.index));
    const nums = m[1].split(/[,\s–\-]+/).filter(Boolean).map(Number).filter((n) => Number.isFinite(n) && n > 0);
    // "[p. 30-32]" -> 30, 31, 32 (short ranges only)
    const range = /[–\-]/.test(m[1]) && nums.length === 2 && nums[1] > nums[0] && nums[1] - nums[0] <= 5;
    const pages = range ? Array.from({ length: nums[1] - nums[0] + 1 }, (_, k) => nums[0] + k) : nums;
    pages.forEach((page) => out.push({ kind: "cite", page }));
    last = (m.index ?? 0) + m[0].length;
  }
  pushText(text.slice(last));
  return out;
}

export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const indented = /^(\s{2,}|\t)/.test(raw);
    const ol = line.match(/^(\d+)[.)]\s+(.*)/);
    const ul = line.match(/^[-*•]\s+(.*)/);
    const prev = blocks[blocks.length - 1];
    const prevList = prev && prev.kind !== "p" ? prev : null;

    // an indented bullet or number under a list item becomes a sub-point of that item
    if ((ol || ul) && indented && prevList) {
      prevList.items[prevList.items.length - 1].children.push(parseInline(ol ? ol[2] : ul![1]));
      continue;
    }
    if (ol) {
      const item = { n: Number(ol[1]), inlines: parseInline(ol[2]), children: [] };
      if (prevList && prevList.kind === "ol") prevList.items.push(item);   // numbering continues
      else blocks.push({ kind: "ol", items: [item] });
      continue;
    }
    if (ul) {
      const item = { n: 0, inlines: parseInline(ul[1]), children: [] };
      if (prevList && prevList.kind === "ul") prevList.items.push(item);
      else blocks.push({ kind: "ul", items: [item] });
      continue;
    }
    // a plain indented line right after a list item continues that item
    if (indented && prevList) {
      prevList.items[prevList.items.length - 1].children.push(parseInline(line));
      continue;
    }
    blocks.push({ kind: "p", inlines: parseInline(line.replace(/^#+\s*/, "")) });
  }
  return blocks;
}

export const hasSafetyNote = (text: string) => /\b(DANGER|WARNING|CAUTION)\b/.test(text);
