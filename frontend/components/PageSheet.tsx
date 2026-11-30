"use client";
import { useState } from "react";
import { motion, useReducedMotion } from "motion/react";

type Props = {
  manualId: string;
  label: string;
  page: number;
  onPage: (page: number) => void;
  onClose: () => void;
};

// Critically damped spring (no overshoot): the sheet appears because of a tap, not a flick.
// Springs start from the current on-screen value, so tapping Done mid-slide reverses smoothly.
const SPRING = { type: "spring", bounce: 0, duration: 0.4 } as const;

export default function PageSheet({ manualId, label, page, onPage, onClose }: Props) {
  const [missing, setMissing] = useState<string | null>(null);
  const reduce = useReducedMotion();
  const src = `/backend/page/${manualId}/${page}.png`;

  // Enter and exit along the same path (from the right); reduced motion -> cross-fade only.
  const hidden = reduce ? { opacity: 0 } : { x: "110%", opacity: 0.6 };
  const shown = reduce ? { opacity: 1 } : { x: 0, opacity: 1 };

  return (
    <motion.aside
      className="sheet glass"
      aria-label={`${label} manual, page ${page}`}
      initial={hidden}
      animate={shown}
      exit={hidden}
      transition={reduce ? { duration: 0.2 } : SPRING}
    >
      <div className="sheet-bar">
        <strong>Manual · page {page}{missing === src ? " (not available)" : ""}</strong>
        <button type="button" className="icon press" aria-label="Previous page" onClick={() => page > 1 && onPage(page - 1)}>‹</button>
        <button type="button" className="icon press" aria-label="Next page" onClick={() => onPage(page + 1)}>›</button>
        <button type="button" className="pill press" onClick={onClose}>Done</button>
      </div>
      <div className="sheet-body">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img key={src} src={src} alt={`${label} operator manual, page ${page}`} onError={() => setMissing(src)} />
      </div>
    </motion.aside>
  );
}
