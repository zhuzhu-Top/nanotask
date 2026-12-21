import { Component, type ReactNode } from "react";
import { t, useLocale } from "./i18n";
import { useAppStore } from "./store/useAppStore";

interface Props {
  children: ReactNode;
  label: string;
  onResetView?: () => void;
}

interface FallbackProps extends Omit<Props, "children"> {
  onRetry: () => void;
}

function ErrorFallback({ label, onRetry, onResetView }: FallbackProps) {
  useLocale();
  const Heading = onResetView ? "h1" : "h2";
  const fallback = (
    <div className="m-3 rounded-xl border border-line bg-surface p-4 text-ink">
      <div role="alert">
        <Heading className="font-semibold">{t(label)}</Heading>
        <p className="mt-1 text-sm text-ink-muted">{t("This view could not be displayed.")}</p>
      </div>
      <div className="mt-3 flex flex-wrap gap-2 text-sm">
        <button type="button" onClick={onRetry} className="rounded-lg bg-accent px-3 py-1.5 text-accent-ink hover:bg-accent-hover">
          {t("Try again")}
        </button>
        {onResetView && (
          <button type="button" onClick={onResetView} className="rounded-lg border border-line px-3 py-1.5 hover:bg-surface-hover">
            {t("Reset view")}
          </button>
        )}
      </div>
    </div>
  );
  return onResetView ? (
    <main className="grid min-h-screen place-items-center bg-canvas">{fallback}</main>
  ) : fallback;
}

export class ErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  private retry = () => this.setState({ failed: false });

  private resetView = () => {
    this.props.onResetView?.();
    this.retry();
  };

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <ErrorFallback
        label={this.props.label}
        onRetry={this.retry}
        onResetView={this.props.onResetView ? this.resetView : undefined}
      />
    );
  }
}

function resetLocalView() {
  // Reset layout only; auth, appearance, and user data are not layout preferences.
  try {
    for (const key of ["nanotask_v2_layout_mode", "nanotask_v2_pane_widths", "nanotask.termOpen", "nanotask.termHeight"]) {
      window.localStorage.removeItem(key);
    }
  } catch {
    // Storage may be unavailable, but in-memory recovery still works.
  }
  useAppStore.setState({ activePanel: "timeline", selectedFilePath: "", settingsOpen: false });
}

export function GlobalErrorBoundary({ children }: { children: ReactNode }) {
  return <ErrorBoundary label="NanoTask" onResetView={resetLocalView}>{children}</ErrorBoundary>;
}
