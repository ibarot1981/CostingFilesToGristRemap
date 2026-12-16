import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import "./styles.css";
import { AuthenticationGate } from "./AuthenticationGate";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode><AuthenticationGate><App /></AuthenticationGate></React.StrictMode>,
);
