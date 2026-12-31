import { useState, useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import {
  Activity,
  BookOpen,
  Brain,
  Calendar,
  CheckCircle2,
  Download,
  FileText,
  KeyRound,
  Lightbulb,
  MessageCircle,
  Mic,
  MicOff,
  RefreshCw,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Square,
  Target,
  Trash2,
  TrendingUp,
  Volume2,
  VolumeX,
  Wifi,
  Wrench,
  X,
} from "lucide-react";
import api from "../services/api";
import Spatial3D from "../components/Spatial3D.jsx";
import {
  createSpeechRecognizer,
  isSttSupported,
  isTtsSupported,
  speakText,
  stopSpeaking,
} from "../services/voiceService.js";

function FormattedText({ text }) {
  const lines = String(text || "").split("\n");
  return (
    <div className="space-y-1.5 text-sm leading-relaxed text-ink">
      {lines.map((raw, idx) => {
        const line = raw.trim();
        if (!line) return <div key={idx} className="h-1" />;
        if (line.startsWith("### ") || line.startsWith("## ")) {
          return (
            <h4 key={idx} className="pt-1 font-display text-base font-bold text-ink">
              {line.replace(/^#+\s*/, "")}
            </h4>
          );
        }
        const renderInline = (str) => {
          const parts = str.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g);
          return parts.map((p, i) => {
            if (p.startsWith("**") && p.endsWith("**")) {
              return <strong key={i} className="font-semibold text-ink">{p.slice(2, -2)}</strong>;
            }
            if (p.startsWith("`") && p.endsWith("`")) {
              return (
                <code key={i} className="rounded bg-surface px-1.5 py-0.5 font-mono text-xs text-accent dark:text-teal-300">
                  {p.slice(1, -1)}
                </code>
              );
            }
            if (p.startsWith("*") && p.endsWith("*") && p.length > 2) {
              return <em key={i} className="italic text-muted">{p.slice(1, -1)}</em>;
            }
            return p;
          });
        };
        if (line.startsWith("- ") || line.startsWith("* ")) {
          return (
            <div key={idx} className="flex items-start gap-2 pl-1">
              <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-teal-500" />
              <span>{renderInline(line.slice(2))}</span>
            </div>
          );
        }
        return <p key={idx}>{renderInline(line)}</p>;
      })}
    </div>
  );
}

const PROVIDER_DEFAULTS = {
  local: { label: "Built-in Agentic Engine (Offline / Free)", base_url: "", default_model: "studentos-agent-v1" },
  openai: { label: "OpenAI (ChatGPT API)", base_url: "https://api.openai.com/v1", default_model: "gpt-4o-mini" },
  gemini: { label: "Google Gemini (OpenAI-Compatible)", base_url: "https://generativelanguage.googleapis.com/v1beta/openai", default_model: "gemini-2.5-flash" },
  groq: { label: "Groq (Ultra-Fast Llama)", base_url: "https://api.groq.com/openai/v1", default_model: "llama-3.3-70b-versatile" },
  openrouter: { label: "OpenRouter (Multi-Model Gateway)", base_url: "https://openrouter.ai/api/v1", default_model: "openai/gpt-4o-mini" },
  custom: { label: "Custom / Local Ollama (Dev Only)", base_url: "http://localhost:11434/v1", default_model: "llama3.2" },
};

export default function MentorNew() {
  const navigate = useNavigate();
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [toolsList, setToolsList] = useState([]);
  const [showToolsInfo, setShowToolsInfo] = useState(false);

  // Configuration modal states (all properly declared!)
  const [showConfig, setShowConfig] = useState(false);
  const [status, setStatus] = useState({});
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [hasSavedKey, setHasSavedKey] = useState(false);
  const [maskedKey, setMaskedKey] = useState("");

  // Form states for API config
  const [formProvider, setFormProvider] = useState("local");
  const [formBaseUrl, setFormBaseUrl] = useState("");
  const [formModel, setFormModel] = useState("studentos-agent-v1");
  const [formApiKey, setFormApiKey] = useState("");
  const [formPersona, setFormPersona] = useState("career_strategist");
  const [savingCfg, setSavingCfg] = useState(false);
  const [testingCfg, setTestingCfg] = useState(false);
  const [testResult, setTestResult] = useState(null);

  // Voice states
  const [voiceStatus, setVoiceStatus] = useState("idle"); // idle | listening | processing | speaking | error
  const [voiceError, setVoiceError] = useState("");
  const [autoSpeak, setAutoSpeak] = useState(false);
  const [speakingIdx, setSpeakingIdx] = useState(null);
  const recognizerRef = useRef(null);
  const messagesEndRef = useRef(null);

  const loadInitial = async () => {
    try {
      const { data } = await api.get("/mentor/config");
      // Backend returns flat keys + status object
      setStatus(data.status || {});
      setFormProvider(data.provider || "local");
      setFormBaseUrl(data.base_url || "");
      setFormModel(data.model_name || PROVIDER_DEFAULTS[data.provider || "local"]?.default_model || "");
      setFormPersona(data.persona || "career_strategist");
      setHasSavedKey(Boolean(data.has_api_key));
      setMaskedKey(data.masked_api_key || "");
    } catch {
      // Keep safe defaults
    }
  };

  useEffect(() => {
    loadInitial();
    api.get("/agent/history").then((res) => setMessages(res.data || [])).catch(() => {});
    api.get("/agent/tools").then((res) => setToolsList(res.data || [])).catch(() => {});
    return () => {
      recognizerRef.current?.abort();
      stopSpeaking();
    };
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const suggestedPrompts = [
    { icon: TrendingUp, text: "Analyze my overall academic performance", category: "Intelligence" },
    { icon: Target, text: "Which subject requires the most attention?", category: "Weak Areas" },
    { icon: Calendar, text: "Compare my previous and current semester", category: "Trends" },
    { icon: Activity, text: "Show me my attendance analysis", category: "Attendance" },
    { icon: Lightbulb, text: "Create an improvement plan based on my latest results", category: "Strategy" },
    { icon: FileText, text: "Generate my academic performance report", category: "PDF Report" },
  ];

  const downloadAuthenticatedReport = async (downloadUrl, fileName) => {
    setError("");
    try {
      const res = await api.get(downloadUrl.replace(/^\/api/, ""), { responseType: "blob" });
      const blobUrl = URL.createObjectURL(new Blob([res.data], { type: "application/pdf" }));
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = fileName || "student_os_report.pdf";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(blobUrl);
      setNotice(`Downloaded ${fileName || "PDF report"}.`);
    } catch (err) {
      setError(err.response?.data?.detail || "Unable to download report.");
    }
  };

  const handleProviderChange = (provider) => {
    setFormProvider(provider);
    const def = PROVIDER_DEFAULTS[provider];
    if (def) {
      setFormBaseUrl(def.base_url);
      setFormModel(def.default_model);
    }
    setTestResult(null);
  };

  const handleTestConnection = async () => {
    setTestingCfg(true);
    setTestResult(null);
    setError("");
    try {
      const { data } = await api.post("/mentor/test", {
        provider: formProvider,
        base_url: formBaseUrl,
        model_name: formModel,
        api_key: formApiKey || null,
      });
      setTestResult(data);
    } catch (err) {
      setTestResult({ ok: false, message: err.response?.data?.detail || "Connection test failed." });
    } finally {
      setTestingCfg(false);
    }
  };

  const handleSaveConfig = async (e) => {
    e.preventDefault();
    setSavingCfg(true);
    setError("");
    setNotice("");
    try {
      const { data } = await api.put("/mentor/config", {
        provider: formProvider,
        base_url: formBaseUrl,
        model_name: formModel,
        api_key: formApiKey || null,
        persona: formPersona,
      });
      setStatus(data.status || {});
      setHasSavedKey(Boolean(data.has_api_key));
      setMaskedKey(data.masked_api_key || "");
      setFormApiKey("");
      setShowConfig(false);
      setNotice(`Settings saved! Active mode: ${formProvider === "local" ? "Built-in Agentic Engine" : formProvider}.`);
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to save configuration.");
    } finally {
      setSavingCfg(false);
    }
  };

  const handleClearConfig = async () => {
    setError("");
    try {
      await api.delete("/mentor/config");
      setFormProvider("local");
      setFormBaseUrl("");
      setFormModel("studentos-agent-v1");
      setFormApiKey("");
      setHasSavedKey(false);
      setMaskedKey("");
      setTestResult(null);
      await loadInitial();
      setNotice("Switched back to Built-in Agentic Engine and cleared saved API key.");
    } catch {
      setError("Unable to clear configuration.");
    }
  };

  const handleClearChat = async () => {
    try {
      await api.delete("/agent/history");
      setMessages([]);
      stopSpeaking();
      setNotice("Conversation history cleared.");
    } catch {
      setError("Unable to clear chat history.");
    }
  };

  const handleConfirmPendingAction = async (msgIndex, pendingAction, approved) => {
    setError("");
    try {
      const { data } = await api.post("/agent/confirm", {
        proposal_id: pendingAction.proposal_id,
        approved,
      });
      setMessages((prev) =>
        prev.map((m, idx) =>
          idx === msgIndex
            ? { ...m, pending_action: null, action_status: approved ? "approved" : "cancelled" }
            : m
        )
      );
      if (data.message) {
        setMessages((prev) => [...prev, { role: "assistant", content: data.message, tool_calls: approved ? [{ tool: pendingAction.action_type, ok: true }] : [] }]);
      }
      if (approved) setNotice("Study goal created in your Planner!");
    } catch (err) {
      setError(err.response?.data?.detail || "Failed to process confirmation.");
    }
  };

  const handleSpeakMessage = (text, idx) => {
    if (speakingIdx === idx) {
      stopSpeaking();
      setSpeakingIdx(null);
      setVoiceStatus("idle");
      return;
    }
    setSpeakingIdx(idx);
    setVoiceStatus("speaking");
    speakText(text, {
      onEnd: () => {
        setSpeakingIdx(null);
        setVoiceStatus("idle");
      },
      onError: (msg) => {
        setVoiceError(msg);
        setSpeakingIdx(null);
        setVoiceStatus("error");
      },
    });
  };

  const sendMessage = async (text = input, modality = "text") => {
    const clean = String(text || "").trim();
    if (!clean || loading) return;

    const userMessage = { role: "user", content: clean, modality };
    setMessages((prev) => [...prev, userMessage]);
    setInput("");
    setLoading(true);
    setNotice("");
    setError("");
    if (modality === "voice") setVoiceStatus("processing");

    try {
      const { data } = await api.post("/agent/chat", { message: clean, modality });
      const aiMessage = {
        role: "assistant",
        content: data.content || "No response returned.",
        speech_summary: data.speech_summary,
        mode: data.mode,
        model: data.model,
        tool_calls: data.tool_calls || [],
        pending_action: data.pending_action || null,
        report_link: data.report_link || null,
        navigation_target: data.navigation_target || null,
        modality,
      };
      setMessages((prev) => {
        const next = [...prev, aiMessage];
        if ((autoSpeak || modality === "voice") && isTtsSupported()) {
          const newIdx = next.length - 1;
          setSpeakingIdx(newIdx);
          setVoiceStatus("speaking");
          speakText(data.speech_summary || data.content, {
            onEnd: () => {
              setSpeakingIdx(null);
              setVoiceStatus("idle");
            },
            onError: () => {
              setSpeakingIdx(null);
              setVoiceStatus("idle");
            },
          });
        } else {
          setVoiceStatus("idle");
        }
        return next;
      });

      if (data.navigation_target) {
        setTimeout(() => navigate(data.navigation_target), 900);
      }
    } catch (err) {
      const msg = err.response?.data?.detail || "Unable to reach the Agentic AI service.";
      setMessages((prev) => [...prev, { role: "assistant", content: msg, error: true }]);
      setVoiceStatus("error");
      setVoiceError(msg);
    } finally {
      setLoading(false);
    }
  };

  const toggleVoiceInput = () => {
    setVoiceError("");
    if (voiceStatus === "listening") {
      recognizerRef.current?.stop();
      setVoiceStatus("idle");
      return;
    }
    if (!isSttSupported()) {
      setVoiceError("Voice input requires a browser with Web Speech API support (Chrome, Edge, or Safari). You can type your command normally.");
      setVoiceStatus("error");
      return;
    }
    stopSpeaking();
    setSpeakingIdx(null);
    const rec = createSpeechRecognizer({
      onInterim: (text) => setInput(text),
      onResult: (finalText) => {
        setInput(finalText);
        rec.stop();
        sendMessage(finalText, "voice");
      },
      onError: (msg) => {
        setVoiceError(msg);
        setVoiceStatus("error");
      },
      onEnd: () => {
        setVoiceStatus((prev) => (prev === "listening" ? "idle" : prev));
      },
    });
    recognizerRef.current = rec;
    try {
      rec.start();
      setVoiceStatus("listening");
    } catch {
      setVoiceError("Unable to start microphone capture. Please retry.");
      setVoiceStatus("error");
    }
  };

  const voiceBadge = {
    idle: null,
    listening: { label: "Listening… speak now", cls: "border-red-500/40 bg-red-500/15 text-red-600 dark:text-red-300 animate-pulse" },
    processing: { label: "Executing tools…", cls: "border-indigo-500/40 bg-indigo-500/15 text-indigo-600 dark:text-indigo-300" },
    speaking: { label: "Speaking response…", cls: "border-teal-500/40 bg-teal-500/15 text-teal-700 dark:text-teal-300" },
    error: { label: "Voice retry available", cls: "border-amber-500/40 bg-amber-500/15 text-amber-700 dark:text-amber-300" },
  }[voiceStatus];

  return (
    <motion.div className="flex h-[calc(100vh-8.5rem)] flex-col gap-4" initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
      {/* Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line bg-surface px-5 py-3 shadow-card">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-teal-600 to-indigo-600 text-white shadow-soft">
            <Brain className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <p className="font-display text-sm font-bold text-ink">Agentic AI Assistant</p>
              <span className="rounded-full border border-teal-500/25 bg-teal-500/10 px-2 py-0.5 font-mono text-[10px] font-semibold uppercase text-teal-700 dark:text-teal-300">
                {toolsList.length || 9} Tools Ready
              </span>
            </div>
            <p className="font-mono text-[11px] text-muted">
              {status?.mode === "personal_api"
                ? `BYO LLM Tool-Calling · ${status.provider} (${status.model})`
                : status?.mode === "system_api"
                ? `Campus LLM · ${status.model}`
                : "Built-in Deterministic Agent · Voice + Tool Calling"}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {voiceBadge && (
            <span className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-semibold ${voiceBadge.cls}`}>
              <Mic className="h-3 w-3" /> {voiceBadge.label}
            </span>
          )}
          <button
            type="button"
            onClick={() => {
              if (autoSpeak) stopSpeaking();
              setAutoSpeak((v) => !v);
            }}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition-colors ${
              autoSpeak
                ? "border-teal-500/40 bg-teal-500/15 text-teal-700 dark:text-teal-300"
                : "border-line bg-canvas text-muted hover:text-ink"
            }`}
            title="Toggle automatic spoken responses"
          >
            {autoSpeak ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
            {autoSpeak ? "Voice On" : "Voice Off"}
          </button>
          <button
            type="button"
            onClick={() => setShowToolsInfo((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 py-2 text-xs font-semibold text-muted hover:text-ink"
          >
            <Wrench className="h-3.5 w-3.5" /> Tools
          </button>
          {messages.length > 0 && (
            <button
              type="button"
              onClick={handleClearChat}
              className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 py-2 text-xs font-semibold text-muted hover:text-red-500"
            >
              <Trash2 className="h-3.5 w-3.5" /> Clear
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setTestResult(null);
              setShowConfig(true);
            }}
            className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white shadow-soft hover:bg-indigo-500"
          >
            <KeyRound className="h-3.5 w-3.5" />
            {status?.provider && status.provider !== "local" ? "API Settings" : "Configure API"}
          </button>
        </div>
      </div>

      {/* Notices & Errors */}
      {error && (
        <div className="flex items-center justify-between rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs font-medium text-red-700 dark:text-red-300">
          <span>{error}</span>
          <button type="button" onClick={() => setError("")} className="font-bold">Dismiss</button>
        </div>
      )}
      {voiceError && (
        <div className="flex items-center justify-between rounded-2xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs font-medium text-amber-800 dark:text-amber-300">
          <span>{voiceError}</span>
          <button type="button" onClick={toggleVoiceInput} className="inline-flex items-center gap-1 font-bold underline">
            <RefreshCw className="h-3 w-3" /> Retry
          </button>
        </div>
      )}
      {notice && (
        <div className="flex items-center justify-between rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs font-medium text-emerald-700 dark:text-emerald-300">
          <span>{notice}</span>
          <Link to="/app/planner" className="font-bold underline">Open Planner →</Link>
        </div>
      )}

      {/* Registered Tools Drawer */}
      {showToolsInfo && (
        <div className="card grid gap-2 p-4 sm:grid-cols-3">
          {toolsList.map((t) => (
            <div key={t.name} className="rounded-xl border border-line bg-canvas/70 p-2.5">
              <div className="flex items-center justify-between gap-2">
                <code className="font-mono text-[11px] font-semibold text-teal-700 dark:text-teal-300">{t.name}()</code>
                {t.requires_confirmation && (
                  <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-amber-700 dark:text-amber-300">Confirm</span>
                )}
              </div>
              <p className="mt-1 text-[11px] leading-snug text-muted">{t.description}</p>
            </div>
          ))}
        </div>
      )}

      {messages.length === 0 && !showToolsInfo && (
        <section className="glass-panel relative overflow-hidden p-5 sm:p-6">
          <div className="relative z-10 flex flex-wrap items-center justify-between gap-6">
            <div>
              <div className="mb-2 inline-flex items-center gap-2 rounded-full border border-teal-500/25 bg-teal-500/10 px-3 py-1">
                <Sparkles className="h-3.5 w-3.5 text-teal-600 dark:text-teal-400" />
                <span className="font-mono text-[10px] font-semibold uppercase tracking-widest text-teal-700 dark:text-teal-300">
                  Tool-Calling · Voice-Enabled · Verified Data
                </span>
              </div>
              <h1 className="font-display text-2xl font-extrabold text-ink sm:text-3xl">
                Speak or Ask STUDENT OS Anything
              </h1>
              <p className="mt-1 max-w-2xl text-sm text-muted">
                Every response executes real backend analytics tools against your verified records. Click the mic to say <em>"Student OS, analyze my performance"</em> or <em>"Generate my semester report"</em>.
              </p>
            </div>
            <div className="hidden h-24 w-24 shrink-0 sm:block">
              <Spatial3D variant="neural" accentColor="#0d9488" secondaryColor="#6366f1" className="h-full w-full" />
            </div>
          </div>
        </section>
      )}

      {/* Chat Area */}
      <div className="card flex flex-1 flex-col overflow-hidden">
        <div className="flex-1 overflow-y-auto p-5 sm:p-6">
          {messages.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center">
              <div className="grid w-full max-w-4xl gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {suggestedPrompts.map((q, i) => (
                  <button
                    key={i}
                    type="button"
                    onClick={() => sendMessage(q.text)}
                    className="group flex flex-col gap-2 rounded-2xl border border-line bg-canvas/70 p-4 text-left transition-all hover:border-teal-500/40 hover:bg-canvas"
                  >
                    <div className="flex items-center justify-between">
                      <div className="rounded-lg bg-teal-500/15 p-2 text-teal-600 dark:text-teal-400">
                        <q.icon className="h-4 w-4" />
                      </div>
                      <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-muted">{q.category}</span>
                    </div>
                    <p className="text-sm font-medium text-ink">{q.text}</p>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="space-y-5">
              {messages.map((msg, i) => (
                <MessageBubble
                  key={msg.id || i}
                  message={msg}
                  isSpeaking={speakingIdx === i}
                  onSpeak={() => handleSpeakMessage(msg.speech_summary || msg.content, i)}
                  onConfirm={(approved) => handleConfirmPendingAction(i, msg.pending_action, approved)}
                  onDownloadReport={(link) => downloadAuthenticatedReport(link.download_url, link.file_name)}
                />
              ))}
              {loading && (
                <div className="flex items-start gap-3">
                  <div className="rounded-xl bg-teal-600 p-2.5 text-white">
                    <Brain className="h-4 w-4 animate-pulse" />
                  </div>
                  <div className="rounded-2xl border border-line bg-canvas px-4 py-3 text-xs text-muted">
                    Selecting analytics tools and retrieving your verified academic records…
                  </div>
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
          )}
        </div>

        {/* Input & Voice Control Bar */}
        <div className="border-t border-line bg-canvas/70 p-3.5 sm:p-4">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage(input, "text");
            }}
            className="flex items-center gap-2.5"
          >
            <button
              type="button"
              onClick={toggleVoiceInput}
              disabled={loading}
              aria-label={voiceStatus === "listening" ? "Stop voice input" : "Start voice input"}
              className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border transition-all ${
                voiceStatus === "listening"
                  ? "border-red-500 bg-red-500 text-white shadow-glow"
                  : "border-line bg-surface text-teal-600 hover:border-teal-500 dark:text-teal-300"
              }`}
            >
              {voiceStatus === "listening" ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
            </button>
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder='Ask or say: "Analyze my performance" or "Create a study task for DBMS"...'
              disabled={loading}
              className="flex-1 rounded-xl border border-line bg-surface px-4 py-2.5 text-sm text-ink focus:border-teal-500 focus:outline-none disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={loading || !input.trim()}
              className="flex h-11 items-center gap-1.5 rounded-xl bg-teal-600 px-5 text-sm font-semibold text-white shadow-soft transition-colors hover:bg-teal-500 disabled:opacity-50"
            >
              <Send className="h-4 w-4" />
            </button>
          </form>
        </div>
      </div>

      {/* API Config Modal */}
      {showConfig && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/65 p-4 backdrop-blur-sm"
          onClick={() => setShowConfig(false)}
        >
          <form
            onSubmit={handleSaveConfig}
            onClick={(e) => e.stopPropagation()}
            className="card max-h-[90vh] w-full max-w-lg overflow-y-auto p-6 shadow-soft-lg"
          >
            <div className="mb-5 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <Settings2 className="h-5 w-5 text-indigo-500" />
                <h3 className="font-display text-lg font-bold text-ink">AI Provider &amp; Security Settings</h3>
              </div>
              <button type="button" onClick={() => setShowConfig(false)} className="text-muted hover:text-ink">
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="space-y-4">
              <div className="flex items-center gap-2 rounded-xl border border-emerald-500/25 bg-emerald-500/10 px-3 py-2 text-[11px] text-emerald-700 dark:text-emerald-300">
                <ShieldCheck className="h-4 w-4 shrink-0" />
                <span>API keys are encrypted at rest and never exposed to the browser or other users.</span>
              </div>

              <label className="block text-xs font-semibold uppercase tracking-wider text-muted">
                Provider
                <select
                  value={formProvider}
                  onChange={(e) => handleProviderChange(e.target.value)}
                  className="mt-1.5 w-full rounded-xl border border-line bg-canvas px-3.5 py-2.5 text-sm text-ink focus:border-indigo-500 focus:outline-none"
                >
                  {Object.entries(PROVIDER_DEFAULTS).map(([key, info]) => (
                    <option key={key} value={key}>{info.label}</option>
                  ))}
                </select>
              </label>

              {formProvider !== "local" && (
                <>
                  <label className="block text-xs font-semibold uppercase tracking-wider text-muted">
                    API Key {hasSavedKey && <span className="ml-2 font-mono text-[10px] lowercase text-emerald-600">(saved: {maskedKey})</span>}
                    <input
                      type="password"
                      value={formApiKey}
                      onChange={(e) => setFormApiKey(e.target.value)}
                      placeholder={hasSavedKey ? "Leave blank to keep existing key" : "Paste your API key"}
                      className="mt-1.5 w-full rounded-xl border border-line bg-canvas px-3.5 py-2.5 font-mono text-xs text-ink focus:border-indigo-500 focus:outline-none"
                    />
                  </label>

                  <label className="block text-xs font-semibold uppercase tracking-wider text-muted">
                    Base URL (HTTPS allowlisted)
                    <input
                      type="text"
                      value={formBaseUrl}
                      onChange={(e) => setFormBaseUrl(e.target.value)}
                      className="mt-1.5 w-full rounded-xl border border-line bg-canvas px-3.5 py-2.5 font-mono text-xs text-ink focus:border-indigo-500 focus:outline-none"
                    />
                  </label>

                  <label className="block text-xs font-semibold uppercase tracking-wider text-muted">
                    Model Name
                    <input
                      type="text"
                      value={formModel}
                      onChange={(e) => setFormModel(e.target.value)}
                      className="mt-1.5 w-full rounded-xl border border-line bg-canvas px-3.5 py-2.5 font-mono text-xs text-ink focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                </>
              )}

              <label className="block text-xs font-semibold uppercase tracking-wider text-muted">
                Coaching Persona
                <select
                  value={formPersona}
                  onChange={(e) => setFormPersona(e.target.value)}
                  className="mt-1.5 w-full rounded-xl border border-line bg-canvas px-3.5 py-2.5 text-sm text-ink focus:border-indigo-500 focus:outline-none"
                >
                  <option value="career_strategist">Career Strategist</option>
                  <option value="exam_coach">Exam Coach</option>
                  <option value="socratic_tutor">Socratic Tutor</option>
                </select>
              </label>

              {testResult && (
                <div
                  className={`rounded-xl border px-3 py-2 text-xs font-medium ${
                    testResult.ok
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
                  }`}
                >
                  {testResult.message}
                </div>
              )}

              <div className="flex flex-wrap gap-2 pt-2">
                {formProvider !== "local" && (
                  <button
                    type="button"
                    onClick={handleTestConnection}
                    disabled={testingCfg}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-canvas px-4 py-2.5 text-xs font-semibold text-ink hover:border-indigo-500 disabled:opacity-50"
                  >
                    <Wifi className="h-3.5 w-3.5" /> {testingCfg ? "Testing…" : "Test Connection"}
                  </button>
                )}
                {hasSavedKey && (
                  <button
                    type="button"
                    onClick={handleClearConfig}
                    className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs font-semibold text-red-600 dark:text-red-300"
                  >
                    Reset to Built-in
                  </button>
                )}
                <button
                  type="submit"
                  disabled={savingCfg}
                  className="ml-auto rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-semibold text-white shadow-soft hover:bg-indigo-500 disabled:opacity-50"
                >
                  {savingCfg ? "Saving…" : "Save Settings"}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </motion.div>
  );
}

function MessageBubble({ message, isSpeaking, onSpeak, onConfirm, onDownloadReport }) {
  const isUser = message.role === "user";
  const isError = message.error;
  const tools = message.tool_calls || [];

  return (
    <div className={`flex items-start gap-3 ${isUser ? "flex-row-reverse" : ""}`}>
      <div
        className={`rounded-xl p-2.5 text-white shadow-soft ${
          isUser ? "bg-accent" : isError ? "bg-red-500" : "bg-gradient-to-br from-teal-600 to-indigo-600"
        }`}
      >
        {isUser ? (message.modality === "voice" ? <Mic className="h-4 w-4" /> : <MessageCircle className="h-4 w-4" />) : <Brain className="h-4 w-4" />}
      </div>
      <div className="max-w-[85%] space-y-2">
        {/* Transparent tool-calling execution pills */}
        {!isUser && tools.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {tools.map((t, idx) => (
              <span
                key={idx}
                className="inline-flex items-center gap-1 rounded-full border border-teal-500/25 bg-teal-500/10 px-2 py-0.5 font-mono text-[10px] font-medium text-teal-700 dark:text-teal-300"
              >
                <Wrench className="h-2.5 w-2.5" /> {t.tool}()
              </span>
            ))}
          </div>
        )}

        <div
          className={`rounded-2xl border p-4 ${
            isUser
              ? "border-accent/25 bg-accent/10"
              : isError
              ? "border-red-500/25 bg-red-500/10"
              : "border-line bg-canvas/85"
          }`}
        >
          {isUser ? (
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink">{message.content}</p>
          ) : (
            <FormattedText text={message.content} />
          )}

          {/* Confirmation Card for Mutating Actions */}
          {message.pending_action && (
            <div className="mt-3 rounded-xl border border-amber-500/35 bg-amber-500/10 p-3.5">
              <p className="text-[11px] font-bold uppercase tracking-wider text-amber-800 dark:text-amber-300">
                Action Confirmation Required
              </p>
              <p className="mt-1 text-xs text-ink">{message.pending_action.summary}</p>
              <div className="mt-3 flex gap-2">
                <button
                  type="button"
                  onClick={() => onConfirm(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-500"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" /> Approve &amp; Create
                </button>
                <button
                  type="button"
                  onClick={() => onConfirm(false)}
                  className="rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-semibold text-muted hover:text-ink"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          {/* Real PDF Download Link Card */}
          {message.report_link && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-teal-500/30 bg-teal-500/10 p-3.5">
              <div className="flex items-center gap-2.5">
                <FileText className="h-5 w-5 text-teal-600 dark:text-teal-300" />
                <div>
                  <p className="text-xs font-bold text-ink">{message.report_link.title}</p>
                  <p className="font-mono text-[10px] text-muted">{message.report_link.file_name}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => onDownloadReport(message.report_link)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-teal-500"
              >
                <Download className="h-3.5 w-3.5" /> Download PDF
              </button>
            </div>
          )}
        </div>

        {/* Audio Playback & Mode Info */}
        {!isUser && !isError && (
          <div className="flex items-center gap-2">
            {isTtsSupported() && (
              <button
                type="button"
                onClick={onSpeak}
                className="inline-flex items-center gap-1 rounded-lg border border-line bg-surface px-2.5 py-1 text-[11px] font-semibold text-muted transition-colors hover:border-teal-500 hover:text-teal-600"
              >
                {isSpeaking ? <Square className="h-3 w-3" /> : <Volume2 className="h-3 w-3" />}
                {isSpeaking ? "Stop" : "Read Aloud"}
              </button>
            )}
            {message.mode && (
              <span className="font-mono text-[10px] text-muted">{message.mode.replaceAll("_", " ")}</span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
