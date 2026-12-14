import { useState } from "react";
import type { OptParams, RoofParams } from "../types/api";
import Info from "./Info";

export type StepKey = "buildings" | "resource" | "existing" | "roofs" | "optimize";
export type StepState = "idle" | "running" | "done" | "error" | "blocked";

export interface StepInfo {
  key: StepKey;
  title: string;
  detail: string;
  state: StepState;
  message?: string | null;
  progress?: number;
}

export const DEFAULT_PARAMS: RoofParams = {
  setback_m: 0.8,
  obstacle_fraction: 0.25,
  scenario: "tilted_south",
  tilt_deg: 25,
  azimuth_deg: 180,
  layout_efficiency: 0.85,
  module: { power_wp: 550, length_m: 2.279, width_m: 1.134 },
};

export const DEFAULT_OPT: OptParams = {
  objective: "max_energy",
  orientation_mode: "tilted_south",
  tilt_deg: 25,
  azimuth_deg: 180,
  setback_m: 0.8,
  obstacle_fraction: 0.15,
  module: { power_wp: 550, length_m: 2.279, width_m: 1.134 },
};

interface Props {
  opt: OptParams;
  onOpt(p: OptParams): void;
  steps: StepInfo[];
  params: RoofParams;
  onParams(p: RoofParams): void;
  onRun(k: StepKey): void;
  onRunAll(): void;
  disabled: boolean;
}

const ICON: Record<StepState, string> = { idle: "○", running: "◔", done: "●", error: "✕", blocked: "○" };

function Num({ label, value, min, max, step, unit, onChange }: { label: string; value: number; min: number; max: number; step: number; unit?: string; onChange(v: number): void }) {
  return (
    <label className="field">
      <span>{label}</span>
      <span className="inp">
        <input type="number" value={value} min={min} max={max} step={step} onChange={(e) => {
          const v = Number(e.target.value);
          if (Number.isFinite(v)) onChange(Math.min(max, Math.max(min, v)));
        }} />
        {unit && <em>{unit}</em>}
      </span>
    </label>
  );
}

