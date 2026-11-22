import { Route, Routes } from "react-router-dom";
import { Header } from "./components/Header";
import { HomePage } from "./pages/HomePage";
import { JobPage } from "./pages/JobPage";
import { PreviewPage } from "./pages/PreviewPage";
import { SettingsPage } from "./pages/SettingsPage";

export function App() {
  return (
    <>
      <Header />
      <main>
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/documents/:docId" element={<PreviewPage />} />
          <Route path="/jobs/:jobId" element={<JobPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<div className="page">ページが見つかりません。</div>} />
        </Routes>
      </main>
    </>
  );
}
