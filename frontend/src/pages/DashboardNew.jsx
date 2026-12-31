import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import {
  Activity,
  BookOpen,
  Brain,
  Calendar,
  CheckCircle2,
  ChevronRight,
  Cpu,
  Download,
  Info,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import api from "../services/api";
import { ErrorState, Modal } from "../components/ui.jsx";
import {
  EmptyState,
  EnhancedMetricCard,
  InteractiveInsightCard,
  LoadingSkeleton,
  ProgressRing,
} from "../components/enhanced-ui.jsx";
import RankingCard from "../components/RankingCard.jsx";
import Spatial3D from "../components/Spatial3D.jsx";

const chartTooltipStyle = {
  backgroundColor: "rgb(var(--color-surface-rgb))",
  border: "1px solid rgb(var(--color-line-rgb))",
  borderRadius: "12px",
  color: "rgb(var(--color-ink-rgb))",
  boxShadow: "0 8px 24px rgba(0,0,0,0.12)",
};

export default function DashboardNew() {
  const navigate = useNavigate();
  const [data, setData] = useState(null);
  const [intel, setIntel] = useState(null);
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [selectedInsight, setSelectedInsight] = useState(null);
  const [showMethodology, setShowMethodology] = useState(false);
  const [ranking, setRanking] = useState(null);
  const [loadingRanking, setLoadingRanking] = useState(true);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [committingPlan, setCommittingPlan] = useState(false);

  const loadRanking = () => {
    api
      .get("/ranking/me")
      .then((res) => setRanking(res.data))
      .catch(() => {})
      .finally(() => setLoadingRanking(false));
  };

  useEffect(() => {
    Promise.all([
      api.get("/dashboard/student"),
      api.get("/intelligence/me").catch(() => ({ data: null })),
      api.get("/intelligence/improvement-plan").catch(() => ({ data: null })),
    ])
      .then(([dashRes, intelRes, planRes]) => {
        setData(dashRes.data);
        setIntel(intelRes.data);
        setPlan(planRes.data);
      })
      .catch((err) => setError(err.response?.data?.detail || "Unable to load dashboard"));

    loadRanking();
    const handleFocus = () => loadRanking();
    window.addEventListener("focus", handleFocus);
    return () => window.removeEventListener("focus", handleFocus);
  }, []);

  const handleToggleVisibility = async (isPublic) => {
    try {
      await api.patch("/ranking/visibility", { is_public: isPublic });
      setRanking((prev) => (prev ? { ...prev, is_public: isPublic } : prev));
    } catch {
      /* resync on focus */
    }
  };

  const handleDownloadReport = async () => {
    setDownloadingPdf(true);
    setError("");
    setNotice("");
    try {
      const { data: rep } = await api.post("/reports/student/me");
      const blobRes = await api.get(rep.download_url.replace(/^\/api/, ""), { responseType: "blob" });
      const blobUrl = URL.createObjectURL(new Blob([blobRes.data], { type: "application/pdf" }));
      const a = document.createElement("a");
      a.href = blobUrl;
      a.download = rep.file_name || "student_os_report.pdf";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(blobUrl);
      setNotice(`Generated & downloaded ${rep.file_name}`);
    } catch (err) {
      setError(err.response?.data?.detail || "Unable to generate PDF report right now.");
    } finally {
      setDownloadingPdf(false);
    }
  };

  const handleCommitPlan = async () => {
    setCommittingPlan(true);
    setError("");
    setNotice("");
    try {
      const { data: res } = await api.post("/intelligence/improvement-plan/commit", { deadline_days: 7 });
      setNotice(`Added "${res.title}" (${res.tasks_count} daily tasks) to your Planner!`);
    } catch (err) {
      setError(err.response?.data?.detail || "Unable to save improvement plan.");
    } finally {
      setCommittingPlan(false);
    }
  };

  if (error && !data) return <ErrorState message={error} />;
  if (!data) {
    return (
      <div className="space-y-6">
        <LoadingSkeleton className="h-56" />
        <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-4">
          <LoadingSkeleton className="h-32" />
          <LoadingSkeleton className="h-32" />
          <LoadingSkeleton className="h-32" />
          <LoadingSkeleton className="h-32" />
        </div>
      </div>
    );
  }

  const academic = data.academic;
  const summary = intel?.summary;
  const overallScore = summary?.overall_score ?? academic.overall;
  const hasAssessments = overallScore != null;
  const empty = !hasAssessments && academic.subjects.length === 0;
  const firstName = data.student?.name?.split(" ")[0] || "Student";
  const semComp = intel?.semester_comparison;
  const mlCluster = intel?.ml_analytics?.cluster;
  const mlScore = intel?.ml_analytics?.score_prediction;
  const mlRisk = intel?.ml_analytics?.risk;
  const attInfo = intel?.attendance;

  return (
    <motion.div className="space-y-8" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.35 }}>
      {error && <ErrorState message={error} />}
      {notice && (
        <div className="flex items-center justify-between rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm font-medium text-emerald-700 dark:text-emerald-300">
          <span>{notice}</span>
          <button type="button" onClick={() => navigate("/app/planner")} className="font-bold underline">
            Open Planner →
          </button>
        </div>
      )}

      {/* Hero Section */}
      <section className="glass-panel relative overflow-hidden p-6 sm:p-8">
        <div className="pointer-events-none absolute -right-16 -top-16 h-72 w-72 rounded-full bg-teal-500/15 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-16 -left-16 h-72 w-72 rounded-full bg-indigo-500/10 blur-3xl" />

        <div className="relative z-10 grid items-center gap-8 lg:grid-cols-12">
          <div className="lg:col-span-8">
            <div className="mb-4 flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-2 rounded-full border border-accent/25 bg-accent/10 px-3.5 py-1.5 font-mono text-[11px] font-semibold uppercase tracking-widest text-accent dark:text-teal-300">
                <Brain className="h-3.5 w-3.5" /> Student Intelligence OS
              </span>
              {summary?.current_session && (
                <span className="rounded-full border border-line bg-canvas/80 px-3 py-1 font-mono text-[11px] font-medium text-muted">
                  Session: {summary.current_session}
                </span>
              )}
              <button
                type="button"
                onClick={() => setShowMethodology(true)}
                className="inline-flex items-center gap-1 rounded-full border border-line bg-canvas/80 px-3 py-1 text-[11px] font-medium text-muted hover:text-ink"
              >
                <Info className="h-3 w-3" /> Formulas
              </button>
            </div>
            <h1 className="font-display text-3xl font-extrabold tracking-tight text-ink sm:text-5xl">
              Welcome back, {firstName}
            </h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-muted sm:text-base">
              {data.student?.department ? `${data.student.department} · Semester ${data.student.semester}. ` : ""}
              Understand yourself. Improve yourself. All metrics below are calculated directly from verified academic records.
            </p>
            <div className="mt-6 flex flex-wrap gap-3">
              <button
                type="button"
                onClick={() => navigate("/app/mentor")}
                className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-teal-600 to-cyan-600 px-5 py-2.5 text-sm font-semibold text-white shadow-glow transition-all hover:from-teal-500 hover:to-cyan-500"
              >
                <Brain className="h-4 w-4" /> Ask Agentic AI
              </button>
              <button
                type="button"
                onClick={handleDownloadReport}
                disabled={downloadingPdf}
                className="inline-flex items-center gap-2 rounded-xl border border-line bg-surface px-5 py-2.5 text-sm font-semibold text-ink transition-colors hover:border-teal-500 disabled:opacity-50"
              >
                <Download className="h-4 w-4" /> {downloadingPdf ? "Generating PDF…" : "Download Report (PDF)"}
              </button>
            </div>
          </div>

          <div className="relative flex flex-col items-center lg:col-span-4">
            {hasAssessments ? (
              <>
                <div className="h-52 w-full max-w-[240px]">
                  <Spatial3D variant="mastery" score={overallScore} className="h-full w-full" />
                </div>
                <span className="mt-1 font-mono text-[10px] uppercase tracking-widest text-muted">
                  Mastery Prism · {overallScore}% ({summary?.grade || "—"})
                </span>
              </>
            ) : (
              <div className="flex h-48 w-full max-w-[240px] flex-col items-center justify-center rounded-2xl border border-dashed border-line bg-canvas/60 p-6 text-center">
                <BookOpen className="h-8 w-8 text-muted" />
                <p className="mt-2 text-xs font-semibold text-ink">Awaiting Baseline Data</p>
                <p className="mt-1 text-[11px] text-muted">No scores are invented until assessments or diagnostics are recorded.</p>
              </div>
            )}
          </div>
        </div>
      </section>

      {/* Core Intelligence KPIs */}
      <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-4">
        <EnhancedMetricCard
          label="Weighted Overall Score"
          value={hasAssessments ? `${overallScore}%` : "—"}
          hint={hasAssessments ? `Grade ${summary?.grade || "—"} · ${summary?.assessment_count ?? academic.subjects.length} assessments` : "Insufficient data"}
          icon={TrendingUp}
          color="accent"
        />
        <EnhancedMetricCard
          label="Consistency Index"
          value={summary?.consistency_index != null ? `${summary.consistency_index}/100` : "—"}
          hint={summary?.consistency_band ? summary.consistency_band.replaceAll("_", " ") : "Needs 3+ assessments"}
          icon={Activity}
          color="primary"
        />
        <EnhancedMetricCard
          label="Recorded Attendance"
          value={attInfo?.overall_percent != null ? `${attInfo.overall_percent}%` : "—"}
          hint={attInfo?.overall_percent != null ? `${attInfo.total_attended}/${attInfo.total_conducted} classes` : "Not imported yet"}
          icon={Calendar}
          color={attInfo?.overall_percent != null && attInfo.overall_percent < 75 ? "amber" : "emerald"}
        />
        <EnhancedMetricCard
          label="Semester Δ Trend"
          value={semComp?.available ? `${semComp.delta_points >= 0 ? "+" : ""}${semComp.delta_points} pts` : "—"}
          hint={semComp?.available ? `vs ${semComp.previous_session} (${semComp.direction})` : "Needs 2+ sessions"}
          icon={semComp?.available && semComp.delta_points < 0 ? TrendingDown : Sparkles}
          color={semComp?.available && semComp.delta_points < 0 ? "amber" : "emerald"}
        />
      </div>

      {/* ML Pattern Cluster & Early-Warning Signal */}
      {intel && hasAssessments && (
        <div className="grid gap-5 lg:grid-cols-3">
          <div className="card p-5">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted">
              <Cpu className="h-4 w-4 text-teal-600 dark:text-teal-300" /> Academic Pattern Cluster
            </div>
            <p className="mt-2 font-display text-lg font-bold text-ink">
              {mlCluster?.label || "Unclustered"}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-muted">
              {mlCluster?.description || "Additional records required for unsupervised cohort clustering."}
            </p>
          </div>

          <div className="card p-5">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted">
              <TrendingUp className="h-4 w-4 text-indigo-500" /> Projected Score Range
            </div>
            <p className="mt-2 font-display text-lg font-bold text-ink">
              {mlScore ? `${mlScore.range_low}% – ${mlScore.range_high}%` : "—"}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-muted">
              {mlScore
                ? `${mlScore.model_name} (CV MAE ±${mlScore.cv_mae} pts). Probabilistic estimate, not a guaranteed grade.`
                : "Predictions appear once behavioral & assessment history is sufficient."}
            </p>
          </div>

          <div className="card p-5">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted">
              <Target className="h-4 w-4 text-amber-500" /> Early-Warning Indicator
            </div>
            <div className="mt-2 flex items-center gap-2">
              <p className="font-display text-lg font-bold capitalize text-ink">
                {(mlRisk?.risk_tier || "unknown").replaceAll("_", " ")}
              </p>
              {mlRisk?.risk_probability != null && (
                <span className="rounded-full border border-line bg-canvas px-2 py-0.5 font-mono text-[11px] font-semibold text-muted">
                  {Math.round(mlRisk.risk_probability * 100)}% prob
                </span>
              )}
            </div>
            <p className="mt-1 text-xs leading-relaxed text-muted">
              {mlRisk?.model_name ? `Leak-free ${mlRisk.model_name} · Decision support only.` : "Insufficient data."}
            </p>
          </div>
        </div>
      )}

      {/* Department Engagement Ranking */}
      {!loadingRanking && ranking && <RankingCard ranking={ranking} onToggleVisibility={handleToggleVisibility} />}

      {empty ? (
        <EmptyState
          title="No assessment records yet"
          description="Complete a diagnostic assessment to unlock your Student Intelligence Engine, trend charts, and personalized 7-day plan."
          icon={BookOpen}
          action={
            <button
              type="button"
              onClick={() => navigate("/app/diagnostics")}
              className="rounded-xl bg-accent px-6 py-3 text-sm font-semibold text-white shadow-glow transition-all hover:bg-accent-dark"
            >
              Take a Diagnostic Quiz
            </button>
          }
        />
      ) : (
        <>
          {/* Academic Overview */}
          <section className="card p-6 sm:p-8">
            <div className="mb-6 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="font-display text-2xl font-bold text-ink">Subject-wise Intelligence</h2>
                <p className="mt-1 text-sm text-muted">Weighted averages with 60% benchmark and 75% target lines</p>
              </div>
              <span className="font-mono text-xs text-muted">
                Completeness: {summary?.data_completeness_percent ?? 0}%
              </span>
            </div>

            <div className="grid items-center gap-8 lg:grid-cols-3">
              <div className="flex items-center justify-center lg:col-span-1">
                {hasAssessments && (
                  <ProgressRing
                    value={overallScore}
                    size={180}
                    strokeWidth={12}
                    label="Overall Score"
                    sublabel={`${(intel?.subjects || academic.subjects).length} subjects`}
                  />
                )}
              </div>

              <div className="lg:col-span-2">
                <ResponsiveContainer width="100%" height={280}>
                  <BarChart data={intel?.subjects?.length ? intel.subjects : academic.subjects}>
                    <CartesianGrid stroke="rgba(148,163,184,0.2)" strokeDasharray="3 3" vertical={false} />
                    <XAxis
                      dataKey="subject"
                      tick={{ fontSize: 11, fill: "rgb(var(--color-muted-rgb))" }}
                      interval={0}
                      angle={-16}
                      textAnchor="end"
                      height={76}
                    />
                    <YAxis tick={{ fontSize: 12, fill: "rgb(var(--color-muted-rgb))" }} domain={[0, 100]} />
                    <Tooltip contentStyle={chartTooltipStyle} />
                    <ReferenceLine y={60} stroke="#ef4444" strokeDasharray="4 4" />
                    <ReferenceLine y={75} stroke="#0d9488" strokeDasharray="3 3" />
                    <Bar dataKey="average" name="Avg %" fill="#14b8a6" radius={[8, 8, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </section>

          {/* Attendance & Correlation + Semester Trend */}
          <div className="grid gap-6 xl:grid-cols-2">
            <section className="card p-6 sm:p-8">
              <div className="mb-5 flex items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="rounded-xl bg-teal-500/15 p-2.5 text-teal-600 dark:text-teal-300">
                    <Calendar className="h-5 w-5" />
                  </div>
                  <div>
                    <h3 className="font-display text-xl font-bold text-ink">Attendance &amp; Correlation</h3>
                    <p className="text-xs text-muted">Subject attendance vs. 75% eligibility threshold</p>
                  </div>
                </div>
                {attInfo?.correlation?.pearson_r != null && (
                  <span className="rounded-full border border-line bg-canvas px-2.5 py-1 font-mono text-[11px] font-semibold text-ink">
                    r = {attInfo.correlation.pearson_r}
                  </span>
                )}
              </div>
              {attInfo?.subjects?.length ? (
                <>
                  <ResponsiveContainer width="100%" height={230}>
                    <BarChart data={attInfo.subjects}>
                      <CartesianGrid stroke="rgba(148,163,184,0.2)" strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="subject" tick={{ fontSize: 10, fill: "rgb(var(--color-muted-rgb))" }} />
                      <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "rgb(var(--color-muted-rgb))" }} />
                      <Tooltip contentStyle={chartTooltipStyle} />
                      <ReferenceLine y={75} stroke="#f59e0b" strokeDasharray="4 4" />
                      <Bar dataKey="percent" name="Attendance %" fill="#6366f1" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                  <p className="mt-3 text-xs text-muted">
                    {attInfo.correlation?.interpretation}{" "}
                    <span className="italic">({attInfo.correlation?.disclaimer})</span>
                  </p>
                </>
              ) : (
                <div className="flex h-[240px] items-center justify-center text-sm text-muted">
                  No attendance summaries recorded yet.
                </div>
              )}
            </section>

            <section className="card p-6 sm:p-8">
              <div className="mb-5 flex items-center gap-3">
                <div className="rounded-xl bg-indigo-500/15 p-2.5 text-indigo-600 dark:text-indigo-400">
                  <Activity className="h-5 w-5" />
                </div>
                <div>
                  <h3 className="font-display text-xl font-bold text-ink">Chronological Performance Trend</h3>
                  <p className="text-xs text-muted">
                    {intel?.semester_trends?.length >= 2
                      ? `Sessions: ${intel.semester_trends.map((s) => `${s.session} (${s.average}%)`).join(" → ")}`
                      : "Recorded assessment trajectory"}
                  </p>
                </div>
              </div>
              {academic.trend.length ? (
                <ResponsiveContainer width="100%" height={250}>
                  <LineChart data={academic.trend}>
                    <CartesianGrid stroke="rgba(148,163,184,0.2)" strokeDasharray="3 3" />
                    <XAxis dataKey="date" tick={{ fontSize: 10, fill: "rgb(var(--color-muted-rgb))" }} />
                    <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "rgb(var(--color-muted-rgb))" }} />
                    <Tooltip contentStyle={chartTooltipStyle} />
                    <Legend />
                    <Line
                      type="monotone"
                      dataKey="percent"
                      name="Score %"
                      stroke="#14b8a6"
                      strokeWidth={3}
                      dot={{ fill: "#14b8a6", r: 4 }}
                      activeDot={{ r: 7 }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              ) : (
                <div className="flex h-[250px] items-center justify-center text-sm text-muted">
                  No dated assessments to plot
                </div>
              )}
            </section>
          </div>

          {/* Personalized 7-Day Improvement Plan */}
          {plan?.weekly_plan?.length > 0 && (
            <section className="card p-6 sm:p-8">
              <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
                <div>
                  <h2 className="font-display text-2xl font-bold text-ink">{plan.title}</h2>
                  <p className="mt-1 text-xs text-muted">{plan.adaptive_note}</p>
                </div>
                <button
                  type="button"
                  onClick={handleCommitPlan}
                  disabled={committingPlan}
                  className="inline-flex items-center gap-2 rounded-xl bg-teal-600 px-4 py-2.5 text-xs font-semibold text-white shadow-soft hover:bg-teal-500 disabled:opacity-50"
                >
                  <CheckCircle2 className="h-4 w-4" />
                  {committingPlan ? "Saving…" : "Commit 7-Day Plan to Planner"}
                </button>
              </div>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                {plan.weekly_plan.slice(0, 4).map((day) => (
                  <div key={day.day} className="rounded-xl border border-line bg-canvas/70 p-4">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-[11px] font-bold uppercase text-teal-700 dark:text-teal-300">Day {day.day}</span>
                      <span className="font-mono text-[10px] text-muted">{day.duration}</span>
                    </div>
                    <p className="mt-1.5 text-sm font-semibold text-ink">{day.focus}</p>
                    <p className="mt-1 text-xs leading-relaxed text-muted">{day.task}</p>
                    <p className="mt-2 font-mono text-[10px] text-emerald-700 dark:text-emerald-300">Target: {day.measurable_outcome}</p>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Latest Insights */}
          {data.insights.length > 0 && (
            <section>
              <div className="mb-5 flex items-center justify-between">
                <div>
                  <h2 className="font-display text-2xl font-bold text-ink">Detected Grey Areas</h2>
                  <p className="mt-1 text-sm text-muted">
                    {data.intelligence.insight_count} evidence-backed insights from your records
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => navigate("/app/insights")}
                  className="group flex items-center gap-1.5 rounded-xl border border-line bg-surface px-4 py-2 text-xs font-semibold text-accent dark:text-teal-300 shadow-soft hover:border-accent"
                >
                  View All <ChevronRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
                </button>
              </div>
              <div className="grid gap-5 xl:grid-cols-2">
                {data.insights.slice(0, 4).map((insight) => (
                  <InteractiveInsightCard
                    key={insight.id}
                    insight={insight}
                    onExpand={() => setSelectedInsight(insight)}
                  />
                ))}
              </div>
            </section>
          )}
        </>
      )}

      {/* Insight Detail Modal */}
      {selectedInsight && (
        <Modal title={selectedInsight.title} onClose={() => setSelectedInsight(null)}>
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-muted">{selectedInsight.explanation}</p>
            {selectedInsight.recommended_action && (
              <div className="rounded-xl border border-accent/25 bg-accent/10 p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-accent dark:text-teal-300">Recommended Action</p>
                <p className="mt-1 text-sm text-ink">{selectedInsight.recommended_action}</p>
              </div>
            )}
            {selectedInsight.evidence && (
              <div className="rounded-xl border border-line bg-canvas p-4">
                <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">Evidence Snapshot</p>
                <pre className="overflow-x-auto font-mono text-xs text-ink">{JSON.stringify(selectedInsight.evidence, null, 2)}</pre>
              </div>
            )}
          </div>
        </Modal>
      )}

      {/* Transparent Scoring Methodology Modal */}
      {showMethodology && (
        <Modal title="Transparent Scoring Methodology" onClose={() => setShowMethodology(false)}>
          <div className="space-y-3 text-xs">
            {intel?.methodology && Object.entries(intel.methodology).map(([key, spec]) => (
              <div key={key} className="rounded-xl border border-line bg-canvas p-3.5">
                <p className="font-display text-sm font-bold capitalize text-ink">{key.replaceAll("_", " ")}</p>
                {spec.formula && (
                  <code className="mt-1 block rounded bg-surface px-2 py-1 font-mono text-[11px] text-teal-700 dark:text-teal-300">
                    {spec.formula}
                  </code>
                )}
                {spec.interpretation && <p className="mt-1.5 text-muted">{spec.interpretation}</p>}
                {spec.note && <p className="mt-1 italic text-muted">{spec.note}</p>}
              </div>
            ))}
          </div>
        </Modal>
      )}
    </motion.div>
  );
}
