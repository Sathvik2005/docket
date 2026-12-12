import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { setMockLayerActive } from "./api/mockStatus";
import { applyTheme, readTheme } from "./theme";
import "./styles.css";

async function start() {
  applyTheme(readTheme());
  // Dev-only mock layer for endpoints the backend has not built yet. The import is inside
  // a DEV check so production builds contain no mock code or data.
  if (import.meta.env.DEV && import.meta.env.VITE_MOCK_API === "true") {
    const { worker } = await import("./mocks/browser");
    await worker.start({ onUnhandledRequest: "bypass", quiet: true });
    setMockLayerActive(true);
  }
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void start();
