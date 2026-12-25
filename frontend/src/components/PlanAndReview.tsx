import Markdown from "react-markdown";
import type { TaskDetail } from "../types";

export function PlanView({ task }: { task: TaskDetail }) {
  if (!task.plan) {
    return <div style={{ color: "var(--muted)" }}>Implementation plan not generated yet.</div>;
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div>{task.plan.summary}</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {task.plan.steps.map((step) => (
          <div
            key={step.step_number}
            style={{
              padding: 10,
              borderRadius: 8,
              border: "1px solid var(--border)",
              background: "var(--bg)",
            }}
          >
            <strong>
              {step.step_number}. {step.title}
            </strong>
            <div style={{ fontSize: 13, color: "var(--muted)", marginTop: 4 }}>
              {step.description}
            </div>
            {step.target_files.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 6 }}>
                {step.target_files.map((f) => (
                  <span key={f} className="pill">
                    {f}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
      {task.plan.risks.length > 0 && (
        <div style={{ fontSize: 12, color: "var(--muted)" }}>
          <strong>Risks:</strong> {task.plan.risks.join(" | ")}
        </div>
      )}
    </div>
  );
}

export function ReviewAndSummaryView({ task }: { task: TaskDetail }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {task.review && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <strong>Code Review Agent</strong>
            <span className={`pill ${task.review.approved ? "pill-success" : "pill-warning"}`}>
              {task.review.approved ? "Approved" : "Needs Revision"}
            </span>
          </div>
          <div>{task.review.summary}</div>
          {task.review.findings.map((f, i) => (
            <div key={i} className="pill" style={{ justifyContent: "flex-start" }}>
              <strong>[{f.severity}]</strong> {f.file_path}: {f.message}
            </div>
          ))}
        </div>
      )}

      {task.summary_markdown && (
        <div
          style={{
            borderTop: "1px solid var(--border)",
            paddingTop: 10,
          }}
        >
          <strong>Summary</strong>
          <div style={{ marginTop: 6 }}>
            {/* react-markdown escapes raw HTML by default for XSS safety */}
            <Markdown>{task.summary_markdown}</Markdown>
          </div>
        </div>
      )}

      {task.commit_message && (
        <div>
          <strong>Suggested Commit Message (never auto-committed):</strong>
          <pre className="code-block" style={{ marginTop: 6 }}>
            {task.commit_message}
          </pre>
        </div>
      )}
    </div>
  );
}
