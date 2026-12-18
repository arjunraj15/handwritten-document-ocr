import React from "react";
import ReactDOM from "react-dom/client";
import { Provider } from "react-redux";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { store } from "./store";
import "./styles.css";
import "./styles/ui.css";
import "./styles/workbench.css";
import "./styles/home.css";
import "./styles/job-data.css";
import "./styles/sales-orders.css";
import "./styles/poc1-dashboard.css";
import "./styles/poc1-add.css";
import "./styles/poc1-documents.css";
import "./styles/poc1-review.css";
import "./styles/poc1-billing.css";
import "./styles/audit.css";
import "./styles/poc2-overview.css";
import "./styles/poc2-add.css";
import "./styles/poc2-reading.css";
import "./styles/poc2-review.css";
import "./styles/poc2-approved.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Provider store={store}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </Provider>
  </React.StrictMode>,
);
