import { useEffect, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { errorMessage, getTrackAnalysis, getTracks, type Track, type TrackAnalysis } from "../api";

function AnalysisSummary({ data }: { data: TrackAnalysis }) {
  const ready = Object.entries(data.features).filter(([, feature]) => feature.state === "ready");
  return <>
    <p>Duration: {Math.round(data.duration_s)} seconds · {ready.length} {ready.length === 1 ? "aspect" : "aspects"} ready</p>
    {ready.length ? <ul className="analysis-state-list">
      {ready.map(([name]) => <li key={name}>{name} · ready</li>)}
    </ul> : <p>No aspects are ready for matching.</p>}
    <details><summary>Technical analysis</summary>
      <p className="hint">Analysis version: {data.version}</p>
      <pre className="data-list">{JSON.stringify(data, null, 2)}</pre>
    </details>
  </>;
}

export function Catalogue() {
  const client = useQueryClient();
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const [tracks, setTracks] = useState<Track[]>([]);
  const [selected, setSelected] = useState<Track | null>(null);
  const catalogue = useQuery({
    queryKey: ["catalogue", query, cursor],
    queryFn: () => getTracks(query, cursor),
    retry: false,
  });
  const analysis = useQuery({
    queryKey: ["analysis", selected?.track_id],
    queryFn: () => getTrackAnalysis(selected!.track_id),
    enabled: selected !== null,
    retry: false,
  });

  useEffect(() => {
    const page = catalogue.data;
    if (!page) return;
    setTracks((current) => {
      if (cursor === 0) return page.tracks;
      const known = new Set(current.map((track) => track.track_id));
      return [...current, ...page.tracks.filter((track) => !known.has(track.track_id))];
    });
  }, [catalogue.data, cursor]);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = searchText.trim();
    setSelected(null);
    if (next === query && cursor === 0) {
      void catalogue.refetch();
    } else {
      setTracks([]);
      setCursor(0);
      setQuery(next);
    }
  }

  return (
    <section className="panel lower" id="catalogue" aria-labelledby="catalogue-heading">
      <div className="section-heading">
        <h2 id="catalogue-heading">Browse tracks</h2>
        <button type="button" className="secondary" onClick={() => void client.invalidateQueries({ queryKey: ["catalogue"] })}>Reload</button>
      </div>
      <form className="inline-form" onSubmit={search}>
        <label className="sr-only" htmlFor="catalogue-query">Search catalogue</label>
        <input id="catalogue-query" type="search" placeholder="Search title or artist"
          value={searchText} onChange={(event) => setSearchText(event.target.value)} />
        <button className="secondary" type="submit">Search</button>
      </form>
      <p className="hint" role={catalogue.isError ? "alert" : "status"}>{catalogue.isError ? `Catalogue unavailable: ${errorMessage(catalogue.error)}. Use Reload to try again.`
        : catalogue.isFetching ? "Loading catalogue…"
          : tracks.length ? "Select a track to inspect its available analysis."
            : query ? "No tracks match this search. Try another title or artist."
              : "No approved tracks yet. Approve and register recordings to start matching."}</p>
      <div className="track-list">
        {tracks.map((track) => <div className="track-row" key={track.track_id}>
          <div><strong>{track.title || "Untitled track"}</strong><p>{track.artist || "Unknown artist"}
            {track.analysis_status && ` · ${track.analysis_status}`}</p></div>
          <button type="button" className="secondary" onClick={() => setSelected(track)}>Explore</button>
        </div>)}
      </div>
      {catalogue.data?.next_cursor != null && <button type="button" className="secondary" disabled={catalogue.isFetching}
        onClick={() => setCursor(catalogue.data!.next_cursor!)}>Load more</button>}
      {selected && <div id="track-detail" className="track-detail">
        <h3>{selected.title || "Untitled track"}</h3>
        {analysis.isPending && <p className="hint" role="status">Loading analysis…</p>}
        {analysis.isError && <div role="alert"><p className="message error">Analysis unavailable: {errorMessage(analysis.error)}</p>
          <button type="button" className="secondary" onClick={() => void analysis.refetch()}>Retry loading</button></div>}
        {analysis.data && <AnalysisSummary data={analysis.data} />}
      </div>}
    </section>
  );
}
