import { useCallback, useEffect, useState } from "react";
import { Activity, Bot, History, RefreshCw, Send } from "lucide-react";
import { api } from "./api";
import { AgentPipeline } from "./components/AgentPipeline";
import { DiffViewer } from "./components/DiffViewer";
import { PlanView, ReviewAndSummaryView } from "./components/PlanAndReview";
import { RepoExplorer } from "./components/RepoExplorer";
import { LiveLogsPanel, TestRunnerView } from "./components/TestAndLogs";
import type {
  AgentLogEntry,
  ProviderName,
  ProviderStatusItem,
  RepoAnalysisResponse,
  TaskDetail,
  WorkspaceInfo,
} from "./types";

type ActiveTab = "plan" | "diff" | "tests" | "summary";

export default function App() {
  const [providers, setProviders] = useState<ProviderStatusItem[]>([]);
  const [selectedProvider, setSelectedProvider] = useState<ProviderName>("groq");
  const [enableFallback, setEnableFallback] = useState(true);

  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState("");
  const [analysis, setAnalysis] = useState<RepoAnalysisResponse | null>(null);
  const [selectedFile, setSelectedFile] = useState<{ path: string; content: string } | null>(null);

  const [prompt, setPrompt] = useState("");
  const [testCommand, setTestCommand] = useState("pytest");
  const [tasks, setTasks] = useState<TaskDetail[]>([]);
  const [activeTask, setActiveTask] = useState<TaskDetail | null>(null);
  const [logs, setLogs] = useState<AgentLogEntry[]>([]);
  const [activeTab, setActiveTab] = useState<ActiveTab>("diff");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [verifying, setVerifying] = useState(false);

  const loadInitial = useCallback(async () => {
    try {
      const [provs, repos, taskList] = await Promise.all([
        api.getProviders(),
        api.listRepos(),
        api.listTasks(),
      ]);
      setProviders(provs);
      setWorkspaces(repos);
      setTasks(taskList);
      if (repos.length > 0 && !selectedWorkspaceId) {
        setSelectedWorkspaceId(repos[0].id);
        const repoAnalysis = await api.analyzeRepo(repos[0].id);
        setAnalysis(repoAnalysis);
      }
      if (taskList.length > 0 && !activeTask) {
        setActiveTask(taskList[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard data");
    }
  }, [activeTask, selectedWorkspaceId]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  // Subscribe to SSE events & refresh active task
  useEffect(() => {
    if (!activeTask) {
      setLogs([]);
      return;
    }
    let cancelled = false;
    const taskId = activeTask.id;

    api.getTaskLogs(taskId).then((initialLogs) => {
      if (!cancelled) setLogs(initialLogs);
    }).catch(() => {});

    const es = new EventSource(`/api/tasks/${taskId}/events`);
    es.addEventListener("log", (ev) => {
      const entry = JSON.parse((ev as MessageEvent).data) as AgentLogEntry;
      setLogs((prev) => (prev.some((l) => l.id === entry.id) ? prev : [...prev, entry]));
    });
    es.addEventListener("status", () => {
      api.getTask(taskId).then((updated) => {
        if (!cancelled) {
          setActiveTask(updated);
          setTasks((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
        }
      }).catch(() => {});
    });

    const interval = window.setInterval(() => {
      if (activeTask.status === "queued" || activeTask.status === "running" || activeTask.status === "testing") {
        api.getTask(taskId).then((updated) => {
          if (!cancelled) setActiveTask(updated);
        }).catch(() => {});
      }
    }, 2000);

    return () => {
      cancelled = true;
      es.close();
      window.clearInterval(interval);
    };
  }, [activeTask?.id, activeTask?.status]);

  const handleSelectWorkspace = async (id: string) => {
    setSelectedWorkspaceId(id);
    setSelectedFile(null);
    try {
      const res = await api.analyzeRepo(id);
      setAnalysis(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to analyze repo");
    }
  };

  const handleAuthorizeRepo = async (path: string, name?: string) => {
    setError("");
    const ws = await api.authorizeRepo(path, name);
    const repos = await api.listRepos();
    setWorkspaces(repos);
    await handleSelectWorkspace(ws.id);
  };

  const handleVerifyProviders = async () => {
    setVerifying(true);
    setError("");
    try {
      const res = await api.verifyProviders();
      setProviders(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Verification failed");
    } finally {
      setVerifying(false);
    }
  };

  const handleSubmitTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedWorkspaceId || !prompt.trim()) return;
    setSubmitting(true);
    setError("");
    try {
      const created = await api.createTask({
        workspace_id: selectedWorkspaceId,
        prompt: prompt.trim(),
        provider: selectedProvider,
        enable_fallback: enableFallback,
        test_command: testCommand.trim() || "pytest",
      });
      setActiveTask(created);
      setTasks((prev) => [created, ...prev]);
      setPrompt("");
      setActiveTab("diff");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Task submission failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <Bot size={22} color="#818cf8" />
          <span>CodePilot AI</span>
          <span className="brand-badge">LangGraph Multi-Agent</span>
        </div>

        <div className="topbar-controls">
          {providers.map((p) => (
            <span
              key={p.provider}
              className={`pill ${
                p.reachable === true
                  ? "pill-success"
                  : p.reachable === false
                  ? "pill-danger"
                  : p.configured
                  ? "pill-accent"
                  : ""
              }`}
              title={p.message}
            >
              {p.provider}: {p.model}
              {p.latency_ms !== null ? ` (${p.latency_ms}ms)` : p.configured ? " (ready)" : " (no key)"}
            </span>
          ))}
          <button
            type="button"
            className="btn"
            onClick={handleVerifyProviders}
            disabled={verifying}
          >
            <Activity size={14} /> {verifying ? "Checking..." : "Verify APIs"}
          </button>
        </div>
      </header>

      {error && (
        <div style={{ padding: "10px 14px 0" }}>
          <div className="error-banner">{error}</div>
        </div>
      )}

      <main className="main-grid">
        <div className="column">
          <RepoExplorer
            workspaces={workspaces}
            selectedWorkspaceId={selectedWorkspaceId}
            onSelectWorkspace={handleSelectWorkspace}
            onAuthorizeRepo={handleAuthorizeRepo}
            onAnalyzeRepo={handleSelectWorkspace}
            analysis={analysis}
            onReadFile={async (filePath) => {
              const file = await api.readRepoFile(selectedWorkspaceId, filePath);
              setSelectedFile(file);
            }}
            selectedFile={selectedFile}
          />

          <section className="card">
            <div className="card-header">
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <History size={15} /> Task History
              </span>
              <button
                type="button"
                className="btn"
                style={{ padding: "3px 8px", fontSize: 12 }}
                onClick={() => api.listTasks().then(setTasks)}
              >
                <RefreshCw size={12} />
              </button>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 280, overflowY: "auto" }}>
              {tasks.length === 0 ? (
                <div style={{ color: "var(--muted)", fontSize: 12 }}>No tasks yet.</div>
              ) : (
                tasks.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    className={`history-item ${activeTask?.id === t.id ? "active" : ""}`}
                    onClick={() => setActiveTask(t)}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11 }}>
                      <span>{t.provider}</span>
                      <span>{t.status}</span>
                    </div>
                    <div style={{ fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {t.prompt}
                    </div>
                  </button>
                ))
              )}
            </div>
          </section>
        </div>

        <div className="column">
          <section className="card">
            <div className="card-header">
              <span>Coding Task Input</span>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <select
                  className="select"
                  style={{ width: "auto", padding: "4px 8px" }}
                  value={selectedProvider}
                  onChange={(e) => setSelectedProvider(e.target.value as ProviderName)}
                >
                  <option value="groq">Groq (openai/gpt-oss-20b)</option>
                  <option value="gemini">Gemini (gemini-3.5-flash-lite)</option>
                </select>
                <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, textTransform: "none" }}>
                  <input
                    type="checkbox"
                    checked={enableFallback}
                    onChange={(e) => setEnableFallback(e.target.checked)}
                  />
                  Fallback
                </label>
              </div>
            </div>
            <form onSubmit={handleSubmitTask} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <textarea
                className="textarea"
                placeholder="Describe a bug to fix, a feature to add, or a refactoring task..."
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                required
              />
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input
                  className="input"
                  style={{ maxWidth: 220 }}
                  value={testCommand}
                  onChange={(e) => setTestCommand(e.target.value)}
                  placeholder="Test command (e.g. pytest)"
                />
                <button type="submit" className="btn btn-primary" disabled={submitting || !selectedWorkspaceId}>
                  <Send size={14} /> {submitting ? "Dispatching..." : "Run Multi-Agent Task"}
                </button>
              </div>
            </form>
          </section>

          <AgentPipeline task={activeTask} />

          <section className="card">
            <div className="tabs">
              <button
                type="button"
                className={`tab ${activeTab === "plan" ? "active" : ""}`}
                onClick={() => setActiveTab("plan")}
              >
                Implementation Plan
              </button>
              <button
                type="button"
                className={`tab ${activeTab === "diff" ? "active" : ""}`}
                onClick={() => setActiveTab("diff")}
              >
                Code Diffs ({activeTask?.patches.length ?? 0})
              </button>
              <button
                type="button"
                className={`tab ${activeTab === "tests" ? "active" : ""}`}
                onClick={() => setActiveTab("tests")}
              >
                Test Results ({activeTask?.test_runs.length ?? 0})
              </button>
              <button
                type="button"
                className={`tab ${activeTab === "summary" ? "active" : ""}`}
                onClick={() => setActiveTab("summary")}
              >
                Review & Summary
              </button>
            </div>

            {!activeTask ? (
              <div style={{ color: "var(--muted)" }}>
                Submit a coding task or select one from Task History to inspect plans, diffs, and logs.
              </div>
            ) : (
              <>
                {activeTask.error_message && (
                  <div className="error-banner">{activeTask.error_message}</div>
                )}
                {activeTab === "plan" && <PlanView task={activeTask} />}
                {activeTab === "diff" && (
                  <DiffViewer
                    task={activeTask}
                    onApprove={async (note, runTests, cmd) => {
                      const updated = await api.approveTask(activeTask.id, {
                        note,
                        run_tests_after_apply: runTests,
                        test_command: cmd,
                      });
                      setActiveTask(updated);
                      setTasks((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
                    }}
                    onReject={async (reason) => {
                      const updated = await api.rejectTask(activeTask.id, reason);
                      setActiveTask(updated);
                      setTasks((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
                    }}
                  />
                )}
                {activeTab === "tests" && (
                  <TestRunnerView
                    task={activeTask}
                    onRunTests={async (cmd) => {
                      await api.runTests(activeTask.id, cmd);
                      const updated = await api.getTask(activeTask.id);
                      setActiveTask(updated);
                      setTasks((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
                    }}
                  />
                )}
                {activeTab === "summary" && <ReviewAndSummaryView task={activeTask} />}
              </>
            )}
          </section>
        </div>

        <div className="column right-column">
          <LiveLogsPanel logs={logs} />
        </div>
      </main>
    </div>
  );
}
