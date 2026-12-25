import { useState } from "react";
import { FolderGit2, FileCode, Folder, FolderOpen, Plus, Search } from "lucide-react";
import type { FileTreeNode, RepoAnalysisResponse, WorkspaceInfo } from "../types";

interface Props {
  workspaces: WorkspaceInfo[];
  selectedWorkspaceId: string;
  onSelectWorkspace: (id: string) => void;
  onAuthorizeRepo: (path: string, name?: string) => Promise<void>;
  onAnalyzeRepo: (id: string) => Promise<void>;
  analysis: RepoAnalysisResponse | null;
  onReadFile: (path: string) => Promise<void>;
  selectedFile: { path: string; content: string } | null;
}

function TreeBranch({
  nodes,
  onReadFile,
}: {
  nodes: FileTreeNode[];
  onReadFile: (path: string) => void;
}) {
  const [openDirs, setOpenDirs] = useState<Record<string, boolean>>({});

  return (
    <ul className="tree-list">
      {nodes.map((node) => {
        if (node.kind === "directory") {
          const isOpen = openDirs[node.path] ?? true;
          return (
            <li key={node.path}>
              <button
                type="button"
                className="tree-item-btn"
                onClick={() => setOpenDirs((prev) => ({ ...prev, [node.path]: !isOpen }))}
              >
                {isOpen ? <FolderOpen size={14} color="#94a3b8" /> : <Folder size={14} color="#94a3b8" />}
                <span>{node.name}</span>
              </button>
              {isOpen && node.children.length > 0 && (
                <TreeBranch nodes={node.children} onReadFile={onReadFile} />
              )}
            </li>
          );
        }
        return (
          <li key={node.path}>
            <button
              type="button"
              className="tree-item-btn"
              onClick={() => onReadFile(node.path)}
            >
              <FileCode size={14} color="#818cf8" />
              <span>{node.name}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function RepoExplorer({
  workspaces,
  selectedWorkspaceId,
  onSelectWorkspace,
  onAuthorizeRepo,
  onAnalyzeRepo,
  analysis,
  onReadFile,
  selectedFile,
}: Props) {
  const [showAdd, setShowAdd] = useState(false);
  const [repoPath, setRepoPath] = useState("");
  const [repoName, setRepoName] = useState("");
  const [busy, setBusy] = useState(false);

  const handleAuthorize = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!repoPath.trim()) return;
    setBusy(true);
    try {
      await onAuthorizeRepo(repoPath.trim(), repoName.trim() || undefined);
      setRepoPath("");
      setRepoName("");
      setShowAdd(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card">
      <div className="card-header">
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <FolderGit2 size={15} /> Repository Explorer
        </span>
        <button
          type="button"
          className="btn"
          style={{ padding: "3px 8px", fontSize: 12 }}
          onClick={() => setShowAdd((s) => !s)}
        >
          <Plus size={13} /> Authorize
        </button>
      </div>

      {showAdd && (
        <form onSubmit={handleAuthorize} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <input
            className="input"
            placeholder="Absolute local repo path"
            value={repoPath}
            onChange={(e) => setRepoPath(e.target.value)}
            required
          />
          <input
            className="input"
            placeholder="Display name (optional)"
            value={repoName}
            onChange={(e) => setRepoName(e.target.value)}
          />
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? "Authorizing..." : "Save Authorized Workspace"}
          </button>
        </form>
      )}

      <div style={{ display: "flex", gap: 6 }}>
        <select
          className="select"
          value={selectedWorkspaceId}
          onChange={(e) => onSelectWorkspace(e.target.value)}
        >
          {workspaces.map((ws) => (
            <option key={ws.id} value={ws.id}>
              {ws.name}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="btn"
          disabled={!selectedWorkspaceId}
          onClick={() => onAnalyzeRepo(selectedWorkspaceId)}
          title="Analyze repository structure"
        >
          <Search size={14} />
        </button>
      </div>

      {analysis && (
        <div style={{ fontSize: 12, color: "var(--muted)" }}>
          <div>{analysis.summary}</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 6 }}>
            {Object.entries(analysis.languages).map(([lang, count]) => (
              <span key={lang} className="pill">
                {lang}: {count}
              </span>
            ))}
          </div>
          <div style={{ marginTop: 8 }}>
            <ul className="tree-list tree-root">
              <TreeBranch nodes={analysis.tree} onReadFile={onReadFile} />
            </ul>
          </div>
        </div>
      )}

      {selectedFile && (
        <div>
          <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 4 }}>
            Preview: <code>{selectedFile.path}</code>
          </div>
          <pre className="code-block" style={{ maxHeight: 180 }}>
            {selectedFile.content}
          </pre>
        </div>
      )}
    </section>
  );
}
