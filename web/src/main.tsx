import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import { PhoneConsole } from "./phone/PhoneConsole";
import "./styles/tokens.css";
import "./app.css";
import "./content.css";
import "./layout.css";
import "./styles/ui.css";
import "./styles/product.css";
import "./styles/v1.css";
import "./styles/workbench.css";
import "./phone/phone.css";
import { installDemoApi } from "./demo";

// 设计预览模式须在首次渲染前安装：App 初始化时据此判断是否已登录。
installDemoApi();

const container = document.getElementById("root");
if (!container) throw new Error("Missing #root container");

const isPhoneConsole = ["/phone", "/static/phone"].includes(
  window.location.pathname.replace(/\/+$/, ""),
);

createRoot(container).render(
  <StrictMode>
    {isPhoneConsole ? <PhoneConsole /> : <App />}
  </StrictMode>,
);
