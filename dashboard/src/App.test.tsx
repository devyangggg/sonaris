import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { "Content-Type": "application/json" },
});

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><App /></QueryClientProvider>);
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("landing offers both catalogue actions and a GitHub link without fetching tracks", async () => {
  const fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  mount();
  expect(screen.getByRole("heading", { level: 1, name: "Start with a song. Find your next one." })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Start" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "See catalogue" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Catalogue" })).toBeTruthy();
  const github = screen.getByRole("link", { name: "GitHub" }) as HTMLAnchorElement;
  expect(github.href).toBe("https://github.com/devyangggg/sonaris");
  expect(github.target).toBe("_blank");
  expect(github.rel).toContain("noopener");
  const steps = screen.getByRole("list", { name: "How it works" });
  expect(within(steps).getByText("Upload a song")).toBeTruthy();
  expect(within(steps).getByText("Choose what matters")).toBeTruthy();
  expect(within(steps).getByText("Explore up to five matches")).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Choose a reference" })).toBeNull();
  expect(screen.queryByLabelText("Reference audio")).toBeNull();
  expect(screen.queryByLabelText("Search catalogue")).toBeNull();
  expect(screen.queryByLabelText("Profile ID")).toBeNull();
  expect(screen.queryByRole("button", { name: "Discover" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Profile" })).toBeNull();
  const footer = screen.getByRole("contentinfo");
  expect(footer.textContent?.trim()).toBe("Made by Devyang");
  const linkedin = within(footer).getByRole("link", { name: "Devyang" }) as HTMLAnchorElement;
  expect(linkedin.href).toBe("https://www.linkedin.com/in/devyang-sharma/");
  expect(linkedin.target).toBe("_blank");
  expect(linkedin.rel).toContain("noopener");
  expect(fetchMock).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Start" }));
  expect(screen.getByRole("heading", { name: "Choose a reference" })).toBeTruthy();
  expect(screen.getByLabelText("Reference audio")).toBeTruthy();
});

test("header Catalogue opens the same in-app browsing view", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => response({ tracks: [], next_cursor: null })));
  mount();
  const url = window.location.href;
  await userEvent.click(screen.getByRole("button", { name: "Catalogue" }));
  await screen.findByText(/No approved tracks yet/);
  expect(screen.getByRole("contentinfo").textContent?.trim()).toBe("Made by Devyang");
  expect(window.location.href).toBe(url);
  await userEvent.click(screen.getByRole("button", { name: "SONARIS" }));
  expect(screen.getByRole("heading", { level: 1, name: "Start with a song. Find your next one." })).toBeTruthy();
});

test("catalogue entry and Discover navigation stay on the same URL", async () => {
  const fetchMock = vi.fn(async () => response({ tracks: [], next_cursor: null }));
  vi.stubGlobal("fetch", fetchMock);
  mount();
  const user = userEvent.setup();
  const url = window.location.href;
  await user.click(screen.getByRole("button", { name: "See catalogue" }));
  await screen.findByText(/No approved tracks yet/);
  expect(screen.getByLabelText("Search catalogue")).toBeTruthy();
  expect(fetchMock).toHaveBeenCalled();
  expect(window.location.href).toBe(url);
  await user.click(screen.getByRole("button", { name: "Discover" }));
  expect(screen.getByRole("heading", { name: "Choose a reference" })).toBeTruthy();
  expect(window.location.href).toBe(url);
});

test("returning home through the brand preserves an unfinished search draft", async () => {
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "draft.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Clear all" }));
  await user.click(screen.getByRole("checkbox", { name: "drums" }));
  await user.click(screen.getByRole("button", { name: /SONARIS/i }));
  expect(screen.getByRole("heading", { level: 1, name: "Start with a song. Find your next one." })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Start" }));
  expect((screen.getByRole("checkbox", { name: "drums" }) as HTMLInputElement).checked).toBe(true);
  await user.click(screen.getByRole("button", { name: "Back" }));
  expect(within(document.querySelector(".step-pane:not([hidden])") as HTMLElement).getByText(/draft\.wav/)).toBeTruthy();
});

test("does not move focus into the wizard when it first opens", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<StrictMode><QueryClientProvider client={client}><App /></QueryClientProvider></StrictMode>);
  expect(document.activeElement).not.toBe(screen.getByRole("main"));
  await userEvent.click(screen.getByRole("button", { name: "Start" }));
  expect(document.activeElement).not.toBe(screen.getByRole("heading", { name: "Choose a reference" }));
});

