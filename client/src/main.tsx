import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { setApiMetricHook } from "./lib/api";
import { setCryptoMetricHook } from "./lib/crypto";
import { logMetric, startMetricsReporter } from "./lib/metrics";
import { setWsMetricHook } from "./lib/ws";
import "./styles/global.css";

// Every layer reports its timings to the same telemetry buffer.
setApiMetricHook(logMetric);
setCryptoMetricHook(logMetric);
setWsMetricHook(logMetric);
startMetricsReporter();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
