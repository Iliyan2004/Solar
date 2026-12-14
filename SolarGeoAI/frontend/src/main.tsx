import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

/**
 * Glass depth: cards tilt slightly toward the pointer and a specular highlight follows it.
 * One delegated listener, rAF-throttled; disabled when the user prefers reduced motion.
 */
const TILT = ".panel, .kpi, .acard";
const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)");
let active: HTMLElement | null = null;
let frame = 0;
let last: PointerEvent | null = null;

function reset(el: HTMLElement) {
  el.style.removeProperty("--rx");
  el.style.removeProperty("--ry");
  el.classList.remove("lit");
}

function apply() {
  frame = 0;
  const e = last;
  if (!e) return;
  const el = (e.target as Element | null)?.closest?.(TILT) as HTMLElement | null;
  if (active && active !== el) reset(active);
  active = el;
  if (!el) return;
  const r = el.getBoundingClientRect();
  const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
  el.style.setProperty("--mx", `${(x * 100).toFixed(1)}%`);
  el.style.setProperty("--my", `${(y * 100).toFixed(1)}%`);
  // Big panels tilt less than small cards so text stays readable.
  const k = Math.max(0.6, Math.min(3, 26000 / (r.width * r.height)));
  el.style.setProperty("--rx", `${((0.5 - y) * k).toFixed(2)}deg`);
  el.style.setProperty("--ry", `${((x - 0.5) * k).toFixed(2)}deg`);
  el.classList.add("lit");
}

window.addEventListener("pointermove", (e) => {
  if (reduce?.matches || e.pointerType !== "mouse") return;
  last = e;
  if (!frame) frame = requestAnimationFrame(apply);
}, { passive: true });
document.addEventListener("pointerleave", () => { if (active) reset(active); active = null; });