test("uploads a chosen aspect, shows only five ranked matches and stores feedback", async () => {
  let feedbackRecorded = false;
  const hits = Array.from({ length: 6 }, (_, index) => ({
    track_id: `t${index + 1}`, title: `Numeric track ${index + 1}`, artist: "Synthetic signal",
    rank: index + 1, score: 0.9 - index * 0.05, coverage: 1,
    aspects: { drums: 0.8 - index * 0.04 },
  }));
  const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    if (path === "/v1/search/jobs" && init?.method === "POST") return response({ job_id: "q1" }, 202);
    if (path === "/v1/search/jobs/q1") return response({
      job_id: "q1", status: "completed", results: hits,
      enrollment: { status: "enrolled", track_id: "new-track", training_permitted: false },
    });
    if (path === "/v1/feedback") { feedbackRecorded = true; return response({ status: "recorded" }, 201); }
    if (path === "/v1/profiles/local") return response({
      profile_id: "local", events: feedbackRecorded ? [{ track_id: "t1", event_type: "like" }] : [],
      observation_count: feedbackRecorded ? 1 : 0,
    });
    throw new Error(`Unexpected request ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("crypto", { randomUUID: () => "feedback-1" });
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "numeric.wav", { type: "audio/wav" }));
  expect((screen.getByLabelText("Reference audio") as HTMLInputElement).files?.length).toBe(1);
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  expect(screen.queryByRole("heading", { name: /Start with a song/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Clear all" }));
  await user.click(screen.getByRole("checkbox", { name: "drums" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByText("Optional catalogue enrollment"));
  await user.click(screen.getByLabelText("Request enrollment"));
  await user.type(screen.getByLabelText("Approved rights record ID"), "approved-r1");
  await user.type(screen.getByLabelText("Uploader / owner ID"), "local-owner");
  await user.type(screen.getByLabelText("Track title"), "Numeric query");
  await user.type(screen.getByLabelText("Artist"), "Synthetic signal");
  await user.click(screen.getByRole("button", { name: /Analyze reference/i }));

  await screen.findByText(/Showing the five highest-scoring matches/);
  const results = document.querySelector("#results");
  expect(results).not.toBeNull();
  expect(within(results as HTMLElement).getAllByRole("article")).toHaveLength(5);
  expect(screen.queryByText("Numeric track 6")).toBeNull();
  expect(within(results as HTMLElement).getByText("90.0 / 100")).toBeTruthy();
  expect(within(results as HTMLElement).getAllByText("Coverage 100.0%")).toHaveLength(5);
  expect(screen.getByText(/Enrollment: enrolled/)).toBeTruthy();
  expect(screen.getByText(/Training permitted: no/)).toBeTruthy();

  const upload = fetchMock.mock.calls.find(([path, init]) => path === "/v1/search/jobs" && init?.method === "POST");
  expect(upload).toBeDefined();
  const body = upload![1]!.body as FormData;
  const options = JSON.parse(String(body.get("options")));
  expect(options.aspects).toEqual(["drums"]);
  expect(options.weights).toEqual({ drums: 1 });
  expect(options.limit).toBeUndefined();
  expect(options.catalogue_enrollment.approved_rights_record_id).toBe("approved-r1");

  await user.click(within(results as HTMLElement).getAllByRole("button", { name: "Like" })[0]);
  await screen.findByRole("button", { name: "Liked ✓" });
  await user.click(screen.getByRole("button", { name: "Profile" }));
  await user.click(screen.getByRole("button", { name: "View profile" }));
  await waitFor(() => expect(screen.getByText("1 feedback event")).toBeTruthy());
  expect(screen.getByText("Liked: 1")).toBeTruthy();
});

test("requires a reference before continuing", async () => {
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  expect(screen.getByRole("heading", { name: "Choose a reference" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Choose what matters" })).toBeNull();
});

test("back and view navigation preserve the draft without changing the URL", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    throw new Error(`Unexpected request ${path}`);
  }));
  mount();
  const user = userEvent.setup();
  const url = window.location.href;
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "draft.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Clear all" }));
  await user.click(screen.getByRole("checkbox", { name: "drums" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByRole("button", { name: "Back" }));
  expect((screen.getByRole("checkbox", { name: "drums" }) as HTMLInputElement).checked).toBe(true);
  await user.click(screen.getByRole("button", { name: "Back" }));
  expect(within(document.querySelector(".step-pane:not([hidden])") as HTMLElement).getByText(/draft\.wav/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Catalogue" }));
  await screen.findByText(/No approved tracks yet/);
  await user.click(screen.getByRole("button", { name: "Discover" }));
  expect(within(document.querySelector(".step-pane:not([hidden])") as HTMLElement).getByText(/draft\.wav/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  expect((screen.getByRole("checkbox", { name: "drums" }) as HTMLInputElement).checked).toBe(true);
  await user.click(screen.getByRole("button", { name: "Profile" }));
  await user.click(screen.getByRole("button", { name: "Discover" }));
  expect((screen.getByRole("checkbox", { name: "drums" }) as HTMLInputElement).checked).toBe(true);
  expect(window.location.href).toBe(url);
});

test("edit search preserves the selection and new search resets the draft", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path === "/v1/search/jobs") return response({ job_id: "q1" }, 202);
    if (path === "/v1/search/jobs/q1") return response({ job_id: "q1", status: "completed", results: [] });
    throw new Error(`Unexpected request ${path}`);
  }));
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "draft.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Clear all" }));
  await user.click(screen.getByRole("checkbox", { name: "drums" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByRole("button", { name: "Analyze reference" }));
  await screen.findByText(/No eligible comparable matches/);
  await user.click(screen.getByRole("button", { name: "Edit search" }));
  expect(screen.getByRole("heading", { name: "Review your search" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Back" }));
  expect((screen.getByRole("checkbox", { name: "drums" }) as HTMLInputElement).checked).toBe(true);
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByRole("button", { name: "Analyze reference" }));
  await screen.findByText(/No eligible comparable matches/);
  await user.click(screen.getByRole("button", { name: "New search" }));
  expect(screen.getByRole("heading", { name: "Choose a reference" })).toBeTruthy();
  expect((screen.getByLabelText("Reference audio") as HTMLInputElement).files?.length).toBe(0);
  expect(screen.queryByText(/draft\.wav/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  expect(screen.queryByRole("heading", { name: "Choose what matters" })).toBeNull();
});

test("refuses an all-zero selection before sending an upload", async () => {
  const fetchMock = vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    throw new Error(`Unexpected request ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "numeric.wav", { type: "audio/wav" }));
  expect((screen.getByLabelText("Reference audio") as HTMLInputElement).files?.length).toBe(1);
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByText("Adjust aspect weights"));
  for (const input of document.querySelectorAll<HTMLInputElement>(".weight-grid input[type=number]")) {
    await user.clear(input);
    await user.type(input, "0");
  }
  await user.click(screen.getByRole("button", { name: "Review search" }));
  expect(screen.getByRole("alert").textContent).toContain("positive weight");
  expect(fetchMock.mock.calls.every(([path]) => path !== "/v1/search/jobs")).toBe(true);
});

