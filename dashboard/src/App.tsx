import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ASPECTS, errorMessage, getSearchJob, uploadReference, type Aspect } from "./api";
import { Catalogue } from "./components/Catalogue";
import { ProfilePanel } from "./components/Profile";
import { isTerminal, Results } from "./components/Results";
import { SearchForm, type SearchSubmission } from "./components/SearchForm";

export function App() {
  const client = useQueryClient();
  const [jobId, setJobId] = useState<string | null>(null);
  const [submittedAspects, setSubmittedAspects] = useState<Aspect[]>([...ASPECTS]);
  const [profileId, setProfileId] = useState("local");
  const upload = useMutation({
    mutationFn: ({ audio, options }: SearchSubmission) => uploadReference(audio, options),
    onSuccess: ({ job_id }) => setJobId(job_id),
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

  function submit(submission: SearchSubmission) {
    upload.reset();
    setJobId(null);
    setSubmittedAspects(submission.options.aspects);
    upload.mutate(submission);
  }

  const error = upload.isError ? errorMessage(upload.error) : job.isError ? errorMessage(job.error) : undefined;
  return <>
    <header className="topbar"><div className="shell">
      <a className="brand" href="#search">SONARIS <span> / music intelligence</span></a>
      <nav aria-label="Main navigation"><a href="#search">Search</a><a href="#catalogue">Catalogue</a><a href="#profile">Profile</a></nav>
    </div></header>
    <main className="shell">
      <section className="hero" id="search">
        <h1>Start with a song.<br /><em>Find your next one.</em></h1>
        <p>Upload a song you like, choose what to match, and explore up to five tracks from your approved catalogue.</p>
      </section>
      <div className="workspace">
        <SearchForm onSubmit={submit} pending={upload.isPending} />
        <Results jobId={jobId} job={job.data} aspects={submittedAspects} profileId={profileId}
          uploading={upload.isPending} error={error} />
      </div>
      <Catalogue />
      <ProfilePanel profileId={profileId} onProfileIdChange={setProfileId} />
    </main>
    <footer className="shell">SONARIS <span> / whole-song comparison · no playback</span></footer>
  </>;
}
