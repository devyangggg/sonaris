import React from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App } from "./App";
import "../style.css";

const root = document.getElementById("root");
if (!root) throw new Error("Dashboard root element is missing");

const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
createRoot(root).render(
  <React.StrictMode>
    <QueryClientProvider client={client}><App /></QueryClientProvider>
  </React.StrictMode>,
);
