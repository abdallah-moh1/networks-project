import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App";
import { setCryptoMetricHook } from "./lib/crypto";
import { logMetric, startMetricsReporter } from "./lib/metrics";

setCryptoMetricHook(logMetric);
startMetricsReporter();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
