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
      setLoadedId((current) => current === id ? null : current);
    },
  });

  function view(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = profileId.trim();
    if (!id) return;
    reset.reset();
    if (id === loadedId) void profile.refetch();
    else setLoadedId(id);
  }

  function remove() {
    if (loadedId && profileId.trim() === loadedId &&
        window.confirm(`Delete profile ${loadedId} and its feedback?`)) reset.mutate(loadedId);
  }

  return (
    <section className="panel lower" id="profile" aria-labelledby="profile-heading">
      <div className="section-heading">
        <h2 id="profile-heading">Local profile</h2>
      </div>
      <p className="hint">Feedback is explicit and local. Likes and dislikes are available on result cards.</p>
      <form className="inline-form" onSubmit={view}>
        <label className="sr-only" htmlFor="profile-id">Profile ID</label>
        <input id="profile-id" placeholder="Local profile ID" value={profileId} required
          onChange={(event) => onProfileIdChange(event.target.value)} />
        <button className="secondary" type="submit">View profile</button>
        <button className="secondary danger" type="button" disabled={reset.isPending || !loadedId || profileId.trim() !== loadedId}
          onClick={remove}>Reset profile</button>
      </form>
      <p className="hint" role={reset.isError || profile.isError ? "alert" : "status"}>{reset.isError ? `Could not reset profile: ${errorMessage(reset.error)}. Try again.`
        : reset.isPending ? "Resetting profile…"
          : profile.isError ? `Profile unavailable: ${errorMessage(profile.error)}. Check the ID and try again.`
            : profile.isFetching && loadedId ? "Loading profile…"
              : reset.isSuccess ? "Profile and its feedback were reset."
                : loadedId ? "Local profile loaded." : "Enter a profile ID and select View profile."}</p>
      {profile.data && loadedId && <div className="profile-summary">
        <h3>Profile {loadedId}</h3>
        <p>{profile.data.observation_count} {profile.data.observation_count === 1 ? "feedback event" : "feedback events"}</p>
        {profile.data.events.length ? <ul className="feedback-list">
          {Object.entries(profile.data.events.reduce<Record<string, number>>((counts, event) => {
            counts[event.event_type] = (counts[event.event_type] ?? 0) + 1;
            return counts;
          }, {})).map(([type, count]) => <li key={type}>
            {type === "like" ? "Liked" : type === "dislike" ? "Disliked" : type === "aspect_match" ? "Aspect feedback" : "Other feedback"}: {count}
          </li>)}
        </ul> : <p>No feedback recorded for this profile.</p>}
      </div>}
    </section>
  );
}
