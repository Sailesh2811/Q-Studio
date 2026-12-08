import App from "@/App";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Fonts bundled with the app (no network): Inter with its optical-size axis, JetBrains Mono and Chivo,
// every weight, upright and italic (what the Google Fonts link asked for).
import "@fontsource-variable/inter/opsz.css";
import "@fontsource-variable/inter/opsz-italic.css";
import "@fontsource-variable/jetbrains-mono/wght.css";
import "@fontsource-variable/jetbrains-mono/wght-italic.css";
import "@fontsource-variable/chivo/wght.css";
import "@fontsource-variable/chivo/wght-italic.css";
// React Flow's stylesheet first, so our token layer wins any overlap.
import "@xyflow/react/dist/style.css";
import "@/styles/index.css";
import { applyTheme, storedChoice } from "@/lib/theme";

// Before the first render, so nothing paints in the wrong theme.
applyTheme(storedChoice());

const container = document.getElementById("root");
if (!container) throw new Error("Root element not found");

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
