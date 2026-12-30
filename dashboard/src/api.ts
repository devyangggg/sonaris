export const ASPECTS = [
  "rhythm", "drums", "bass", "melody", "harmony", "vocals", "lyrics", "production", "structure", "overall",
] as const;
export type Aspect = (typeof ASPECTS)[number];

export interface SearchOptions {
  aspects: Aspect[];
  weights: Partial<Record<Aspect, number>>;
  filters: { exclude_same_recording: true };
  catalogue_enrollment?: {
    requested: true;
    approved_rights_record_id: string;
    owner_id: string;
    title: string;
    artist: string;
  };
}

export interface SearchHit {
  track_id: string;
  title: string;
  artist: string;
  rank: number;
  score: number;
  coverage: number;
  aspects: Partial<Record<Aspect, number | { score?: number; state?: string; quality?: string[] }>>;
  explanation?: string[];
}

export interface SearchJob {
  job_id: string;
  status: string;
  stage?: string;
  progress?: number;
  results?: SearchHit[];
  enrollment?: { status: string; reason?: string; track_id?: string; training_permitted?: boolean };
  error?: { code?: string; message?: string } | string;
}

export interface Track {
  track_id: string;
  title: string;
  artist: string;
  analysis_status?: string;
  duration_s?: number | null;
}

export interface TrackPage {
  tracks: Track[];
  next_cursor: number | null;
}

export interface TrackAnalysis {
  track_id: string;
  version: string;
  duration_s: number;
  features: Record<string, { state: string; descriptors: unknown; quality: string[]; version: string }>;
}

export interface Profile {
  profile_id: string;
  observation_count: number;
  events: Array<{ track_id: string; event_type: string; query_id?: string }>;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options);
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const payload = data as { error?: { message?: string } | string; detail?: string } | null;
    const detail = payload?.error ?? payload?.detail;
    const message = typeof detail === "string" ? detail : detail?.message;
    throw new Error(message || (response.status === 404 ? "Not found or expired." : `Request failed (${response.status}).`));
  }
  return data as T;
}

export function uploadReference(audio: File, options: SearchOptions): Promise<{ job_id: string }> {
  const form = new FormData();
  form.append("audio", audio);
  form.append("options", JSON.stringify(options));
  return request("/v1/search/jobs", { method: "POST", body: form });
}

export function getSearchJob(jobId: string): Promise<SearchJob> {
  return request(`/v1/search/jobs/${encodeURIComponent(jobId)}`);
}

export function getTracks(query: string, cursor: number): Promise<TrackPage> {
  const params = new URLSearchParams({ query, limit: "8", cursor: String(cursor) });
  return request(`/v1/tracks?${params}`);
}

export function getTrackAnalysis(trackId: string): Promise<TrackAnalysis> {
  return request(`/v1/tracks/${encodeURIComponent(trackId)}/analysis`);
}

export function sendFeedback(profileId: string, trackId: string, eventType: "like" | "dislike", queryId: string): Promise<void> {
  return request("/v1/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      profile_id: profileId,
      track_id: trackId,
      event_type: eventType,
      idempotency_key: crypto.randomUUID(),
      query_id: queryId,
    }),
  });
}

export function getProfile(profileId: string): Promise<Profile> {
  return request(`/v1/profiles/${encodeURIComponent(profileId)}`);
}

export function resetProfile(profileId: string): Promise<void> {
  return request(`/v1/profiles/${encodeURIComponent(profileId)}`, { method: "DELETE" });
}
