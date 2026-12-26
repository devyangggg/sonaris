import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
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
  for (const checkbox of document.querySelectorAll<HTMLInputElement>("#aspects input[type=checkbox]")) {
    if (checkbox.closest("label")?.textContent?.includes("drums")) continue;
    await user.click(checkbox);
  }
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "numeric.wav", { type: "audio/wav" }));
  expect((screen.getByLabelText("Reference audio") as HTMLInputElement).files?.length).toBe(1);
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
  await user.click(screen.getByRole("button", { name: "View profile" }));
  await waitFor(() => expect(screen.getByText(/"observation_count": 1/)).toBeTruthy());
});

test("refuses an all-zero selection before sending an upload", async () => {
  const fetchMock = vi.fn(async (path: string) => {
    if (path.startsWith("/v1/tracks?")) return response({ tracks: [], next_cursor: null });
    throw new Error(`Unexpected request ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  mount();
  const user = userEvent.setup();
  await user.upload(screen.getByLabelText("Reference audio"), new File(["signal"], "numeric.wav", { type: "audio/wav" }));
  expect((screen.getByLabelText("Reference audio") as HTMLInputElement).files?.length).toBe(1);
  for (const input of document.querySelectorAll<HTMLInputElement>("#aspects input[type=number]")) {
    await user.clear(input);
    await user.type(input, "0");
  }
  await user.click(screen.getByRole("button", { name: /Analyze reference/i }));
  expect(screen.getByRole("alert").textContent).toContain("positive weight");
  expect(fetchMock.mock.calls.every(([path]) => path !== "/v1/search/jobs")).toBe(true);
});
