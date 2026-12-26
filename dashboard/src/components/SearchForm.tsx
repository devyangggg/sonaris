import { useState, type FormEvent } from "react";
import { ASPECTS, type Aspect, type SearchOptions } from "../api";

export interface SearchSubmission {
  audio: File;
  options: SearchOptions;
}

interface Props {
  onSubmit: (submission: SearchSubmission) => void;
  pending: boolean;
  requestError?: string;
}

export function SearchForm({ onSubmit, pending, requestError }: Props) {
  const [audio, setAudio] = useState<File | null>(null);
  const [selected, setSelected] = useState<Aspect[]>([...ASPECTS]);
  const [weights, setWeights] = useState<Record<Aspect, string>>(
    () => Object.fromEntries(ASPECTS.map((aspect) => [aspect, "1"])) as Record<Aspect, string>,
  );
  const [enroll, setEnroll] = useState(false);
  const [rightsId, setRightsId] = useState("");
  const [ownerId, setOwnerId] = useState("");
  const [title, setTitle] = useState("");
  const [artist, setArtist] = useState("");
  const [validationError, setValidationError] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!audio) {
      setValidationError("Choose a reference audio file.");
      return;
    }
    if (!selected.length) {
      setValidationError("Select at least one aspect.");
      return;
    }
    const values: Partial<Record<Aspect, number>> = {};
    for (const aspect of selected) {
      const raw = weights[aspect].trim();
      const value = Number(raw);
      if (!raw || !Number.isFinite(value) || value < 0) {
        setValidationError("Weights must be finite, nonnegative numbers.");
        return;
      }
      values[aspect] = value;
    }
    if (!selected.some((aspect) => (values[aspect] ?? 0) > 0)) {
      setValidationError("Select an aspect with a positive weight.");
      return;
    }
    if (enroll && ![rightsId, ownerId, title, artist].every((value) => value.trim())) {
      setValidationError("An approved rights ID, owner, title and artist are required for enrollment.");
      return;
    }
    setValidationError("");
    onSubmit({
      audio,
      options: {
        aspects: selected,
        weights: values,
        filters: { exclude_same_recording: true },
        ...(enroll && {
          catalogue_enrollment: {
            requested: true,
            approved_rights_record_id: rightsId.trim(),
            owner_id: ownerId.trim(),
            title: title.trim(),
            artist: artist.trim(),
          },
        }),
      },
    });
  }

  return (
    <section className="panel" aria-labelledby="search-heading">
      <div className="section-heading">
        <div><p className="eyebrow">01 / REFERENCE</p><h2 id="search-heading">Build a search</h2></div>
        <span className="pill">PRIVATE BY DEFAULT</span>
      </div>
      <form id="search-form" noValidate onSubmit={submit}>
        <label htmlFor="audio">Reference audio</label>
        <input id="audio" type="file" accept=".wav,.flac,.ogg,audio/wav,audio/flac,audio/ogg" required
          onChange={(event) => setAudio(event.target.files?.[0] ?? null)} />
        <p className="hint">Use a file you are authorized to analyze. Uploads are transient unless separately approved for enrollment.</p>
        <fieldset>
          <legend>Matching aspects</legend>
          <p className="hint">Select at least one. Weights control their relative contribution; unavailable aspects are ignored.</p>
          <div id="aspects" className="aspect-grid">
            {ASPECTS.map((aspect) => (
              <label className="aspect" key={aspect}>
                <input type="checkbox" checked={selected.includes(aspect)} onChange={(event) => {
                  setSelected((current) => event.target.checked
                    ? ASPECTS.filter((item) => item === aspect || current.includes(item))
                    : current.filter((item) => item !== aspect));
                }} />
                <span>{aspect}</span>
                <input type="number" aria-label={`${aspect} weight`} min="0" step="any"
                  disabled={!selected.includes(aspect)} value={weights[aspect]}
                  onChange={(event) => setWeights((current) => ({ ...current, [aspect]: event.target.value }))} />
              </label>
            ))}
          </div>
        </fieldset>
        <details>
          <summary>Optional catalogue enrollment</summary>
          <p className="hint">Possession is not permission. Enrollment requires a previously approved rights record. Training permission is separate.</p>
          <label className="check"><input id="enroll" type="checkbox" checked={enroll}
            onChange={(event) => setEnroll(event.target.checked)} /> Request enrollment</label>
          {enroll && <div id="enrollment-fields">
            <label htmlFor="rights">Approved rights record ID</label>
            <input id="rights" autoComplete="off" required value={rightsId} onChange={(event) => setRightsId(event.target.value)} />
            <label htmlFor="owner">Uploader / owner ID</label>
            <input id="owner" autoComplete="off" required value={ownerId} onChange={(event) => setOwnerId(event.target.value)} />
            <label htmlFor="title">Track title</label>
            <input id="title" required value={title} onChange={(event) => setTitle(event.target.value)} />
            <label htmlFor="artist">Artist</label>
            <input id="artist" required value={artist} onChange={(event) => setArtist(event.target.value)} />
          </div>}
        </details>
        <button className="primary" type="submit" id="submit" disabled={pending}>
          {pending ? "Uploading reference…" : "Analyze reference"} <span aria-hidden="true">↗</span>
        </button>
        {(validationError || requestError) && <p id="search-error" className="message error" role="alert">
          {validationError || requestError}
        </p>}
      </form>
    </section>
  );
}
