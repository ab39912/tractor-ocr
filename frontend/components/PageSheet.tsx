"use client";
import { useCallback, useEffect, useRef, useState } from "react";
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
const ZOOMS = [1, 1.5, 2, 3, 4];

export default function PageSheet({ manualId, label, page, onPage, onClose }: Props) {
  const [missing, setMissing] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [zoom, setZoom] = useState(1);
  const bodyRef = useRef<HTMLDivElement>(null);
  const reduce = useReducedMotion();

  // Sharper image only when it is needed (zoomed or expanded); the small one loads instantly.
  const hi = zoom > 1 || expanded;
  const src = `/backend/page/${manualId}/${page}.png${hi ? "?hi=1" : ""}`;

  useEffect(() => setZoom(1), [page, manualId]);

  // Zoom around a point (in the scroll box's coordinates) so what's under the pointer stays put.
  const zoomTo = useCallback((next: number, at?: { x: number; y: number }) => {
    const box = bodyRef.current;
    const z = Math.min(4, Math.max(1, next));
    if (!box) return setZoom(z);
    const px = at?.x ?? box.clientWidth / 2;
    const py = at?.y ?? box.clientHeight / 2;
    const fx = (box.scrollLeft + px) / box.scrollWidth;
    const fy = (box.scrollTop + py) / box.scrollHeight;
    setZoom(z);
    requestAnimationFrame(() => {
      box.scrollLeft = fx * box.scrollWidth - px;
      box.scrollTop = fy * box.scrollHeight - py;
    });
  }, []);

  const step = (dir: 1 | -1) => {
    const i = ZOOMS.findIndex((z) => z >= zoom - 0.01);
    zoomTo(ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, (i < 0 ? 0 : i) + dir))]);
  };

  // Trackpad pinch and Ctrl+scroll arrive as wheel events with ctrlKey; needs a non-passive listener.
  useEffect(() => {
    const box = bodyRef.current;
    if (!box) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const r = box.getBoundingClientRect();
      setZoom((z) => {
        const next = Math.min(4, Math.max(1, z * Math.exp(-e.deltaY * 0.01)));
        const fx = (box.scrollLeft + e.clientX - r.left) / box.scrollWidth;
        const fy = (box.scrollTop + e.clientY - r.top) / box.scrollHeight;
        requestAnimationFrame(() => {
          box.scrollLeft = fx * box.scrollWidth - (e.clientX - r.left);
          box.scrollTop = fy * box.scrollHeight - (e.clientY - r.top);
        });
        return next;
      });
    };
    box.addEventListener("wheel", onWheel, { passive: false });
    return () => box.removeEventListener("wheel", onWheel);
  }, []);

  // Esc: first shrink an expanded sheet, then close it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (expanded) setExpanded(false);
      else onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded, onClose]);

  // Enter and exit along the same path (from the right); reduced motion -> cross-fade only.
  const hidden = reduce ? { opacity: 0 } : { x: "110%", opacity: 0.6 };
  const shown = reduce ? { opacity: 1 } : { x: 0, opacity: 1 };

  return (
    <>
      {expanded && (
        // Expanded = a focused task, so dim the chat behind it; tapping the dim area shrinks it back.
        <motion.div
          className="scrim"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          onClick={() => setExpanded(false)}
          aria-hidden="true"
        />
      )}
      <motion.aside
        layout={!reduce}
        className={`sheet glass ${expanded ? "expanded" : ""}`}
        aria-label={`${label} manual, page ${page}`}
        initial={hidden}
        animate={shown}
        exit={hidden}
        transition={reduce ? { duration: 0.2 } : SPRING}
      >
        <motion.div layout="position" className="sheet-bar">
          <strong>Page {page}{missing === src ? " (not available)" : ""}</strong>
          <div className="sheet-tools">
            <div className="zoom" role="group" aria-label="Zoom">
              <button type="button" className="icon press" aria-label="Zoom out" disabled={zoom <= 1} onClick={() => step(-1)}>−</button>
              <button type="button" className="zoom-level press" aria-label="Reset zoom" onClick={() => zoomTo(1)}>
                {Math.round(zoom * 100)}%
              </button>
              <button type="button" className="icon press" aria-label="Zoom in" disabled={zoom >= 4} onClick={() => step(1)}>+</button>
            </div>
            <button type="button" className="icon press" aria-label="Previous page" onClick={() => page > 1 && onPage(page - 1)}>‹</button>
            <button type="button" className="icon press" aria-label="Next page" onClick={() => onPage(page + 1)}>›</button>
            <button type="button" className="icon press expand-btn" aria-pressed={expanded}
              aria-label={expanded ? "Shrink page" : "Expand page"} onClick={() => setExpanded((v) => !v)}>
              {expanded ? (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                  <path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7" /></svg>
              ) : (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                  <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" /></svg>
              )}
            </button>
            <button type="button" className="pill press" onClick={onClose}>Done</button>
          </div>
        </motion.div>
        <div
          ref={bodyRef}
          className={`sheet-body ${zoom > 1 ? "zoomed" : ""}`}
          onDoubleClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            zoomTo(zoom > 1 ? 1 : 2, { x: e.clientX - r.left, y: e.clientY - r.top });
          }}
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            key={`${manualId}-${page}`}
            src={src}
            alt={`${label} operator manual, page ${page}`}
            style={{ width: `${zoom * 100}%` }}
            draggable={false}
            onError={() => setMissing(src)}
          />
        </div>
      </motion.aside>
    </>
  );
}
