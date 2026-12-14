import type { Metric } from "../types/api";
import Info from "./Info";

export function formatMetric(m: Metric): string {
  if (m.value === null) return "—";
  const v = m.value;
  const n = Math.abs(v) >= 100 ? v.toLocaleString("en-US", { maximumFractionDigits: 0 }) : v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  return m.unit ? `${n} ${m.unit}` : n;
}

const SECTIONS: { title: string; hint: string; labels: string[] }[] = [
  { title: "Area and buildings", hint: "Derived from stored footprints", labels: ["Selected Area", "Total Buildings", "Total Building Footprint Area"] },
  { title: "Existing solar", hint: "Hand-mapped PV only: a floor, not a census", labels: ["Buildings with Probable PV", "Verified Existing Installations", "Existing Solar Capacity", "Existing Annual Generation"] },
  { title: "Rooftop potential", hint: "Screening estimate from footprints", labels: ["Candidate Rooftop Area", "Estimated Usable Rooftop Area", "Screening Potential Capacity", "Screening Potential Generation"] },
  { title: "Optimized layout", hint: "Needs the panel optimizer (not run)", labels: ["Additional Panels", "Additional Capacity", "Additional Generation", "Total Potential Capacity", "Total Potential Generation", "Estimated Energy Increase"] },
];

const BADGE: Record<string, string> = { observed: "Observed", estimate: "Estimate", derived_from_stored_data: "Derived" };

export default function KpiPanel({ cards }: { cards: Metric[] | null }) {
  if (!cards) return <p className="empty">Draw an area to see results</p>;
  const by = new Map(cards.map((c) => [c.label, c]));
  return (
    <div className="kpis" data-testid="kpis">
      {SECTIONS.map((sec) => {
        const items = sec.labels.map((l) => by.get(l)).filter((c): c is Metric => !!c);
        const any = items.some((c) => c.status !== "not_available");
        return (
          <section key={sec.title} className={any ? "" : "kpi-pending"}>
            <h4 className="kpi-sec">{sec.title}<Info side="left">{sec.hint}</Info>{!any && <span className="pending">not run</span>}</h4>
            {any && (
              <div className="kpi-grid">
                {items.map((c) => (
                  <div key={c.label} className={`kpi ${c.status}`}>
                    <div className="kpi-label">
                      <span>{c.label}</span>
                      {c.status === "computed" && BADGE[c.kind] && <span className={`badge dotted ${c.kind}`} title={BADGE[c.kind]} aria-label={BADGE[c.kind]} />}
                    </div>
                    <div className="kpi-value">{formatMetric(c)}{c.message && c.status !== "not_available" && <Info side="left">{c.message}</Info>}</div>
                  </div>
                ))}
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}
