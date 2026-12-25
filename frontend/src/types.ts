export type ProviderName = "groq" | "gemini";

export type TaskStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "approved"
  | "rejected"
  | "testing"
  | "completed"
  | "failed";

export interface WorkspaceInfo {
  id: string;
  name: string;
  root_path: string;
  authorized_at: string;
}

export interface FileTreeNode {
  name: string;
  path: string;
  kind: "file" | "directory";
  size?: number | null;
  children: FileTreeNode[];
}

export interface RepoAnalysisResponse {
  workspace_id: string;
  root_path: string;
  file_count: number;
  languages: Record<string, number>;
  dependency_files: string[];
  summary: string;
  tree: FileTreeNode[];
}

export interface PlanStep {
  step_number: number;
  title: string;
  description: string;
  target_files: string[];
}

export interface ImplementationPlan {
  summary: string;
  steps: PlanStep[];
  risks: string[];
  suggested_test_command: string;
}

export interface ReviewFinding {
  severity: "info" | "warning" | "critical";
  file_path: string;
  message: string;
}

export interface CodeReviewOutput {
  approved: boolean;
  summary: string;
  findings: ReviewFinding[];
  security_notes: string[];
}

export interface PatchArtifact {
  id: string;
  task_id: string;
  file_path: string;
  action: "modify" | "create" | "delete";
  rationale: string;
  original_content: string;
  new_content: string;
  unified_diff: string;
  status: "pending" | "approved" | "rejected" | "applied";
}

export interface AgentLogEntry {
  id: number;
  task_id: string;
  agent: string;
  level: "info" | "warning" | "error" | "success";
  message: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface TestRunReport {
  id: string;
  task_id: string;
  command: string;
  sandbox_mode: "docker" | "unavailable" | "rejected";
  passed: boolean;
  exit_code: number | null;
  stdout: string;
  stderr: string;
  analysis: string;
  duration_ms: number;
  created_at: string;
}

export interface TaskDetail {
  id: string;
  workspace_id: string;
  prompt: string;
  provider: string;
  model: string;
  enable_fallback: boolean;
  status: TaskStatus;
  current_agent: string;
  iteration_count: number;
  max_iterations: number;
  repo_summary: string;
  plan: ImplementationPlan | null;
  review: CodeReviewOutput | null;
  summary_markdown: string;
  commit_message: string;
  error_message: string;
  test_command: string;
  patches: PatchArtifact[];
  test_runs: TestRunReport[];
  created_at: string;
  updated_at: string;
}

export interface ProviderStatusItem {
  provider: ProviderName;
  model: string;
  configured: boolean;
  reachable: boolean | null;
  latency_ms: number | null;
  message: string;
}
