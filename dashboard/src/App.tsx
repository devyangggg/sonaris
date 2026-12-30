import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ASPECTS, errorMessage, getSearchJob, uploadReference, type Aspect } from "./api";
import { Catalogue } from "./components/Catalogue";
import { ProfilePanel } from "./components/Profile";
import { isTerminal, Results } from "./components/Results";
import { SearchForm, type SearchSubmission } from "./components/SearchForm";

const views = [
  { id: "discover", label: "Discover" },
  { id: "catalogue", label: "Catalogue" },
  { id: "profile", label: "Profile" },
] as const;

type View = "home" | (typeof views)[number]["id"];

export function App() {
  const client = useQueryClient();
  const [view, setView] = useState<View>("home");
  const [hasStarted, setHasStarted] = useState(false);
  const [stage, setStage] = useState<"form" | "results">("form");
  const [searchKey, setSearchKey] = useState(0);
  const [jobId, setJobId] = useState<string | null>(null);
  const [submittedAspects, setSubmittedAspects] = useState<Aspect[]>([...ASPECTS]);
  const [profileId, setProfileId] = useState("local");
  const mainRef = useRef<HTMLElement>(null);
  const previousView = useRef<View>("home");
  const submissionId = useRef(0);
  const upload = useMutation({
    mutationFn: ({ audio, options }: SearchSubmission & { requestId: number }) => uploadReference(audio, options),
    onSuccess: ({ job_id }, request) => {
      if (request.requestId === submissionId.current) setJobId(job_id);
    },
  });
  const job = useQuery({
    queryKey: ["search-job", jobId],
    queryFn: () => getSearchJob(jobId!),
    enabled: jobId !== null,
    refetchInterval: (query) => isTerminal(query.state.data?.status) ? false : 1500,
    retry: false,
  });

  useEffect(() => {
    if (job.data?.enrollment?.status === "enrolled") {
      void client.invalidateQueries({ queryKey: ["catalogue"] });
    }
  }, [client, job.data?.enrollment?.status, jobId]);

  useEffect(() => {
    if (previousView.current !== view) {
      previousView.current = view;
      mainRef.current?.focus({ preventScroll: true });
      (document.scrollingElement ?? document.documentElement).scrollTop = 0;
    }
  }, [view]);

  function showView(next: View) {
    if (next === "discover") setHasStarted(true);
    setView(next);
  }

  function submit(submission: SearchSubmission) {
    const requestId = ++submissionId.current;
    upload.reset();
    setJobId(null);
    setSubmittedAspects(submission.options.aspects);
    setStage("results");
    upload.mutate({ ...submission, requestId });
  }

  function editSearch() {
    submissionId.current += 1;
    upload.reset();
    setJobId(null);
    setStage("form");
  }

  function newSearch() {
    editSearch();
    setSearchKey((current) => current + 1);
  }

  const error = upload.isError ? errorMessage(upload.error) : job.isError ? errorMessage(job.error) : undefined;
  return <>
    <header className="topbar"><div className={`shell${view === "home" ? " is-home" : ""}`}>
      {view === "home"
        ? <span className="brand">SONARIS</span>
        : <button className="brand" type="button" onClick={() => showView("home")}>SONARIS</button>}
      <nav className="view-nav" aria-label="Main views">
        {view === "home"
          ? <button type="button" onClick={() => showView("catalogue")}>Catalogue</button>
          : views.map((destination) => <button key={destination.id} type="button"
            className={view === destination.id ? "active" : undefined}
            aria-current={view === destination.id ? "page" : undefined}
            onClick={() => showView(destination.id)}>
            {destination.label}
          </button>)}
      </nav>
      <a className="header-github" href="https://github.com/devyangggg/sonaris" target="_blank"
        rel="noopener noreferrer">GitHub</a>
    </div></header>
    <main className={`shell main-view${view === "home" ? " home-view" : ""}`} ref={mainRef} tabIndex={-1}
      aria-label={view === "home" ? "Home" : views.find((item) => item.id === view)?.label}>
      {view === "home" && <section className="landing" aria-labelledby="landing-heading">
        <h1 id="landing-heading" className="landing-title">Start with a song.<br />
          <span className="landing-highlight">Find your next one.</span>
        </h1>
        <div className="landing-actions">
          <button type="button" className="primary" onClick={() => showView("discover")}>Start</button>
          <button type="button" className="secondary" onClick={() => showView("catalogue")}>See catalogue</button>
        </div>
        <ol className="landing-steps" aria-label="How it works">
          <li><span aria-hidden="true">01</span>Upload a song</li>
          <li><span aria-hidden="true">02</span>Choose what matters</li>
          <li><span aria-hidden="true">03</span>Explore up to five matches</li>
        </ol>
      </section>}
      {hasStarted && <div className="workspace" hidden={view !== "discover"}>
        <div hidden={stage !== "form"}>
          <SearchForm key={searchKey} onSubmit={submit} pending={upload.isPending} />
        </div>
        {stage === "results" && <div className="results-surface">
          <div className="results-actions">
            <button type="button" className="secondary" onClick={editSearch}>Edit search</button>
            <button type="button" className="secondary" onClick={newSearch}>New search</button>
          </div>
          <Results jobId={jobId} job={job.data} aspects={submittedAspects} profileId={profileId}
            uploading={upload.isPending} error={error} />
        </div>}
      </div>}
      {view === "catalogue" && <Catalogue />}
      {view === "profile" && <ProfilePanel profileId={profileId} onProfileIdChange={setProfileId} />}
    </main>
    <footer className="shell">
      <span>Made by</span>{" "}
      <a href="https://www.linkedin.com/in/devyang-sharma/" target="_blank"
        rel="noopener noreferrer">Devyang</a>
    </footer>
  </>;
}
