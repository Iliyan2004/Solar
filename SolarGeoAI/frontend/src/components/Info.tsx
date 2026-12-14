import { useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * Small "i" next to a heading; details appear on hover or keyboard focus.
 * The tip is portalled to <body> so scrolling or tilted (transformed) glass panels never clip it.
 */
export default function Info({ children, side = "right" }: { children: ReactNode; side?: "right" | "left" | "down" }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ x: number; y: number; side: string } | null>(null);

  const show = () => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    const W = window.innerWidth;
    // Flip when there is no room on the requested side.
    let s = side;
    if (s === "right" && r.right + 300 > W) s = r.left > 300 ? "left" : "down";
    if (s === "left" && r.left < 300) s = r.right + 300 < W ? "right" : "down";
    const x = s === "right" ? r.right + 10 : s === "left" ? r.left - 10 : Math.min(Math.max(r.left + r.width / 2, 150), W - 150);
    const y = s === "down" ? r.bottom + 10 : r.top + r.height / 2;
    setPos({ x, y, side: s });
  };
  const hide = () => setPos(null);

  return (
    <span ref={ref} className="info" tabIndex={0} role="note" aria-label="Details"
      onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}>
      <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
        <circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" strokeWidth="1.4" />
        <rect x="7.25" y="7" width="1.5" height="4.6" rx=".75" fill="currentColor" />
        <circle cx="8" cy="4.8" r=".95" fill="currentColor" />
      </svg>
      {pos && createPortal(
        <span className={`tip show ${pos.side}`} role="tooltip" style={{ left: pos.x, top: pos.y }}>{children}</span>,
        document.body,
      )}
    </span>
  );
}
