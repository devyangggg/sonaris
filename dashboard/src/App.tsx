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

type View = (typeof views)[number]["id"];

export function App() {
  const client = useQueryClient();
  const [view, setView] = useState<View>("discover");
  const [stage, setStage] = useState<"form" | "results">("form");
  const [formStep, setFormStep] = useState(0);
  const [searchKey, setSearchKey] = useState(0);
  const [jobId, setJobId] = useState<string | null>(null);
  const [submittedAspects, setSubmittedAspects] = useState<Aspect[]>([...ASPECTS]);
  const [profileId, setProfileId] = useState("local");
  const mainRef = useRef<HTMLElement>(null);
  const previousView = useRef<View>("discover");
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
      mainRef.current?.focus();
    }
  }, [view]);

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
    setFormStep(0);
    setSearchKey((current) => current + 1);
  }

  const error = upload.isError ? errorMessage(upload.error) : job.isError ? errorMessage(job.error) : undefined;
  return <>
    <header className="topbar"><div className="shell">
      <button className="brand" type="button" onClick={() => { setView("discover"); mainRef.current?.focus(); }}>
        SONARIS <span> / song discovery</span>
      </button>
      <nav className="view-nav" aria-label="Main views">
        {views.map((destination) => <button key={destination.id} type="button"
          className={view === destination.id ? "active" : undefined}
          aria-current={view === destination.id ? "page" : undefined}
          onClick={() => setView(destination.id)}>
          {destination.label}
        </button>)}
      </nav>
    </div></header>
    <main className="shell main-view" ref={mainRef} tabIndex={-1} aria-label={views.find((item) => item.id === view)?.label}>
      {view === "discover" && stage === "form" && formStep === 0 && <section className="hero">
        <h1>Start with a song.<br /><em>Find your next one.</em></h1>
        <p>Upload a reference, choose the sound to match, and explore up to five tracks from your approved catalogue.</p>
      </section>}
      <div className="workspace" hidden={view !== "discover"}>
        <div hidden={stage !== "form"}>
          <SearchForm key={searchKey} onSubmit={submit} onStepChange={setFormStep} pending={upload.isPending} />
        </div>
        {stage === "results" && <div className="results-surface">
          <div className="results-actions">
            <button type="button" className="secondary" onClick={editSearch}>Edit search</button>
            <button type="button" className="secondary" onClick={newSearch}>New search</button>
          </div>
          <Results jobId={jobId} job={job.data} aspects={submittedAspects} profileId={profileId}
            uploading={upload.isPending} error={error} />
        </div>}
      </div>
      {view === "catalogue" && <Catalogue />}
      {view === "profile" && <ProfilePanel profileId={profileId} onProfileIdChange={setProfileId} />}
    </main>
    <footer className="shell">SONARIS <span> / whole-song comparison · no playback</span></footer>
  </>;
}
