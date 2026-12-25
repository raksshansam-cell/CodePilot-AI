import { CheckCircle2, Clock, Cpu, ShieldAlert } from "lucide-react";
import type { TaskDetail } from "../types";

const AGENTS = [
  { id: "supervisor", label: "Supervisor" },
  { id: "repo_analyzer", label: "Repo Analyzer" },
  { id: "planner", label: "Planner" },
  { id: "coder", label: "Coder" },
  { id: "debugger", label: "Debugger" },
  { id: "reviewer", label: "Code Review" },
  { id: "human_gate", label: "Human Gate" },
  { id: "tester", label: "Tester" },
];

export function AgentPipeline({ task }: { task: TaskDetail | null }) {
  if (!task) {
    return (
      <section className="card">
        <div className="card-header">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Cpu size={15} /> Multi-Agent Workflow
          </span>
          <span className="pill">Idle</span>
        </div>
        <div className="pipeline">
          {AGENTS.map((a) => (
            <div key={a.id} className="pipeline-node">
              <strong>{a.label}</strong>
              <span style={{ color: "var(--muted)" }}>standby</span>
            </div>
          ))}
        </div>
      </section>
    );
  }

  const activeIdx = AGENTS.findIndex((a) => a.id === task.current_agent);

  return (
    <section className="card">
      <div className="card-header">
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <Cpu size={15} /> Agent Execution Pipeline
        </span>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="pill">
            Iter {task.iteration_count}/{task.max_iterations}
          </span>
          <span
            className={`pill ${
              task.status === "completed" || task.status === "approved"
                ? "pill-success"
                : task.status === "awaiting_approval"
                ? "pill-warning"
                : task.status === "failed" || task.status === "rejected"
                ? "pill-danger"
                : "pill-accent"
            }`}
          >
            {task.status.replace("_", " ")}
          </span>
        </div>
      </div>

      <div className="pipeline">
        {AGENTS.map((agent, idx) => {
          const isCurrent = task.current_agent === agent.id;
          const isDone =
            task.status === "completed" ||
            (activeIdx > idx && task.status !== "queued");
          return (
            <div
              key={agent.id}
              className={`pipeline-node ${isCurrent ? "active" : isDone ? "done" : ""}`}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong>{agent.label}</strong>
                {isDone && !isCurrent && <CheckCircle2 size={13} color="#10b981" />}
                {isCurrent && task.status === "awaiting_approval" && (
                  <ShieldAlert size={13} color="#f59e0b" />
                )}
                {isCurrent && task.status !== "awaiting_approval" && (
                  <Clock size={13} color="#818cf8" />
                )}
              </div>
              <span style={{ color: "var(--muted)", fontSize: 11 }}>
                {isCurrent ? task.status.replace("_", " ") : isDone ? "done" : "pending"}
              </span>
            </div>
          );
        })}
      </div>
    </section>
  );
}
