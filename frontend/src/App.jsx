import { Suspense, lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import ErrorBoundary from "./components/ErrorBoundary.jsx";
import { useAuth } from "./context/AuthContext.jsx";
import AppLayout from "./layouts/AppLayout.jsx";
import PublicLayout from "./layouts/PublicLayout.jsx";

const Admin = lazy(() => import("./pages/Admin.jsx"));
const CompetitionsPage = lazy(() => import("./pages/CompetitionsPage.jsx"));
const DashboardNew = lazy(() => import("./pages/DashboardNew.jsx"));
const DiagnosticsNew = lazy(() => import("./pages/DiagnosticsNew.jsx"));
const FacultyDashboard = lazy(() => import("./pages/FacultyDashboard.jsx"));
const FacultyInterventions = lazy(() => import("./pages/FacultyInterventions.jsx"));
const FeaturesPage = lazy(() => import("./pages/FeaturesPage.jsx"));
const GrowthNew = lazy(() => import("./pages/GrowthNew.jsx"));
const HomePage = lazy(() => import("./pages/HomePage.jsx"));
const InsightsNew = lazy(() => import("./pages/InsightsNew.jsx"));
const Institution = lazy(() => import("./pages/Institution.jsx"));
const Login = lazy(() => import("./pages/Login.jsx"));
const MentorNew = lazy(() => import("./pages/MentorNew.jsx"));
const PlannerNew = lazy(() => import("./pages/PlannerNew.jsx"));
const ProfileNew = lazy(() => import("./pages/ProfileNew.jsx"));
const Register = lazy(() => import("./pages/Register.jsx"));
const ReportsCenter = lazy(() => import("./pages/ReportsCenter.jsx"));
const SimulatorPage = lazy(() => import("./pages/SimulatorPage.jsx"));
const SolutionsPage = lazy(() => import("./pages/SolutionsPage.jsx"));
const UserManagement = lazy(() => import("./pages/UserManagement.jsx"));

function defaultHomeFor(role) {
  return role === "student" ? "/app/dashboard" : "/app/faculty";
}

function PageLoader() {
  return (
    <div className="flex min-h-[50vh] items-center justify-center text-sm text-muted">
      Loading workspace…
    </div>
  );
}

function Guard({ children, roles }) {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas text-sm text-muted">
        Verifying session…
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  if (roles && !roles.includes(user.role)) return <Navigate to={defaultHomeFor(user.role)} replace />;
  return children;
}

export default function App() {
  const { user } = useAuth();
  return (
    <ErrorBoundary>
      <Suspense fallback={<PageLoader />}>
        <Routes>
          {/* Multi-Page Public Website */}
          <Route element={<PublicLayout />}>
            <Route path="/" element={<HomePage />} />
            <Route path="/features" element={<FeaturesPage />} />
            <Route path="/solutions" element={<SolutionsPage />} />
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
          </Route>

          {/* Authenticated Workspace */}
          <Route
            path="/app"
            element={
              <Guard>
                <AppLayout />
              </Guard>
            }
          >
            <Route index element={<Navigate to={user ? defaultHomeFor(user.role) : "/login"} replace />} />
            <Route path="dashboard" element={<Guard roles={["student"]}><DashboardNew /></Guard>} />
            <Route path="insights" element={<Guard roles={["student"]}><InsightsNew /></Guard>} />
            <Route path="diagnostics" element={<Guard roles={["student"]}><DiagnosticsNew /></Guard>} />
            <Route path="planner" element={<Guard roles={["student"]}><PlannerNew /></Guard>} />
            <Route path="growth" element={<Guard roles={["student"]}><GrowthNew /></Guard>} />
            <Route path="competitions" element={<Guard roles={["student"]}><CompetitionsPage /></Guard>} />
            <Route path="simulator" element={<Guard roles={["student"]}><SimulatorPage /></Guard>} />
            <Route path="mentor" element={<Guard roles={["student"]}><MentorNew /></Guard>} />
            <Route path="profile" element={<Guard roles={["student"]}><ProfileNew /></Guard>} />
            <Route path="reports" element={<Guard roles={["student", "faculty", "college_admin", "system_admin"]}><ReportsCenter /></Guard>} />
            <Route path="institution" element={<Guard roles={["faculty", "college_admin", "system_admin"]}><Institution /></Guard>} />
            <Route path="faculty" element={<Guard roles={["faculty", "college_admin", "system_admin"]}><FacultyDashboard /></Guard>} />
            <Route path="faculty/interventions" element={<Guard roles={["faculty", "college_admin", "system_admin"]}><FacultyInterventions /></Guard>} />
            <Route path="users" element={<Guard roles={["college_admin", "system_admin"]}><UserManagement /></Guard>} />
            <Route path="admin" element={<Guard roles={["college_admin", "system_admin"]}><Admin /></Guard>} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </ErrorBoundary>
  );
}
