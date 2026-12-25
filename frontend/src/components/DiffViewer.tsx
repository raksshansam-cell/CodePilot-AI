import { useState } from "react";
import { Check, FileDiff, X } from "lucide-react";
import type { TaskDetail } from "../types";

interface Props {
  task: TaskDetail;
  onApprove: (note: string, runTests: boolean, testCmd: string) => Promise<void>;
  onReject: (reason: string) => Promise<void>;
}

export function DiffViewer({ task, onApprove, onReject }: Props) {
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [note, setNote] = useState("");
  const [runTests, setRunTests] = useState(true);
  const [testCmd, setTestCmd] = useState(task.test_command || "pytest");
  const [busy, setBusy] = useState(false);

  const patches = task.patches;
  const activePatch = patches[selectedIdx] ?? patches[0];
  const canDecide = task.status === "awaiting_approval";

  const handleApprove = async () => {
    setBusy(true);
    try {
      await onApprove(note, runTests, testCmd);
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    setBusy(true);
    try {
      await onReject(note || "Rejected by reviewer in dashboard.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {patches.length === 0 ? (
        <div style={{ color: "var(--muted)" }}>No code patches proposed for this task yet.</div>
      ) : (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {patches.map((p, idx) => (
              <button
                key={p.id}
                type="button"
                className={`tab ${idx === selectedIdx ? "active" : ""}`}
                onClick={() => setSelectedIdx(idx)}
              >
                <FileDiff size={13} style={{ marginRight: 5, verticalAlign: "middle" }} />
                {p.file_path} ({p.status})
              </button>
            ))}
          </div>

          {activePatch && (
            <div>
              {activePatch.rationale && (
                <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 6 }}>
                  <strong>Rationale:</strong> {activePatch.rationale}
                </div>
              )}
              <div className="diff-view">
                {(activePatch.unified_diff || "(no diff lines)").split("\n").map((line, i) => {
                  const cls = line.startsWith("+") && !line.startsWith("+++")
                    ? "diff-add"
                    : line.startsWith("-") && !line.startsWith("---")
                    ? "diff-del"
                    : line.startsWith("@@")
                    ? "diff-hunk"
                    : "";
                  return (
                    <span key={i} className={`diff-line ${cls}`}>
                      {line || " "}
                    </span>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}

      {canDecide && (
        <div
          style={{
            borderTop: "1px solid var(--border)",
            paddingTop: 12,
            display: "flex",
            flexDirection: "column",
            gap: 8,
          }}
        >
          <input
            className="input"
            placeholder="Optional approval note or rejection reason..."
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
            <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={runTests}
                onChange={(e) => setRunTests(e.target.checked)}
              />
              Run approved tests in Docker sandbox after applying
            </label>
            {runTests && (
              <input
                className="input"
                style={{ width: 180 }}
                value={testCmd}
                onChange={(e) => setTestCmd(e.target.value)}
              />
            )}
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              className="btn btn-success"
              disabled={busy}
              onClick={handleApprove}
            >
              <Check size={15} /> Approve & Apply Changes
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={busy}
              onClick={handleReject}
            >
              <X size={15} /> Reject Changes
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
