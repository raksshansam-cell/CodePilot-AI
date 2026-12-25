import { useState } from "react";
import { Play, Terminal } from "lucide-react";
import type { AgentLogEntry, TaskDetail } from "../types";

export function TestRunnerView({
  task,
  onRunTests,
}: {
  task: TaskDetail;
  onRunTests: (command: string) => Promise<void>;
}) {
  const [cmd, setCmd] = useState(task.test_command || "pytest");
  const [running, setRunning] = useState(false);

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    setRunning(true);
    try {
      await onRunTests(cmd);
    } finally {
      setRunning(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <form onSubmit={handleRun} style={{ display: "flex", gap: 8 }}>
        <input
          className="input"
          value={cmd}
          onChange={(e) => setCmd(e.target.value)}
          placeholder="Allowlisted test command (e.g. pytest)"
        />
        <button type="submit" className="btn btn-primary" disabled={running}>
          <Play size={14} /> {running ? "Running..." : "Run Approved Tests"}
        </button>
      </form>

      {task.test_runs.length === 0 ? (
        <div style={{ color: "var(--muted)" }}>No sandboxed test runs recorded yet.</div>
      ) : (
        task.test_runs.map((run) => (
          <div
            key={run.id}
            style={{
              border: "1px solid var(--border)",
              borderRadius: 8,
              padding: 10,
              background: "var(--bg)",
              display: "flex",
              flexDirection: "column",
              gap: 6,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <code>{run.command}</code>
              <div style={{ display: "flex", gap: 6 }}>
                <span className="pill">sandbox: {run.sandbox_mode}</span>
                <span className={`pill ${run.passed ? "pill-success" : "pill-danger"}`}>
                  {run.passed ? "PASSED" : `FAILED (exit ${run.exit_code ?? "?"})`}
                </span>
              </div>
            </div>
            {run.analysis && <div style={{ fontSize: 13 }}>{run.analysis}</div>}
            {(run.stdout || run.stderr) && (
              <pre className="code-block" style={{ maxHeight: 200 }}>
                {[run.stdout, run.stderr].filter(Boolean).join("\n--- STDERR ---\n")}
              </pre>
            )}
          </div>
        ))
      )}
    </div>
  );
}

export function LiveLogsPanel({ logs }: { logs: AgentLogEntry[] }) {
  return (
    <section className="card" style={{ flex: 1 }}>
      <div className="card-header">
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <Terminal size={15} /> Live Execution Logs
        </span>
        <span className="pill">{logs.length}</span>
      </div>
      <div className="log-stream">
        {logs.length === 0 ? (
          <div style={{ color: "var(--muted)" }}>Waiting for agent activity...</div>
        ) : (
          logs.map((entry) => (
            <div key={entry.id} className="log-row">
              <span
                className={`pill ${
                  entry.level === "error"
                    ? "pill-danger"
                    : entry.level === "warning"
                    ? "pill-warning"
                    : entry.level === "success"
                    ? "pill-success"
                    : "pill-accent"
                }`}
              >
                {entry.agent}
              </span>
              <span>{entry.message}</span>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