export default function AnalysisPanel({ steps, params, onParams, onRun, onRunAll, disabled, opt, onOpt }: Props) {
  const [settings, setSettings] = useState<null | "opt" | "roof">(null);
  const setO = (patch: Partial<OptParams>) => onOpt({ ...opt, ...patch });
  const set = (patch: Partial<RoofParams>) => onParams({ ...params, ...patch });
  return (
    <section className="panel">
      <h3>Analysis<Info>Each step runs on the drawn area and is stored. Run them one by one or all at once.</Info>
        <button className={`iconbtn ${settings ? "on" : ""}`} onClick={() => setSettings(settings ? null : "opt")} aria-expanded={!!settings} aria-label="Settings" title="Settings">
          <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path fill="currentColor" d="M19.4 13a7.5 7.5 0 0 0 0-2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-1.7-1L15 3.5h-4L10.7 6a7 7 0 0 0-1.7 1l-2.4-1-2 3.4 2 1.6a7.5 7.5 0 0 0 0 2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 1.7 1l.3 2.5h4l.3-2.5a7 7 0 0 0 1.7-1l2.4 1 2-3.4zM13 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z" transform="translate(-1 0)"/></svg>
        </button>
      </h3>
      <ol className="pipeline">
        {steps.map((s) => (
          <li key={s.key} className={`step ${s.state}`} title={s.detail}>
            <span className="step-icon" aria-hidden>{ICON[s.state]}</span>
            <div className="step-body">
              <div className="step-title">{s.title}</div>
              {(s.state === "running" || s.state === "done") && <div className="step-detail">{s.state === "running" && s.message ? s.message : s.detail}</div>}
              {s.state === "running" && <div className="bar slim"><div style={{ width: `${Math.round((s.progress ?? 0.05) * 100)}%` }} /></div>}
            </div>
            {s.key !== "buildings" && (
              <button className="mini" disabled={disabled || s.state === "running" || s.state === "blocked"} onClick={() => onRun(s.key)}>
                {s.state === "done" ? "Re-run" : "Run"}
              </button>
            )}
          </li>
        ))}
      </ol>
      <button className="primary" disabled={disabled} onClick={onRunAll}>Run full analysis</button>

      {settings && (
        <div className="seg settings-seg" role="group" aria-label="Settings for">
          <button className={settings === "opt" ? "on" : ""} onClick={() => setSettings("opt")}>Optimizer</button>
          <button className={settings === "roof" ? "on" : ""} onClick={() => setSettings("roof")}>Screening</button>
        </div>
      )}
      {settings === "opt" && (
        <div className="params">
          <label className="field"><span>Optimize for</span>
            <select value={opt.objective} onChange={(e) => setO({ objective: e.target.value as OptParams["objective"] })}>
              <option value="max_energy">Maximum annual energy</option>
              <option value="max_capacity">Maximum installed capacity</option>
            </select>
          </label>
          <label className="field"><span>Orientation</span>
            <select value={opt.orientation_mode} onChange={(e) => setO({ orientation_mode: e.target.value as OptParams["orientation_mode"] })}>
              <option value="tilted_south">Tilted rows, one azimuth</option>
              <option value="east_west">East-west low tilt (10°)</option>
              <option value="flush">Flat, aligned to the roof</option>
              <option value="mixed">Let the solver choose among all</option>
            </select>
          </label>
          {(opt.orientation_mode === "tilted_south" || opt.orientation_mode === "mixed") && (
            <>
              <Num label="Tilt" value={opt.tilt_deg} min={0} max={40} step={5} unit="°" onChange={(v) => setO({ tilt_deg: v })} />
              <Num label="Azimuth (180 = south)" value={opt.azimuth_deg} min={90} max={270} step={15} unit="°" onChange={(v) => setO({ azimuth_deg: v })} />
            </>
          )}
          <Num label="Roof edge setback" value={opt.setback_m} min={0} max={5} step={0.1} unit="m" onChange={(v) => setO({ setback_m: v })} />
          <Num label="Obstacle allowance" value={Math.round(opt.obstacle_fraction * 100)} min={0} max={70} step={5} unit="%" onChange={(v) => setO({ obstacle_fraction: v / 100 })} />
          <Num label="Module power" value={opt.module.power_wp} min={100} max={800} step={10} unit="Wp" onChange={(v) => setO({ module: { ...opt.module, power_wp: v } })} />
          <Num label="Module length" value={opt.module.length_m} min={0.5} max={3} step={0.01} unit="m" onChange={(v) => setO({ module: { ...opt.module, length_m: v } })} />
          <Num label="Module width" value={opt.module.width_m} min={0.5} max={2} step={0.01} unit="m" onChange={(v) => setO({ module: { ...opt.module, width_m: v } })} />
          <p className="note">Rules<Info>Obstacle allowance caps module coverage of the roof (tanks, stair rooms and vents are not observable). Panels never overlap, stay inside the setback and keep winter-noon row spacing.</Info></p>
        </div>
      )}
      {settings === "roof" && (
        <div className="params">
          <Num label="Roof edge setback" value={params.setback_m} min={0} max={5} step={0.1} unit="m" onChange={(v) => set({ setback_m: v })} />
          <Num label="Obstacle allowance" value={Math.round(params.obstacle_fraction * 100)} min={0} max={70} step={5} unit="%" onChange={(v) => set({ obstacle_fraction: v / 100 })} />
          <label className="field">
            <span>Mounting</span>
            <select value={params.scenario} onChange={(e) => set({ scenario: e.target.value as RoofParams["scenario"] })}>
              <option value="tilted_south">Tilted rows (no winter shading)</option>
              <option value="flush">Flush on roof</option>
            </select>
          </label>
          {params.scenario === "tilted_south" && (
            <>
              <Num label="Tilt" value={params.tilt_deg} min={0} max={40} step={5} unit="°" onChange={(v) => set({ tilt_deg: v })} />
              <Num label="Azimuth (180 = south)" value={params.azimuth_deg} min={90} max={270} step={15} unit="°" onChange={(v) => set({ azimuth_deg: v })} />
            </>
          )}
          <Num label="Layout efficiency" value={params.layout_efficiency} min={0.3} max={1} step={0.05} onChange={(v) => set({ layout_efficiency: v })} />
          <Num label="Module power" value={params.module.power_wp} min={100} max={800} step={10} unit="Wp" onChange={(v) => set({ module: { ...params.module, power_wp: v } })} />
          <p className="note">Applies on next run<Info>Changing a value does not alter earlier results; press Run on “Rooftop screening” to recompute.</Info></p>
        </div>
      )}
    </section>
  );
}
