import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import App from "./App.jsx";
import "./styles.css";
import "./components/rhythm-plot.css";
import "./components/site-chrome.css";
import "./landing/identity.css";
import "./score-system.css";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <BrowserRouter><App /></BrowserRouter>

  </React.StrictMode>

);
