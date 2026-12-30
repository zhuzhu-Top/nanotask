import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ErrorBoundary, GlobalErrorBoundary } from "../shared/ErrorBoundary";
import { useAppStore } from "../store/useAppStore";

function View({ crashes }: { crashes: boolean }) {
  if (crashes) throw new Error("Private render data");
  return <div>View ready</div>;
}

beforeEach(() => {
  localStorage.clear();
  useAppStore.getState().reset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
  useAppStore.getState().reset();
});

it("isolates a panel failure and retries only that panel", () => {
  const caught = vi.fn();
  const tree = (crashes: boolean) => (
    <GlobalErrorBoundary>
      <div>Workspace controls</div>
      <ErrorBoundary label="Timeline"><View crashes={crashes} /></ErrorBoundary>
    </GlobalErrorBoundary>
  );
  const { rerender } = render(tree(true), { onCaughtError: caught });

  expect(caught).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("alert")).toHaveTextContent("Timeline");
  expect(screen.queryByText("Private render data")).not.toBeInTheDocument();
  expect(screen.getByText("Workspace controls")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Reset view" })).not.toBeInTheDocument();

  rerender(tree(false));
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));

  expect(screen.getByText("View ready")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("retries the app without resetting preferences, then resets only the local view", () => {
  const layoutKeys = ["nanotask_v2_layout_mode", "nanotask_v2_pane_widths", "nanotask.termOpen", "nanotask.termHeight"];
  for (const key of layoutKeys) localStorage.setItem(key, "saved");
  localStorage.setItem("nanotask_v2_token", "saved-auth");
  localStorage.setItem("nanotask_v2_locale", "en");
  useAppStore.setState({ activePanel: "files", selectedFilePath: "README.md", settingsOpen: true, composerDraft: "Keep me" });
  useAppStore.getState().setToken("live-auth");
  useAppStore.getState().addComposerAttachment({ kind: "file", path: "README.md", label: "README.md" });
  const { snapshot, composerAttachments } = useAppStore.getState();

  function AppView() {
    const activePanel = useAppStore((state) => state.activePanel);
    return <View crashes={activePanel === "files"} />;
  }

  const caught = vi.fn();
  render(<GlobalErrorBoundary><AppView /></GlobalErrorBoundary>, { onCaughtError: caught });
  expect(screen.getByRole("alert")).toHaveTextContent("NanoTask");

  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(caught).toHaveBeenCalledTimes(2);
  for (const key of layoutKeys) expect(localStorage.getItem(key)).toBe("saved");

  fireEvent.click(screen.getByRole("button", { name: "Reset view" }));

  expect(screen.getByText("View ready")).toBeInTheDocument();
  for (const key of layoutKeys) expect(localStorage.getItem(key)).toBeNull();
  expect(localStorage.getItem("nanotask_v2_token")).toBe("saved-auth");
  expect(localStorage.getItem("nanotask_v2_locale")).toBe("en");
  const recovered = useAppStore.getState();
  expect(recovered).toMatchObject({
    activePanel: "timeline", selectedFilePath: "", settingsOpen: false, token: "live-auth", composerDraft: "Keep me",
  });
  expect(recovered.snapshot).toBe(snapshot);
  expect(recovered.composerAttachments).toBe(composerAttachments);
});