test("validates aspect selection and enrollment details before upload", async () => {
  const fetchMock = vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    throw new Error(`Unexpected request ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "query.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Clear all" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  expect(screen.getByRole("alert").textContent).toContain("Select at least one aspect");
  await user.click(screen.getByRole("button", { name: "Select all" }));
  expect(screen.queryByRole("alert")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Clear all" }));
  await user.click(screen.getByRole("checkbox", { name: "drums" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByText("Optional catalogue enrollment"));
  await user.click(screen.getByLabelText("Request enrollment"));
  await user.click(screen.getByRole("button", { name: /Analyze reference/i }));
  expect(screen.getByRole("alert").textContent).toContain("approved rights ID");
  expect(fetchMock.mock.calls.every(([path]) => path !== "/v1/search/jobs")).toBe(true);
});

test("shows pending progress and a single upload error", async () => {
  const uploadGate = Promise.withResolvers<Response>();
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path.startsWith("/v1/tracks?")) return Promise.resolve(response({ tracks: [], next_cursor: null }));
    return uploadGate.promise;
  }));
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "query.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByRole("button", { name: /Analyze reference/i }));
  expect(screen.getByText("Uploading reference…", { selector: "#job-status" })).toBeTruthy();
  expect(screen.getByRole("progressbar").getAttribute("value")).toBeNull();
  uploadGate.reject(new Error("Upload failed"));
  await screen.findByText(/Search could not be completed: Upload failed/);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
});

test("reports failed analysis as an actionable error", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    if (path === "/v1/search/jobs") return response({ job_id: "q1" }, 202);
    return response({ job_id: "q1", status: "failed", error: { message: "No usable drums" } });
  }));
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "query.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByRole("button", { name: /Analyze reference/i }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("No usable drums");
  expect(alert.textContent).toContain("Try another search");
  expect(screen.queryByRole("progressbar")).toBeNull();
});

test("shows catalogue and profile loading before their empty states", async () => {
  const catalogueGate = Promise.withResolvers<Response>();
  const profileGate = Promise.withResolvers<Response>();
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path.startsWith("/v1/tracks?")) return catalogueGate.promise;
    if (path === "/v1/profiles/local") return profileGate.promise;
    throw new Error(`Unexpected request ${path}`);
  }));
  mount();
  await userEvent.click(screen.getByRole("button", { name: "See catalogue" }));
  expect(screen.getByText("Loading catalogue…")).toBeTruthy();
  catalogueGate.resolve(response({ tracks: [], next_cursor: null }));
  await screen.findByText(/No approved tracks yet/);
  await userEvent.click(screen.getByRole("button", { name: "Profile" }));
  await userEvent.click(screen.getByRole("button", { name: "View profile" }));
  expect(screen.getByText("Loading profile…")).toBeTruthy();
  profileGate.resolve(response({ profile_id: "local", observation_count: 0, events: [] }));
  await screen.findByText("0 feedback events");
});

test("shows empty results without a top-five label", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    if (path === "/v1/search/jobs") return response({ job_id: "q1" }, 202);
    return response({ job_id: "q1", status: "completed", results: [] });
  }));
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "query.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Continue to sound" }));
  await user.click(screen.getByRole("button", { name: "Review search" }));
  await user.click(screen.getByRole("button", { name: /Analyze reference/i }));
  await screen.findByText(/No eligible comparable matches/);
  expect(screen.queryByText(/Showing the five highest-scoring matches/)).toBeNull();
});

test("shows catalogue analysis and profile summaries without repeated IDs", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [
      { track_id: "track-secret-id", title: "Example", artist: "Artist", analysis_status: "ready" },
    ], next_cursor: null });
    if (path === "/v1/tracks/track-secret-id/analysis") return response({
      track_id: "track-secret-id", version: "v1", duration_s: 120,
      features: { drums: { state: "ready", quality: [], descriptors: {}, version: "v1" } },
    });
    if (path === "/v1/profiles/local") return response({ profile_id: "local", observation_count: 0, events: [] });
    throw new Error(`Unexpected request ${path}`);
  }));
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "See catalogue" }));
  await screen.findByText("Example");
  expect(document.querySelector(".track-row")?.textContent).not.toContain("track-secret-id");
  await user.click(screen.getByRole("button", { name: "Explore" }));
  await screen.findByText("drums · ready");
  expect(screen.getByText(/Duration: 120 seconds/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Profile" }));
  await user.click(screen.getByRole("button", { name: "View profile" }));
  await screen.findByText("No feedback recorded for this profile.");
  expect(screen.getByText("0 feedback events")).toBeTruthy();
});

test("reports catalogue search emptiness and profile reset", async () => {
  const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    if (path === "/v1/profiles/local" && init?.method === "DELETE") return new Response(null, { status: 204 });
    if (path === "/v1/profiles/local") return response({ profile_id: "local", observation_count: 0, events: [] });
    throw new Error(`Unexpected request ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("confirm", () => true);
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "See catalogue" }));
  await screen.findByText(/No approved tracks yet/);
  const catalogueRequest = fetchMock.mock.calls.find(([path]) => path.startsWith("/v1/tracks?"));
  expect(new URL(String(catalogueRequest![0]), "http://localhost").searchParams.get("limit")).toBe("8");
  await user.type(screen.getByLabelText("Search catalogue"), "missing");
  await user.click(within(document.querySelector("#catalogue") as HTMLElement).getByRole("button", { name: "Search" }));
  await screen.findByText(/No tracks match this search/);
  await user.click(screen.getByRole("button", { name: "Profile" }));
  await user.click(screen.getByRole("button", { name: "View profile" }));
  await screen.findByText("0 feedback events");
  await user.click(screen.getByRole("button", { name: "Reset profile" }));
  await screen.findByText("Profile and its feedback were reset.");
  expect(screen.queryByText("0 feedback events")).toBeNull();
});

