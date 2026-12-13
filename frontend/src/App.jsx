import { Route, Routes } from "react-router-dom";
import ProtectedRoute from "./auth/ProtectedRoute.jsx";
import Layout from "./components/Layout.jsx";
import AuditLog from "./pages/AuditLog.jsx";
import Certificates from "./pages/Certificates.jsx";
import Backups from "./pages/Backups.jsx";
import Beneficiaries from "./pages/Beneficiaries.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Distributions from "./pages/Distributions.jsx";
import Donations from "./pages/Donations.jsx";
import Inventory from "./pages/Inventory.jsx";
import Login from "./pages/Login.jsx";
import NotFound from "./pages/NotFound.jsx";
import Purchases from "./pages/Purchases.jsx";
import Suppliers from "./pages/Suppliers.jsx";
import Users from "./pages/Users.jsx";

// The Router and AuthProvider wrap this in main.jsx (and in tests).
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />

      {/* Everything below needs a logged-in user. */}
      <Route element={<ProtectedRoute />}>
        <Route element={<Layout />}>
          <Route index element={<Dashboard />} />

          {/* Needs a logged-in user AND the capability. */}
          <Route element={<ProtectedRoute capability="manage_users" />}>
            <Route path="users" element={<Users />} />
          </Route>
          <Route element={<ProtectedRoute capability="view_donations" />}>
            <Route path="donations" element={<Donations />} />
          </Route>
          <Route element={<ProtectedRoute capability="view_purchases" />}>
            <Route path="suppliers" element={<Suppliers />} />
            <Route path="purchases" element={<Purchases />} />
          </Route>
          <Route element={<ProtectedRoute capability="view_inventory" />}>
            <Route path="inventory" element={<Inventory />} />
          </Route>

          <Route element={<ProtectedRoute capability="view_beneficiary" />}>
            <Route path="beneficiaries" element={<Beneficiaries />} />
          </Route>
          <Route element={<ProtectedRoute capability="verify_distribution_signature" />}>
            <Route path="distributions" element={<Distributions />} />
          </Route>

          <Route element={<ProtectedRoute capability="view_audit_log" />}>
            <Route path="audit" element={<AuditLog />} />
          </Route>
          <Route element={<ProtectedRoute capability="view_certificates" />}>
            <Route path="certificates" element={<Certificates />} />
          </Route>
          <Route element={<ProtectedRoute capability="manage_backups" />}>
            <Route path="backups" element={<Backups />} />
          </Route>

          <Route path="*" element={<NotFound />} />
        </Route>
      </Route>
    </Routes>
  );
}
