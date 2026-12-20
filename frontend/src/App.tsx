import { useEffect, useState } from "react";
import { AppShell } from "./components/AppShell";
import { ImportWizardProvider } from "./context/ImportWizardContext";
import Dashboard from "./pages/Dashboard";
import ImportHistory from "./pages/ImportHistory";
import ImportWizard from "./pages/ImportWizard";
import "./App.css";

function RoutedApp() {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const syncPath = () => setPath(window.location.pathname);
    window.addEventListener("popstate", syncPath);
    return () => window.removeEventListener("popstate", syncPath);
  }, []);
  const page = path === "/history" ? <ImportHistory /> : path === "/import" ? <ImportWizard /> : <Dashboard />;
  return <AppShell>{page}</AppShell>;
}

function App() {
  return <ImportWizardProvider><RoutedApp /></ImportWizardProvider>;
}

export default App;