test("only offers reset for the viewed profile", async () => {
  const fetchMock = vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    if (path === "/v1/profiles/local") return response({ profile_id: "local", observation_count: 0, events: [] });
    throw new Error(`Unexpected request ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Start" }));
  await user.click(screen.getByRole("button", { name: "Profile" }));
  const reset = screen.getByRole("button", { name: "Reset profile" }) as HTMLButtonElement;
  expect(reset.disabled).toBe(true);
  await user.click(screen.getByRole("button", { name: "View profile" }));
  await screen.findByText("0 feedback events");
  expect(reset.disabled).toBe(false);
  await user.clear(screen.getByLabelText("Profile ID"));
  await user.type(screen.getByLabelText("Profile ID"), "another");
  expect(reset.disabled).toBe(true);
  expect(fetchMock.mock.calls.every(([path]) => path !== "/v1/profiles/another")).toBe(true);
});


test("catalogue and profile errors offer a retry path", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ detail: "Catalogue offline" }, 503);
    if (path === "/v1/profiles/local") return response({ detail: "Profile offline" }, 503);
    throw new Error(`Unexpected request ${path}`);
  }));
  mount();
  await userEvent.click(screen.getByRole("button", { name: "See catalogue" }));
  await screen.findByText(/Catalogue unavailable: Catalogue offline/);
  await userEvent.click(screen.getByRole("button", { name: "Profile" }));
  await userEvent.click(screen.getByRole("button", { name: "View profile" }));
  await screen.findByText(/Profile unavailable: Profile offline/);
  await userEvent.click(screen.getByRole("button", { name: "Catalogue" }));
  expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
});
