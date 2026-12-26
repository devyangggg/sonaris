import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorMessage, getProfile, resetProfile } from "../api";

export function ProfilePanel({ profileId, onProfileIdChange }: {
  profileId: string;
  onProfileIdChange: (value: string) => void;
}) {
  const client = useQueryClient();
  const [loadedId, setLoadedId] = useState<string | null>(null);
  const profile = useQuery({
    queryKey: ["profile", loadedId],
    queryFn: () => getProfile(loadedId!),
    enabled: loadedId !== null,
    retry: false,
  });
  const reset = useMutation({
    mutationFn: resetProfile,
    onSuccess: (_result, id) => {
      void client.removeQueries({ queryKey: ["profile", id] });
      setLoadedId(null);
    },
  });

  function view(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = profileId.trim();
    if (id === loadedId) void profile.refetch();
    else setLoadedId(id);
  }

  function remove() {
    const id = profileId.trim();
    if (id && window.confirm(`Delete profile ${id} and its feedback?`)) reset.mutate(id);
  }

  return (
    <section className="panel lower" id="profile" aria-labelledby="profile-heading">
      <div className="section-heading">
        <div><p className="eyebrow">04 / FEEDBACK</p><h2 id="profile-heading">Local profile</h2></div>
      </div>
      <p className="hint">Feedback is explicit and local. Likes and dislikes are available on result cards.</p>
      <form className="inline-form" onSubmit={view}>
        <label className="sr-only" htmlFor="profile-id">Profile ID</label>
        <input id="profile-id" placeholder="Local profile ID" value={profileId} required
          onChange={(event) => onProfileIdChange(event.target.value)} />
        <button className="secondary" type="submit">View profile</button>
        <button className="secondary danger" type="button" disabled={reset.isPending} onClick={remove}>Reset profile</button>
      </form>
      <p className="hint" role="status">{reset.isError ? `Could not reset profile: ${errorMessage(reset.error)}`
        : profile.isError ? `Profile unavailable: ${errorMessage(profile.error)}`
          : profile.isPending && loadedId ? "Loading profile…" : loadedId ? "Local profile" : "No profile loaded."}</p>
      {profile.data && loadedId && <pre className="data-list">{JSON.stringify(profile.data, null, 2)}</pre>}
    </section>
  );
}
