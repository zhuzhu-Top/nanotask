import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { GlobalErrorBoundary } from "./shared/ErrorBoundary";
import { initLocale } from "./i18n";
import { useAppStore } from "./store/useAppStore";
import "./styles/theme.css";

initLocale();

createRoot(document.getElementById("root")!, {
  onCaughtError() {
    // Do not send thrown values or stacks: they may include user data.
    useAppStore.getState().recordWindowError("React render error caught by an error boundary");
  },
}).render(
  <StrictMode>
    <GlobalErrorBoundary>
      <App />
    </GlobalErrorBoundary>
  </StrictMode>
);
