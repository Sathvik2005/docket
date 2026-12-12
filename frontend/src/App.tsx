import { BrowserRouter, Route, Routes } from "react-router";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { Loading } from "./components/States";
import { ToastProvider } from "./components/Toast";
import { CaseDetailPage } from "./pages/CaseDetailPage";
import { CasesPage } from "./pages/CasesPage";
import { StudioPlaceholderPage } from "./pages/StudioPlaceholderPage";
import { STUDIO_PLANS } from "./pages/studioPlans";
import { AuditLogPage } from "./pages/AuditLogPage";
import { DeliveryDetailPage } from "./pages/DeliveryDetailPage";
import { DeliveryOpsPage } from "./pages/DeliveryOpsPage";
import { DocumentDetailPage } from "./pages/DocumentDetailPage";
import { DocumentInboxPage } from "./pages/DocumentInboxPage";
import { DatasetsPage } from "./pages/DatasetsPage";
import { EventDetailPage } from "./pages/EventDetailPage";
import { EventsPage } from "./pages/EventsPage";
import { FailuresPage } from "./pages/FailuresPage";
import { ImprovementPage } from "./pages/ImprovementPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PartnersPage } from "./pages/PartnersPage";
import { ReviewQueuePage } from "./pages/ReviewQueuePage";
import { ReviewWorkbenchPage } from "./pages/ReviewWorkbenchPage";
import { RulesPage } from "./pages/RulesPage";
import { SchemasPage } from "./pages/SchemasPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SignInPage } from "./pages/SignInPage";

// The 12 console pages from Prompt 14 (numbers match the spec list).
export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<OverviewPage />} /> {/* 1 */}
        <Route path="documents" element={<DocumentInboxPage />} /> {/* 2 */}
        <Route path="documents/:documentId" element={<DocumentDetailPage />} /> {/* 3 */}
        <Route path="reviews" element={<ReviewQueuePage />} /> {/* 4 */}
        <Route path="reviews/:reviewId" element={<ReviewWorkbenchPage />} /> {/* 4 */}
        <Route path="cases" element={<CasesPage />} />
        <Route path="rules" element={<RulesPage />} />
        <Route path="datasets" element={<DatasetsPage />} />
        <Route path="improvement" element={<ImprovementPage />} />
        <Route path="cases/:caseId" element={<CaseDetailPage />} />
        {STUDIO_PLANS.map((p) => (
          <Route key={p.path} path={p.path.slice(1)} element={<StudioPlaceholderPage plan={p} />} />
        ))}
        <Route path="schemas" element={<SchemasPage />} /> {/* 5 */}
        <Route path="partners" element={<PartnersPage />} /> {/* 6 */}
        <Route path="events" element={<EventsPage />} /> {/* 7 */}
        <Route path="events/:eventId" element={<EventDetailPage />} /> {/* 7 */}
        <Route path="deliveries" element={<DeliveryOpsPage />} /> {/* 8 */}
        <Route path="failures" element={<FailuresPage />} /> {/* 9 */}
        <Route path="deliveries/:deliveryId" element={<DeliveryDetailPage />} /> {/* 10 */}
        <Route path="audit" element={<AuditLogPage />} /> {/* 11 */}
        <Route path="settings" element={<SettingsPage />} /> {/* 12 */}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}

export function Gate() {
  const { state } = useAuth();
  if (state.kind === "checking") return <Loading label="Restoring your session…" />;
  if (state.kind === "signed_out") return <SignInPage notice={state.notice} />;
  return <AppRoutes />;
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ToastProvider>
          <Gate />
        </ToastProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
