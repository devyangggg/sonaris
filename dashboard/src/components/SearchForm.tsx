import { useEffect, useRef, useState, type FormEvent } from "react";
import { ASPECTS, type Aspect, type SearchOptions } from "../api";

export interface SearchSubmission {
  audio: File;
  options: SearchOptions;
}

type Step = 0 | 1 | 2;

interface Props {
  onSubmit: (submission: SearchSubmission) => void;
  onStepChange: (step: Step) => void;
  pending: boolean;
}

const steps = ["Reference", "Sound", "Review"] as const;

export function SearchForm({ onSubmit, onStepChange, pending }: Props) {
  const [step, setStep] = useState<Step>(0);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const previousStep = useRef<Step>(0);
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
  const [validatedWeights, setValidatedWeights] = useState<Partial<Record<Aspect, number>>>({});

  useEffect(() => {
    if (previousStep.current !== step) {
      previousStep.current = step;
      headingRef.current?.focus();
    }
  }, [step]);

  function moveTo(next: Step) {
    setValidationError("");
    setStep(next);
    onStepChange(next);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!audio) {
      setValidationError("Choose a reference audio file.");
      return;
    }
    if (step === 0) {
      moveTo(1);
      return;
    }
    if (step === 1) {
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
      setValidatedWeights(values);
      moveTo(2);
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
        weights: validatedWeights,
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
    <section className="panel wizard" aria-labelledby="search-heading">
      <div className="wizard-progress">
        <p className="step-count" role="status">Step {step + 1} of {steps.length}</p>
        <ol className="wizard-steps" aria-label="Search steps">
          {steps.map((label, index) => <li key={label}
            className={index < step ? "is-complete" : undefined}
            aria-current={index === step ? "step" : undefined}>
            <span className="step-index" aria-hidden="true">{index + 1}</span>
            <span>{label}</span>
          </li>)}
        </ol>
      </div>
      <div className="section-heading">
        <h2 id="search-heading" ref={headingRef} tabIndex={-1}>
          {step === 0 ? "Choose a reference" : step === 1 ? "Choose what matters" : "Review your search"}
        </h2>
      </div>
      <form id="search-form" noValidate onSubmit={submit} onChangeCapture={() => setValidationError("")}>
        <div className="step-pane" hidden={step !== 0}>
          <p className="hint">Pick a song you already like. We compare the whole recording.</p>
          <div className="upload-zone">
            <label htmlFor="audio">Reference audio</label>
            <input id="audio" type="file" accept=".wav,.flac,.ogg,audio/wav,audio/flac,audio/ogg" required
              onChange={(event) => setAudio(event.target.files?.[0] ?? null)} />
            {audio && <p className="file-selected">Selected: <strong>{audio.name}</strong></p>}
          </div>
          <p className="hint">WAV, FLAC, or OGG. Use only files you can analyze; uploads stay temporary unless approved for enrollment.</p>
        </div>
        <div className="step-pane" hidden={step !== 1}>
          <fieldset>
            <legend>Matching aspects</legend>
            <p className="hint">Select what matters in the song. Unavailable aspects are ignored.</p>
            <div className="aspect-toolbar">
              <span className="selected-count">{selected.length} selected</span>
              <button type="button" className="secondary" onClick={() => { setSelected([...ASPECTS]); setValidationError(""); }}>Select all</button>
              <button type="button" className="secondary" onClick={() => { setSelected([]); setValidationError(""); }}>Clear all</button>
            </div>
            <div id="aspects" className="aspect-grid">
              {ASPECTS.map((aspect) => (
                <label className="aspect" key={aspect}>
                  <input type="checkbox" checked={selected.includes(aspect)} onChange={(event) => {
                    setSelected((current) => event.target.checked
                      ? ASPECTS.filter((item) => item === aspect || current.includes(item))
                      : current.filter((item) => item !== aspect));
                  }} />
                  <span>{aspect}</span>
                </label>
              ))}
            </div>
            <details className="weight-settings">
              <summary>Adjust aspect weights</summary>
              <p className="hint">Weights set relative contribution and default to 1. At least one selected weight must be positive.</p>
              <div className="weight-grid">
                {selected.map((aspect) => <label className="weight-control" key={aspect}>
                  {aspect}
                  <input type="number" aria-label={`${aspect} weight`} min="0" step="any"
                    value={weights[aspect]}
                    onChange={(event) => setWeights((current) => ({ ...current, [aspect]: event.target.value }))} />
                </label>)}
              </div>
            </details>
          </fieldset>
        </div>
        <div className="step-pane" hidden={step !== 2}>
          <div className="review-summary" aria-label="Search summary">
            <div className="review-row"><span>Reference</span><strong>{audio?.name}</strong></div>
            <div className="review-row"><span>Match</span><strong>{selected.length === ASPECTS.length
              ? "All 10 aspects" : selected.join(", ")}</strong></div>
          </div>
          <details className="enrollment">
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
        </div>
        <div className="step-actions">
          {step > 0 && <button className="secondary" type="button" onClick={() => moveTo(step === 2 ? 1 : 0)}>Back</button>}
          <button className="primary" type="submit" id="submit" disabled={pending}>
            {step === 0 ? "Continue to sound" : step === 1 ? "Review search" : "Analyze reference"}
          </button>
        </div>
        {validationError && <p id="search-error" className="message error" role="alert">{validationError}</p>}
      </form>
    </section>
  );
}
