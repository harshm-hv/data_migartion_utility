import { useContext } from "react";
import { ImportWizardContext } from "../context/ImportWizardState";

export function useImportWizard() {
  const context = useContext(ImportWizardContext);
  if (!context) throw new Error("useImportWizard must be used within ImportWizardProvider");
  return context;
}
