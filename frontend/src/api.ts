import type {
  AgentLogEntry,
  ProviderName,
  ProviderStatusItem,
  RepoAnalysisResponse,
  TaskDetail,
  TestRunReport,
  WorkspaceInfo,
} from "./types";

const BASE = "/api";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getProviders: () => request<ProviderStatusItem[]>("/providers"),
  verifyProviders: (provider?: ProviderName) =>
    request<ProviderStatusItem[]>("/providers/verify", {
      method: "POST",
      body: JSON.stringify(provider ? { provider } : {}),
    }),

  listRepos: () => request<WorkspaceInfo[]>("/repos"),
  authorizeRepo: (path: string, name?: string) =>
    request<WorkspaceInfo>("/repos/authorize", {
      method: "POST",
      body: JSON.stringify({ path, name: name || null }),
    }),
  analyzeRepo: (workspaceId: string) =>
    request<RepoAnalysisResponse>(`/repos/${workspaceId}/analyze`, { method: "POST" }),
  readRepoFile: (workspaceId: string, filePath: string) =>
    request<{ path: string; content: string }>(
      `/repos/${workspaceId}/file?path=${encodeURIComponent(filePath)}`
    ),

  listTasks: () => request<TaskDetail[]>("/tasks"),
  createTask: (payload: {
    workspace_id: string;
    prompt: string;
    provider: ProviderName;
    model?: string;
    enable_fallback: boolean;
    test_command: string;
  }) =>
    request<TaskDetail>("/tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getTask: (taskId: string) => request<TaskDetail>(`/tasks/${taskId}`),
  getTaskLogs: (taskId: string, afterId = 0) =>
    request<AgentLogEntry[]>(`/tasks/${taskId}/logs?after_id=${afterId}`),

  approveTask: (
    taskId: string,
    payload: { note: string; run_tests_after_apply: boolean; test_command?: string }
  ) =>
    request<TaskDetail>(`/tasks/${taskId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rejectTask: (taskId: string, reason: string) =>
    request<TaskDetail>(`/tasks/${taskId}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  runTests: (taskId: string, command: string) =>
    request<TestRunReport>(`/tasks/${taskId}/tests/run`, {
      method: "POST",
      body: JSON.stringify({ command, approved: true }),
    }),
};
