import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorMessage, sendFeedback, type Aspect, type SearchHit, type SearchJob } from "../api";

function percent(value: number | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "Not available";
}

function score(value: number | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(1)} / 100` : "Not available";
}

function ResultCard({ hit, aspects, profileId, queryId }: {
  hit: SearchHit;
  aspects: Aspect[];
  profileId: string;
  queryId: string;
}) {
  const client = useQueryClient();
  const feedback = useMutation({
    mutationFn: (eventType: "like" | "dislike") => sendFeedback(profileId, hit.track_id, eventType, queryId),
    onSuccess: () => client.invalidateQueries({ queryKey: ["profile", profileId] }),
  });

  return (
    <article className="card">
      <div className="card-head">
        <div><span className="rank">{String(hit.rank).padStart(2, "0")}</span>
          <h3>{hit.title || "Untitled track"}</h3><p>{hit.artist || "Unknown artist"}</p>
        </div>
        <div className="score">{score(hit.score)}<small>Match score</small></div>
      </div>
      <div className="metrics"><span>Coverage {percent(hit.coverage)}</span></div>
      <details className="result-detail">
        <summary>Compared aspects</summary>
        <div className="aspect-states">
          {aspects.map((name) => {
            const info = hit.aspects?.[name];
            const detail: { state?: string; score?: number; quality?: string[] } =
              typeof info === "number" ? { state: "compared", score: info }
                : info && typeof info === "object" ? info : { state: "not compared" };
            return <span key={name} className="aspect-state">
              {name}: {detail.state ?? "unknown"}
              {typeof detail.score === "number" ? ` · ${score(detail.score)}` : ""}
              {"quality" in detail && Array.isArray(detail.quality) && detail.quality.length
                ? ` · ${detail.quality.join(", ")}` : ""}
            </span>;
          })}
        </div>
        {hit.explanation?.map((line, index) => <p key={`${line}-${index}`}>{line}</p>)}
      </details>
      <div className="result-actions">
        {(["like", "dislike"] as const).map((eventType) =>
          <button key={eventType} type="button" className="secondary" disabled={feedback.isPending || !profileId.trim()}
            onClick={() => feedback.mutate(eventType)}>
            {feedback.isSuccess && feedback.variables === eventType
              ? eventType === "like" ? "Liked ✓" : "Disliked ✓"
              : eventType === "like" ? "Like" : "Dislike"}
          </button>,
        )}
      </div>
      {feedback.isError && <p className="message error" role="alert">Feedback: {errorMessage(feedback.error)}</p>}
    </article>
  );
}

const terminal: Record<string, true> = {
  completed: true, complete: true, success: true, succeeded: true,
  failed: true, error: true, cancelled: true, canceled: true, expired: true,
};
export function isTerminal(status: string | undefined): boolean {
  return status !== undefined && Boolean(terminal[status.toLowerCase()]);
}

export function Results({ jobId, job, aspects, profileId, uploading, error }: {
  jobId: string | null;
  job?: SearchJob;
  aspects: Aspect[];
  profileId: string;
  uploading: boolean;
  error?: string;
}) {
  const status = job?.status.toLowerCase();
  const count = job?.results?.length ?? 0;
  const completed = status === "completed" || status === "complete" || status === "success" || status === "succeeded";
  const failed = Boolean(error || (job && isTerminal(status) && !completed));
  const pending = !failed && !completed && (uploading || Boolean(jobId));
  const state = failed ? "error" : completed ? "complete" : pending ? "pending" : "idle";
  let message = "Choose a reference and matching aspects to start a search.";
  if (error) message = `Search could not be completed: ${error}`;
  else if (failed) {
    const detail = typeof job?.error === "string" ? job.error : job?.error?.message;
    message = `Search ${status}${detail ? `: ${detail}` : "."} Try another search.`;
  } else if (completed) {
    message = count === 0 ? "No eligible comparable matches were found. Try different aspects or a different reference."
      : count < 5 ? `Showing ${count} of up to five eligible matches.` : "Showing the five highest-scoring matches.";
  } else if (uploading) message = "Uploading reference…";
  else if (job) message = `Analyzing reference · ${job.stage || status}`;
  else if (jobId) message = "Waiting for analysis…";

  const progress = job?.progress;
  const enrollment = job?.enrollment;
  return (
    <section className="panel results-panel" aria-labelledby="results-heading">
      <div className="section-heading">
        <h2 id="results-heading">Closest matches</h2>
      </div>
      <p className="results-intro">Scores rank audio similarity from 0–100, not how much you will like a track. Coverage shows how much of your chosen sound could be compared.</p>
      <div id="job-status" className={`status status--${state}`} role={failed ? "alert" : "status"}>{message}</div>
      {pending && <progress id="progress" max="100"
        value={typeof progress === "number" && Number.isFinite(progress) ? Math.max(0, Math.min(100, progress <= 1 ? progress * 100 : progress)) : undefined}
        aria-label="Search progress" />}
      {enrollment && <p id="enrollment-status" className="hint" aria-live="polite">
        Enrollment: {enrollment.status}{enrollment.reason ? ` — ${enrollment.reason}` : ""}.
        {typeof enrollment.training_permitted === "boolean"
          ? ` Training permitted: ${enrollment.training_permitted ? "yes" : "no"}.`
          : " Training requires separate permission."}
      </p>}
      <div id="results" className="cards">
        {completed && job?.results?.slice(0, 5).map((hit) =>
          <ResultCard key={hit.track_id} hit={hit} aspects={aspects} profileId={profileId} queryId={jobId || ""} />)}
      </div>
    </section>
  );
}
