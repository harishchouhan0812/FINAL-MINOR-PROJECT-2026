import { useEffect, useState } from "react";
import { Download, FileText, Plus, RefreshCw } from "lucide-react";
import api from "../services/api";
import { useAuth } from "../context/AuthContext.jsx";
import { ErrorState } from "../components/ui.jsx";
import { EmptyState, LoadingSkeleton } from "../components/enhanced-ui.jsx";

export default function ReportsCenter() {
  const { user } = useAuth();
  const [reports, setReports] = useState([]);
  const [filter, setFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const isStudent = user?.role === "student";

  const load = () => {
    setLoading(true);
    api
      .get("/reports")
      .then((res) => setReports(Array.isArray(res.data) ? res.data : []))
      .catch((err) => setError(err.response?.data?.detail || "Unable to load reports"))
      .finally(() => setLoading(false));
  };

  useEffect(load, []);

  const triggerDownload = async (downloadUrl, fileName) => {
    setError("");
    try {
      const res = await api.get(downloadUrl.replace(/^\/api/, ""), { responseType: "blob" });
      const blobUrl = URL.createObjectURL(new Blob([res.data], { type: "application/pdf" }));
      const a = document.createElement("a");
      a.href = blobUrl;
      a.download = fileName || "student_os_report.pdf";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(blobUrl);
    } catch (err) {
      setError(err.response?.data?.detail || "Unable to download report PDF.");
    }
  };

  const generateNewReport = async () => {
    setGenerating(true);
    setError("");
    setNotice("");
    try {
      const endpoint = isStudent ? "/reports/student/me" : "/reports/class";
      const { data } = await api.post(endpoint);
      setNotice(`Generated "${data.title}".`);
      load();
      await triggerDownload(data.download_url, data.file_name);
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to generate report.");
    } finally {
      setGenerating(false);
    }
  };

  const filtered = filter === "all" ? reports : reports.filter((r) => r.report_type === filter);

  if (loading) {
    return (
      <div className="space-y-6">
        <LoadingSkeleton className="h-32" />
        <LoadingSkeleton className="h-72" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {error && <ErrorState message={error} />}
      {notice && (
        <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm font-medium text-emerald-700 dark:text-emerald-300">
          {notice}
        </div>
      )}

      <section className="glass-panel flex flex-wrap items-center justify-between gap-4 p-6 sm:p-8">
        <div>
          <p className="font-mono text-[11px] font-semibold uppercase tracking-widest text-teal-700 dark:text-teal-300">
            Automated PDF Archive
          </p>
          <h1 className="mt-1 font-display text-3xl font-extrabold text-ink sm:text-4xl">Report Center</h1>
          <p className="mt-1 text-sm text-muted">
            Download verified PDF performance reports with embedded charts, transparent formulas, and timestamps.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={load}
            className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-surface px-3.5 py-2.5 text-xs font-semibold text-ink hover:border-teal-500"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
          <button
            type="button"
            onClick={generateNewReport}
            disabled={generating}
            className="inline-flex items-center gap-1.5 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white shadow-soft hover:bg-teal-500 disabled:opacity-50"
          >
            <Plus className="h-4 w-4" />
            {generating ? "Generating PDF…" : isStudent ? "Generate My Report" : "Generate Class Report"}
          </button>
        </div>
      </section>

      {!isStudent && (
        <div className="flex flex-wrap gap-2">
          {[
            { id: "all", label: "All Reports" },
            { id: "student_performance", label: "Student Reports" },
            { id: "class_performance", label: "Class Reports" },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setFilter(t.id)}
              className={`rounded-xl px-4 py-2 text-xs font-semibold transition-colors ${
                filter === t.id
                  ? "bg-accent text-white shadow-soft"
                  : "border border-line bg-surface text-muted hover:text-ink"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      )}

      {filtered.length === 0 ? (
        <EmptyState
          icon={FileText}
          title="No reports generated yet"
          description="Generate a PDF performance report to archive and download it here anytime."
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {filtered.map((rep) => (
            <div key={rep.id} className="card flex flex-col justify-between gap-4 p-5">
              <div className="flex items-start gap-3">
                <div className="rounded-xl bg-teal-500/15 p-2.5 text-teal-600 dark:text-teal-300">
                  <FileText className="h-5 w-5" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="truncate font-display text-sm font-bold text-ink">{rep.title}</h3>
                    <span className="rounded-full border border-line bg-canvas px-2 py-0.5 font-mono text-[10px] uppercase text-muted">
                      {rep.report_type.replace("_", " ")}
                    </span>
                  </div>
                  <p className="mt-1 truncate font-mono text-[11px] text-muted">{rep.file_name}</p>
                  <p className="mt-1 text-[11px] text-muted">
                    Created: {rep.created_at ? new Date(rep.created_at).toLocaleString() : "—"}
                  </p>
                </div>
              </div>
              <div className="flex items-center justify-between border-t border-line pt-3">
                <span className="font-mono text-[11px] text-muted">
                  {rep.metadata?.overall_score != null
                    ? `Score: ${rep.metadata.overall_score}%`
                    : rep.metadata?.total_students != null
                    ? `Cohort: ${rep.metadata.total_students} students`
                    : "Verified PDF"}
                </span>
                <button
                  type="button"
                  onClick={() => triggerDownload(rep.download_url, rep.file_name)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500"
                >
                  <Download className="h-3.5 w-3.5" /> Download PDF
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
