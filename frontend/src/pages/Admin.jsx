import { useEffect, useState } from "react";
import { Download, Plus, Shield, Trash2, Upload } from "lucide-react";
import api from "../services/api";
import { useAuth } from "../context/AuthContext.jsx";
import { ErrorState } from "../components/ui.jsx";

export default function Admin() {
  const { user } = useAuth();
  const [users, setUsers] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [subjects, setSubjects] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [imports, setImports] = useState([]);
  const [audit, setAudit] = useState([]);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  // CSV Upload state
  const [csvFile, setCsvFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadResult, setUploadResult] = useState(null);

  // Faculty Assignment form state
  const [facUserId, setFacUserId] = useState("");
  const [deptId, setDeptId] = useState("");
  const [semFilter, setSemFilter] = useState("");
  const [subjId, setSubjId] = useState("");

  function load() {
    api.get("/admin/users").then((res) => setUsers(res.data || [])).catch(() => {});
    api.get("/admin/faculty-assignments").then((res) => setAssignments(res.data || [])).catch(() => {});
    api.get("/admin/import/history").then((res) => setImports(res.data || [])).catch(() => {});
    api.get("/catalog/departments").then((res) => setDepartments(res.data || [])).catch(() => {});
    api.get("/catalog/subjects").then((res) => setSubjects(res.data || [])).catch(() => {});
    if (user?.role === "system_admin") {
      api.get("/admin/audit").then((res) => setAudit(res.data || [])).catch(() => {});
    }
  }

  useEffect(load, [user]);

  const facultyUsers = users.filter((u) => u.role === "faculty");

  async function runImport() {
    setError("");
    setMessage("");
    try {
      const { data } = await api.post("/admin/import/csv");
      setMessage(`Dataset import status: ${data.status}`);
      load();
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to run dataset import");
    }
  }

  async function downloadTemplate() {
    setError("");
    try {
      const res = await api.get("/admin/import/template", { responseType: "blob" });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = "student_os_marks_template.csv";
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("Unable to download CSV template.");
    }
  }

  async function handleCsvUpload(e) {
    e.preventDefault();
    if (!csvFile) return;
    setUploading(true);
    setError("");
    setUploadResult(null);
    const fd = new FormData();
    fd.append("file", csvFile);
    try {
      const { data } = await api.post("/admin/import/upload", fd, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      setUploadResult(data);
      setCsvFile(null);
      load();
    } catch (err) {
      setError(err.response?.data?.detail || "CSV upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function handleCreateAssignment(e) {
    e.preventDefault();
    if (!facUserId || !deptId) return;
    setError("");
    setMessage("");
    try {
      const { data } = await api.post("/admin/faculty-assignments", {
        faculty_user_id: Number(facUserId),
        department_id: Number(deptId),
        semester: semFilter ? Number(semFilter) : null,
        subject_id: subjId ? Number(subjId) : null,
      });
      setMessage(data.message || "Faculty assignment saved.");
      setSemFilter("");
      setSubjId("");
      load();
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to add faculty assignment.");
    }
  }

  async function handleDeleteAssignment(id) {
    setError("");
    try {
      await api.delete(`/admin/faculty-assignments/${id}`);
      setMessage("Assignment removed.");
      load();
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to remove assignment.");
    }
  }

  return (
    <div className="space-y-6">
      {error && <ErrorState message={error} />}
      {message && (
        <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm font-medium text-emerald-700 dark:text-emerald-300">
          {message}
        </div>
      )}

      <div>
        <h1 className="font-display text-3xl font-extrabold text-ink sm:text-4xl">Administration &amp; RBAC</h1>
        <p className="mt-1 text-sm text-muted">
          Upload validated CSV marks/attendance, scope faculty permissions, and review audit logs.
        </p>
      </div>

      {/* Real CSV Uploader */}
      <section className="card space-y-4 p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-display text-lg font-bold text-ink">CSV Marks &amp; Attendance Importer</h2>
            <p className="text-xs text-muted">Upsert real assessment scores and attendance rows directly into the database.</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={downloadTemplate}
              className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-canvas px-3.5 py-2 text-xs font-semibold text-ink hover:border-teal-500"
            >
              <Download className="h-3.5 w-3.5" /> CSV Template
            </button>
            <button
              type="button"
              onClick={runImport}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white hover:bg-accent-dark"
            >
              Import Bundled Dataset
            </button>
          </div>
        </div>

        <form onSubmit={handleCsvUpload} className="flex flex-wrap items-center gap-3 rounded-xl border border-dashed border-line bg-canvas/60 p-4">
          <input
            type="file"
            accept=".csv"
            onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
            className="text-xs text-ink file:mr-3 file:rounded-lg file:border-0 file:bg-teal-600 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white"
          />
          <button
            type="submit"
            disabled={!csvFile || uploading}
            className="inline-flex items-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2 text-xs font-semibold text-white hover:bg-teal-500 disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" /> {uploading ? "Importing…" : "Upload & Import CSV"}
          </button>
        </form>

        {uploadResult && (
          <div className="rounded-xl border border-line bg-canvas p-4 text-xs">
            <p className="font-semibold text-ink">
              {uploadResult.filename} — {uploadResult.status.replaceAll("_", " ")}
            </p>
            <p className="mt-1 text-muted">
              New marks: <strong className="text-ink">{uploadResult.imported_marks}</strong> · Updated:{" "}
              <strong className="text-ink">{uploadResult.updated_marks}</strong> · Attendance updated:{" "}
              <strong className="text-ink">{uploadResult.imported_attendance}</strong> · Errors:{" "}
              <strong className="text-ink">{uploadResult.error_count}</strong>
            </p>
            {uploadResult.errors?.length > 0 && (
              <ul className="mt-2 list-disc space-y-0.5 pl-4 text-red-600 dark:text-red-400">
                {uploadResult.errors.map((err, i) => (
                  <li key={i}>{err}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      {/* Faculty RBAC Assignment Manager */}
      <section className="card space-y-4 p-6">
        <div className="flex items-center gap-2">
          <Shield className="h-5 w-5 text-indigo-500" />
          <div>
            <h2 className="font-display text-lg font-bold text-ink">Faculty Access Scoping (RBAC)</h2>
            <p className="text-xs text-muted">Faculty users can ONLY access students inside their assigned departments/semesters.</p>
          </div>
        </div>

        <form onSubmit={handleCreateAssignment} className="grid gap-3 rounded-xl border border-line bg-canvas/60 p-4 md:grid-cols-5">
          <select
            value={facUserId}
            onChange={(e) => setFacUserId(e.target.value)}
            required
            className="rounded-xl border border-line bg-surface px-3 py-2 text-xs text-ink"
          >
            <option value="">Select Faculty…</option>
            {facultyUsers.map((f) => (
              <option key={f.id} value={f.id}>{f.full_name}</option>
            ))}
          </select>
          <select
            value={deptId}
            onChange={(e) => setDeptId(e.target.value)}
            required
            className="rounded-xl border border-line bg-surface px-3 py-2 text-xs text-ink"
          >
            <option value="">Select Department…</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>{d.name}</option>
            ))}
          </select>
          <select
            value={semFilter}
            onChange={(e) => setSemFilter(e.target.value)}
            className="rounded-xl border border-line bg-surface px-3 py-2 text-xs text-ink"
          >
            <option value="">All Semesters</option>
            {[1, 2, 3, 4, 5, 6, 7, 8].map((s) => (
              <option key={s} value={s}>Sem {s}</option>
            ))}
          </select>
          <select
            value={subjId}
            onChange={(e) => setSubjId(e.target.value)}
            className="rounded-xl border border-line bg-surface px-3 py-2 text-xs text-ink"
          >
            <option value="">All Subjects</option>
            {subjects.map((s) => (
              <option key={s.id} value={s.id}>{s.code} · {s.name}</option>
            ))}
          </select>
          <button
            type="submit"
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-indigo-600 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
          >
            <Plus className="h-3.5 w-3.5" /> Assign Scope
          </button>
        </form>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-line text-[11px] uppercase tracking-wider text-muted">
              <tr>
                <th className="py-2.5">Faculty</th>
                <th className="py-2.5">Department</th>
                <th className="py-2.5">Semester</th>
                <th className="py-2.5">Subject</th>
                <th className="py-2.5 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {assignments.map((a) => (
                <tr key={a.id}>
                  <td className="py-2.5 font-medium text-ink">{a.faculty_name}</td>
                  <td className="py-2.5 text-ink">{a.department_name}</td>
                  <td className="py-2.5 text-muted">{a.semester ? `Sem ${a.semester}` : "All"}</td>
                  <td className="py-2.5 text-muted">{a.subject_label}</td>
                  <td className="py-2.5 text-right">
                    <button
                      type="button"
                      onClick={() => handleDeleteAssignment(a.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-red-500/30 bg-red-500/10 px-2.5 py-1 text-[11px] font-semibold text-red-600 dark:text-red-400"
                    >
                      <Trash2 className="h-3 w-3" /> Remove
                    </button>
                  </td>
                </tr>
              ))}
              {assignments.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-muted">No faculty assignments configured yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Import History */}
      <section className="card p-6">
        <h2 className="mb-3 font-display text-lg font-bold text-ink">Dataset Import History</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-line text-xs uppercase tracking-wider text-muted">
                <th className="py-2.5">Batch</th>
                <th className="py-2.5">Status</th>
                <th className="py-2.5">Created</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {imports.map((item) => (
                <tr key={item.id}>
                  <td className="py-2.5 font-mono text-xs text-ink">#{item.id}</td>
                  <td className="py-2.5 text-ink">{item.status}</td>
                  <td className="py-2.5 font-mono text-xs text-muted">{item.created_at}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {user?.role === "system_admin" && (
        <section className="card p-6">
          <h2 className="mb-4 font-display text-lg font-bold text-ink">Security Audit Log ({audit.length})</h2>
          <ul className="space-y-2 text-xs text-muted">
            {audit.slice(0, 40).map((item) => (
              <li key={item.id} className="rounded-xl border border-line bg-canvas/60 px-3.5 py-2.5 font-mono">
                <span className="font-semibold text-ink">{item.action}</span> · {item.entity} · {item.details || ""} · {item.created_at}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
