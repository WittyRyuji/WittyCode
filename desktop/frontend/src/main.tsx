import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/fonts.css";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/transcript.css";
import "./styles/composer.css";
import "./styles/filepanel.css";
import "./styles/overlays.css";
import "./styles/starmap.css";
import "./styles/hljs-theme.css";
import App from "./App";
import { ErrorDetails } from "./components/Message";
import { startPage } from "./store";

startPage();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
    <ErrorDetails />
  </StrictMode>,
);
