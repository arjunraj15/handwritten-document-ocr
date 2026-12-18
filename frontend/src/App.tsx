import { Navigate, Route, Routes } from "react-router-dom";
import Toaster from "./components/Toast";
import TopNav from "./components/TopNav";
import Home from "./pages/Home";
import OcrWorkbench from "./pages/OcrWorkbench";
import AddSheets from "./pages/poc1/AddSheets";
import Audit from "./pages/poc1/Audit";
import Billing from "./pages/poc1/Billing";
import Dashboard from "./pages/poc1/Dashboard";
import JobData from "./pages/poc1/JobData";
import Poc1Layout from "./pages/poc1/Poc1Layout";
import ReviewQueue from "./pages/poc1/ReviewQueue";
import RoutingDocuments from "./pages/poc1/RoutingDocuments";
import Poc2AddPos from "./pages/poc2/AddPos";
import Poc2Approved from "./pages/poc2/ApprovedOrders";
import Poc2Audit from "./pages/poc2/Audit";
import Poc2Reading from "./pages/poc2/CheckReading";
import Poc2Layout from "./pages/poc2/Poc2Wizard";
import Poc2Overview from "./pages/poc2/Overview";
import Poc2Review from "./pages/poc2/Review";
import SalesOrders from "./pages/poc2/SalesOrders";

export default function App() {
  return (
    <div className="app">
      <TopNav />
      <Toaster />
      <div className="app-body">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/ocr" element={<OcrWorkbench />} />
          {/* data coming from outside the application: its own top-bar section, not a wizard step */}
          <Route path="/job-data" element={<main className="page"><JobData /></main>} />
          <Route path="/poc1" element={<Poc1Layout />}>
            <Route index element={<Dashboard />} />
            {/* the wizard steps, in order (see pages/poc1/Wizard.tsx) */}
            <Route path="add" element={<AddSheets />} />
            <Route path="documents" element={<RoutingDocuments />} />
            <Route path="review" element={<ReviewQueue />} />
            <Route path="billing" element={<Billing />} />
            <Route path="audit" element={<Audit />} />
            <Route path="inbox" element={<Navigate to="/poc1/add" replace />} />
            <Route path="job-data" element={<Navigate to="/job-data" replace />} />
          </Route>
          {/* POC 2: purchase-order matching; the sales order CSV is data from outside, so also a top-bar section */}
          <Route path="/sales-orders" element={<main className="page"><SalesOrders /></main>} />
          <Route path="/poc2" element={<Poc2Layout />}>
            <Route index element={<Poc2Overview />} />
            <Route path="add" element={<Poc2AddPos />} />
            <Route path="reading" element={<Poc2Reading />} />
            <Route path="review" element={<Poc2Review />} />
            <Route path="approved" element={<Poc2Approved />} />
            <Route path="audit" element={<Poc2Audit />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>
    </div>
  );
}
