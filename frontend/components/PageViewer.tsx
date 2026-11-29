"use client";
import { useState } from "react";

type Props = {
  manualId: string;
  label: string;
  page: number;
  onPage: (page: number) => void;
  onClose: () => void;
};

export default function PageViewer({ manualId, label, page, onPage, onClose }: Props) {
  const [missing, setMissing] = useState<string | null>(null);
  const src = `/backend/page/${manualId}/${page}.png`;
  return (
    <aside className="viewer" aria-label="Manual page">
      <div className="viewer-bar">
        <strong>
          {label} — page {page}
          {missing === src ? " (not available)" : ""}
        </strong>
        <button type="button" onClick={() => page > 1 && onPage(page - 1)} aria-label="Previous page">‹</button>
        <button type="button" onClick={() => onPage(page + 1)} aria-label="Next page">›</button>
        <button type="button" onClick={onClose}>Close</button>
      </div>
      <div className="viewer-img">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img key={src} src={src} alt={`${label} operator manual, page ${page}`} onError={() => setMissing(src)} />
      </div>
    </aside>
  );
}
