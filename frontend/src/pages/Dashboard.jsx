import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext.jsx";
import { navItemsFor } from "../auth/navigation.js";
import Health from "./Health.jsx";

// Landing page: who you are, whether the backend is up, and the pages your
// role may open. The links come from auth/navigation.js (the same list as the
// menu), so a role never sees a link to a page it cannot use.
export default function Dashboard() {
  const { user } = useAuth();
  const links = navItemsFor(user);
  return (
    <div className="max-w-2xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-800">Welcome, {user.username}</h1>
        <p className="text-slate-600">
          Signed in with the <strong>{user.role}</strong> role.
        </p>
      </div>

      <section aria-labelledby="status-heading">
        <h2 id="status-heading" className="mb-2 text-lg font-semibold text-slate-800">
          System status
        </h2>
        <Health />
      </section>

      <section aria-labelledby="pages-heading">
        <h2 id="pages-heading" className="mb-2 text-lg font-semibold text-slate-800">
          Your pages
        </h2>
        {links.length === 0 ? (
          <p className="text-slate-600">No pages are available for your role yet.</p>
        ) : (
          <ul className="space-y-2">
            {links.map((item) => (
              <li key={item.to} className="rounded border border-slate-300 bg-white p-3">
                <Link to={item.to} className="font-medium text-slate-900 underline">
                  {item.title}
                </Link>
                <p className="text-sm text-slate-600">{item.description}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
