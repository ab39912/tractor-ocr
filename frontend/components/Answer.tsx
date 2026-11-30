import { Fragment } from "react";
import { parseBlocks, type Inline } from "@/lib/markdown";

type Props = { text: string; onCite: (page: number) => void };

function Inlines({ items, onCite }: { items: Inline[]; onCite: Props["onCite"] }) {
  return (
    <>
      {items.map((it, i) =>
        it.kind === "cite" ? (
          <button key={i} type="button" className="cite" onClick={() => onCite(it.page)} title={`Open page ${it.page}`}>
            p. {it.page}
          </button>
        ) : it.kind === "bold" ? (
          <strong key={i}>{it.text}</strong>
        ) : (
          <Fragment key={i}>{it.text}</Fragment>
        ),
      )}
    </>
  );
}

export default function Answer({ text, onCite }: Props) {
  return (
    <>
      {parseBlocks(text).map((b, i) => {
        if (b.kind === "p")
          return (
            <p key={i}>
              <Inlines items={b.inlines} onCite={onCite} />
            </p>
          );
        const List = b.kind;
        return (
          <List key={i}>
            {b.items.map((item, j) => (
              <li key={j} data-n={b.kind === "ol" ? item.n || j + 1 : undefined}>
                <Inlines items={item.inlines} onCite={onCite} />
                {item.children.length > 0 && (
                  <ul className="sub">
                    {item.children.map((c, k) => (
                      <li key={k}>
                        <Inlines items={c} onCite={onCite} />
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </List>
        );
      })}
    </>
  );
}
