// Tiny markdown subset for answers: paragraphs, numbered/bullet lists, **bold**, [p. N] citations.
// Produces plain data (no HTML strings), so model output can never inject markup.

export type Inline = { kind: "text"; text: string } | { kind: "bold"; text: string } | { kind: "cite"; page: number };
export type Block = { kind: "p"; inlines: Inline[] } | { kind: "ol" | "ul"; items: Inline[][] };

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
    const ol = line.match(/^\d+[.)]\s+(.*)/);
    const ul = line.match(/^[-*•]\s+(.*)/);
    const prev = blocks[blocks.length - 1];
    if (ol || ul) {
      const kind = ol ? "ol" : "ul";
      const item = parseInline((ol ?? ul)![1]);
      if (prev && prev.kind === kind) prev.items.push(item);
      else blocks.push({ kind, items: [item] });
    } else if (line) {
      blocks.push({ kind: "p", inlines: parseInline(line.replace(/^#+\s*/, "")) });
    }
  }
  return blocks;
}

export const hasSafetyNote = (text: string) => /\b(DANGER|WARNING|CAUTION)\b/.test(text);
