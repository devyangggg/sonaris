import { useEffect, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { errorMessage, getTrackAnalysis, getTracks, type Track } from "../api";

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
    setTracks([]);
    setSelected(null);
    setCursor(0);
    if (next === query) void catalogue.refetch();
    else setQuery(next);
  }

  return (
    <section className="panel lower" id="catalogue" aria-labelledby="catalogue-heading">
      <div className="section-heading">
        <div><p className="eyebrow">03 / EXPLORE</p><h2 id="catalogue-heading">Catalogue</h2></div>
        <button type="button" className="secondary" onClick={() => void client.invalidateQueries({ queryKey: ["catalogue"] })}>Refresh</button>
      </div>
      <form className="inline-form" onSubmit={search}>
        <label className="sr-only" htmlFor="catalogue-query">Search catalogue</label>
        <input id="catalogue-query" type="search" placeholder="Search title or artist"
          value={searchText} onChange={(event) => setSearchText(event.target.value)} />
        <button className="secondary" type="submit">Search</button>
      </form>
      <p className="hint" role="status">{catalogue.isError ? `Catalogue unavailable: ${errorMessage(catalogue.error)}`
        : catalogue.isPending ? "Loading catalogue…"
          : tracks.length ? "Select a track to inspect its available analysis." : "No catalogue tracks found."}</p>
      <div className="track-list">
        {tracks.map((track) => <div className="track-row" key={track.track_id}>
          <div><strong>{track.title || track.track_id}</strong><p>{track.artist || "Unknown artist"} · {track.track_id}
            {track.analysis_status && ` · ${track.analysis_status}`}</p></div>
          <button type="button" className="secondary" onClick={() => setSelected(track)}>Explore</button>
        </div>)}
      </div>
      {catalogue.data?.next_cursor != null && <button type="button" className="secondary"
        onClick={() => setCursor(catalogue.data!.next_cursor!)}>Load more</button>}
      {selected && <div id="track-detail" aria-live="polite">
        <h3>{selected.title || selected.track_id}</h3>
        {analysis.isPending && <p className="hint">Loading analysis…</p>}
        {analysis.isError && <p className="message error">Analysis unavailable: {errorMessage(analysis.error)}</p>}
        {analysis.data != null && <pre className="data-list">{JSON.stringify(analysis.data, null, 2)}</pre>}
      </div>}
    </section>
  );
}
