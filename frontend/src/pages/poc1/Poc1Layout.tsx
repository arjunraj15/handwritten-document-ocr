import { Outlet } from "react-router-dom";
import { WizardBar, WizardFooter, useStepStatus } from "./Wizard";

/** POC 1 runs as a wizard: a clickable status bar of the steps on top, the step below, Back / Next under it. */
export default function Poc1Layout() {
  const status = useStepStatus();
  return (
    <div className="wizard-layout">
      <WizardBar status={status} />
      <main>
        <Outlet />
        <WizardFooter status={status} />
      </main>
    </div>
  );
}
