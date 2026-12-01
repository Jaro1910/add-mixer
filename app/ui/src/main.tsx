import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { initialParams } from "./api";
import App from "./App";
import "./i18n";
import RenderPage from "./scene/RenderPage";
import "./styles.css";
import "./scene/fonts";

const root = createRoot(document.getElementById("root")!);
if (initialParams.get("render")) {
  // The hidden export window: only the scene, no interface around it.
  root.render(<RenderPage query={initialParams} />);
} else {
  root.render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
