import { NO_DATA, RAMPS, cssGradient, type ColorMode, type Ramp } from "../layers/buildingStyle";

interface Props {
  mode: ColorMode;
  showExisting: boolean;
  showRegionPv?: boolean;
  showPanels?: boolean;
  hasRoofAnalysis: boolean;
  /** continuous inventory surface currently shown, if any */
  inventory?: Ramp | null;
}

export function GradientBar({ r }: { r: Ramp }) {
  const lo = r.stops[0], hi = r.stops[r.stops.length - 1];
  return (
    <div className="gbar">
      <div className="gbar-ramp" style={{ background: cssGradient(r) }} />
      <div className="gbar-ticks">
        {r.ticks.map(([v, t]) => <span key={t} style={{ left: `${((v - lo) / (hi - lo)) * 100}%` }}>{t}</span>)}
      </div>
    </div>
  );
}

export default function Legend({ mode, showExisting, showRegionPv, showPanels, hasRoofAnalysis, inventory }: Props) {
  const r = RAMPS[mode];
  return (
    <div className="legend" aria-label="Legend">
      {inventory && (
        <>
          <div className="legend-title">{inventory.title}</div>
          <GradientBar r={inventory} />
          {inventory.note && <div className="legend-note">{inventory.note}</div>}
          <div className="legend-title sep">{r.title}</div>
        </>
      )}
      {!inventory && <div className="legend-title">{r.title}</div>}
      <GradientBar r={r} />
      {mode !== "size" && (
        <div className="legend-row"><span style={{ background: NO_DATA }} />{hasRoofAnalysis ? "Not analysed" : "Run rooftop screening to colour roofs"}</div>
      )}
      {showExisting && (
        <>
          <div className="legend-title sep">Existing PV</div>
          <div className="legend-row"><span style={{ background: "#ff6b1a" }} />Hand-mapped (OSM, human-traced)</div>
        </>
      )}
      {showPanels && (
        <>
          <div className="legend-title sep">Optimized panels · facing azimuth</div>
          <div className="gbar"><div className="gbar-ramp" style={{ background: "linear-gradient(90deg, #4ade80, #ffd23f 50%, #c084fc)" }} />
            <div className="gbar-ticks"><span style={{ left: "0%" }}>E 90°</span><span style={{ left: "50%" }}>S 180°</span><span style={{ left: "100%" }}>W 270°</span></div></div>
          <div className="legend-row"><span style={{ background: "#38bdf8" }} />Flat on roof</div>
        </>
      )}
      {showRegionPv && (
        <>
          <div className="legend-title sep">All mapped PV (OSM)</div>
          <div className="legend-row"><span style={{ background: "#ff6b1a" }} />Rooftop</div>
          <div className="legend-row"><span style={{ background: "#4ade80" }} />Ground</div>
          <div className="legend-row"><span style={{ background: "#f5e663" }} />Uncertain</div>
        </>
      )}
      <div className="legend-row sep"><span className="dash" />Supported region (Islamabad)</div>
    </div>
  );
}
