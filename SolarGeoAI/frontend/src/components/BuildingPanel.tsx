import Info from "./Info";
import type { BuildingDetail, Metric } from "../types/api";
import { formatMetric } from "./KpiPanel";

function Row({ m }: { m: Metric }) {
  return (
    <tr className={m.status}>
      <th>
        {m.label}
        {m.status === "computed" && m.message && <Info>{m.message}</Info>}
      </th>
      <td>{formatMetric(m)}</td>
    </tr>
  );
}

const SUIT_LABEL: Record<string, string> = { suitable: "Suitable", marginal: "Marginal", unsuitable: "Unsuitable" };

export default function BuildingPanel({ b, onClose }: { b: BuildingDetail; onClose(): void }) {
  const a = b.assumptions as { setback_m?: number; obstacle_fraction?: number; scenario?: string; layout_efficiency?: number } | null;
  return (
    <section className="panel building" aria-label="Building information">
      <header>
        <h3>Building</h3>
        <button onClick={onClose} aria-label="Close building panel">×</button>
      </header>
      <p className="small muted" title={b.building_id}>{b.location.lat.toFixed(5)}°N, {b.location.lon.toFixed(5)}°E</p>
      {b.suitability && <p className={`pill ${b.suitability}`}>Rooftop: {SUIT_LABEL[b.suitability] ?? b.suitability} (screening)</p>}
      <table>
        <tbody>
          <Row m={b.footprint_area_m2} />
          <Row m={b.available_roof_area_m2} />
          <Row m={b.screening_capacity_kwp} />
          <Row m={b.screening_generation_kwh_year} />
          <Row m={b.pv_detection_probability} />
          <Row m={b.existing_capacity_kwp} />
          <Row m={b.existing_generation_kwh_year} />
          <Row m={b.proposed_panel_count} />
          <Row m={b.additional_capacity_kwp} />
          <Row m={b.additional_generation_kwh_year} />
        </tbody>
      </table>
      <p className="note">Assumptions &amp; source<Info side="right">
        {a && <>Screening: {a.setback_m} m setback, {Math.round((a.obstacle_fraction ?? 0) * 100)}% obstacle allowance, {a.scenario?.replace("_", " ")}, layout efficiency {a.layout_efficiency}. Not an engineering design. </>}
        Footprint: {b.source.replace("vida_", "VIDA ")} (model-derived{b.source_confidence != null ? `, confidence ${b.source_confidence.toFixed(2)}` : ""}). “—” means that analysis has not run.
      </Info></p>
    </section>
  );
}
