import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorMessage, sendFeedback, type Aspect, type SearchHit, type SearchJob } from "../api";

function percent(value: number | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "Not available";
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
          <h3>{hit.title || hit.track_id}</h3><p>{hit.artist || "Unknown artist"}</p>
        </div>
        <div className="score">{percent(hit.score)}<small>Similarity</small></div>
      </div>
      <div className="metrics"><span>Coverage {percent(hit.coverage)}</span><span>ID: {hit.track_id}</span></div>
      <div className="aspect-states">
        {aspects.map((name) => {
          const info = hit.aspects?.[name];
          const detail: { state?: string; score?: number; quality?: string[] } =
            typeof info === "number" ? { state: "compared", score: info }
              : info && typeof info === "object" ? info : { state: "not compared" };
          return <span key={name} className="aspect-state">
            {name}: {detail.state ?? "unknown"}
            {typeof detail.score === "number" ? ` · ${percent(detail.score)}` : ""}
            {"quality" in detail && Array.isArray(detail.quality) && detail.quality.length
              ? ` · ${detail.quality.join(", ")}` : ""}
          </span>;
        })}
      </div>
      {hit.explanation?.map((line, index) => <p key={`${line}-${index}`}>{line}</p>)}
      <div className="metrics">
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
  let message = "Your results will appear here after analysis.";
  if (uploading) message = "Uploading reference…";
  else if (error) message = `Search could not be completed: ${error}`;
  else if (status === "completed") {
    message = `Job ${jobId} complete. ${count === 0 ? "No eligible comparable matches were found."
      : count < 5 ? `Showing ${count} of up to five eligible matches.` : "Showing the five highest-scoring matches."}`;
  } else if (job && isTerminal(status)) {
    const detail = typeof job.error === "string" ? job.error : job.error?.message;
    message = `Job ${jobId} ${status}${detail ? `: ${detail}` : "."}`;
  } else if (job) message = `Job ${jobId} · ${job.stage || status}`;
  else if (jobId) message = `Waiting for job ${jobId}…`;

  const progress = job?.progress;
  const enrollment = job?.enrollment;
  return (
    <section className="panel results-panel" aria-labelledby="results-heading">
      <div className="section-heading">
        <div><p className="eyebrow">02 / RESULTS</p><h2 id="results-heading">Closest matches</h2></div>
        <span className="pill">TOP FIVE</span>
      </div>
      <p className="hint">Similarity is a normalized model score, not a probability of enjoyment. Coverage shows the share of selected, available reference weight compared.</p>
      <div id="job-status" className="status" role="status" aria-live="polite">{message}</div>
      {typeof progress === "number" && Number.isFinite(progress) && !isTerminal(status) &&
        <progress id="progress" max="100" value={Math.max(0, Math.min(100, progress <= 1 ? progress * 100 : progress))} aria-label="Analysis progress" />}
      {enrollment && <p id="enrollment-status" className="hint" aria-live="polite">
        Enrollment: {enrollment.status}{enrollment.reason ? ` — ${enrollment.reason}` : ""}
        {enrollment.track_id ? ` · Track ${enrollment.track_id}` : ""}.
        {typeof enrollment.training_permitted === "boolean"
          ? ` Training permitted: ${enrollment.training_permitted ? "yes" : "no"}.`
          : " Training requires separate permission."}
      </p>}
      <div id="results" className="cards">
        {status === "completed" && job?.results?.slice(0, 5).map((hit) =>
          <ResultCard key={hit.track_id} hit={hit} aspects={aspects} profileId={profileId} queryId={jobId || ""} />)}
      </div>
    </section>
  );
}
