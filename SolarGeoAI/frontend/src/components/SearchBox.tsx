import { useState } from "react";
import { api } from "../services/api";
import type { GeocodeHit } from "../types/api";

export default function SearchBox({ onPick }: { onPick(h: GeocodeHit): void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<GeocodeHit[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (q.trim().length < 2) return;
    setBusy(true);
    setErr(null);
    try {
      setHits(await api.geocode(q.trim()));
    } catch (x) {
      setErr((x as Error).message);
      setHits(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="search" onSubmit={search} role="search">
      <input aria-label="Search location" placeholder="Search a place in Islamabad…" value={q} onChange={(e) => setQ(e.target.value)} />
      <button type="submit" disabled={busy}>{busy ? "…" : "Search"}</button>
      {(hits || err) && (
        <ul className="search-results">
          {err && <li className="err">{err}</li>}
          {hits?.length === 0 && <li className="muted">No results</li>}
          {hits?.map((h) => (
            <li key={`${h.lon},${h.lat},${h.name}`}>
              <button type="button" onClick={() => { onPick(h); setHits(null); }}>{h.name}</button>
            </li>
          ))}
          {hits && hits.length > 0 && <li className="muted small">{hits[0].attribution}</li>}
        </ul>
      )}
    </form>
  );
}
