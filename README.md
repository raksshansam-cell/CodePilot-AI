# CodePilot AI

An autonomous multi-agent coding assistant and developer dashboard built with **LangGraph**, **FastAPI**, **Pydantic**, **SQLite**, and **React + TypeScript**.

> **Architectural Attribution:** CodePilot AI is an independent implementation inspired by the agentic engineering patterns in [Open SWE](https://github.com/langchain-ai/open-swe) and [LangGraph](https://github.com/langchain-ai/langgraph). No restricted vendored code or proprietary SDKs are copied.

---

## Multi-Agent Architecture

CodePilot AI coordinates seven specialized agents over a shared, bounded-iteration LangGraph state machine with SQLite persistence and a mandatory human approval checkpoint:

```mermaid
flowchart LR
    S[Supervisor Agent] --> RA[Repository Analyzer]
    RA --> S
    S --> P[Planning Agent]
    P --> S
    S --> C[Coding Agent]
    S --> D[Debugging Agent]
    C --> S
    D --> S
    S --> CR[Code Review Agent]
    CR -->|Revision if critical| S
    S --> HG[Human Approval Gate]
    HG -->|Approved| T[Testing Agent in Docker Sandbox]
```

1. **Supervisor Agent** (`backend/agents/graph.py`): Coordinates workflow routing, enforces `max_iterations`, and delegates between coding and debugging paths.
2. **Repository Analyzer Agent** (`backend/agents/tools.py`, `backend/agents/graph.py`): Inspects authorized repository structure, dependency manifests, source snippets, and prior workspace memory.
3. **Planning Agent**: Generates a structured `ImplementationPlan` with target files, steps, and risks.
4. **Coding Agent**: Produces feature/refactoring modifications and Git-style unified diffs.
5. **Debugging Agent**: Diagnoses root causes for bugfix requests and proposes targeted patches.
6. **Code Review Agent**: Evaluates proposed diffs for correctness, edge cases, and security before human review.
7. **Testing Agent**: Runs explicitly approved, allowlisted test commands inside a restricted Docker sandbox and analyzes stdout/stderr.

---

## Core Features

- **Authorized Local Workspaces**: Explicitly authorize local repositories (`demo_repo/` is pre-registered on startup for immediate exploration).
- **AI Model Integration**:
  - **Groq**: `openai/gpt-oss-20b`
  - **Gemini**: `gemini-3.5-flash-lite`
  - Automatic provider fallback, API connectivity verification (`POST /api/providers/verify`), and response normalization for both plain string and structured content blocks.
- **Human-in-the-Loop Approval**: Inspect implementation plans, review findings, and Git-style unified diffs before approving or rejecting changes.
- **Sandboxed Test Execution**: Run allowlisted test commands (`pytest`, `python -m pytest`, `python -m unittest`, `uv run pytest`, `npm test`) in a hardened Docker container on a temporary copy of the workspace.
- **Live Dashboard**: React + Vite developer UI with repository explorer, model selector, agent pipeline visualization, diff viewer, test runner, task history, and live SSE execution logs.

---

## Execution Safety & Security Boundaries

- **Workspace Isolation** (`backend/security/workspace.py`): All file reads and patch writes are strictly validated against the authorized workspace root. Blocks `..` traversal, absolute paths, null bytes, `.git` internals, `.env` files, and symlink escapes.
- **No Unapproved Writes**: Proposed changes are stored as `PatchArtifact` records and never written to disk until explicitly approved by the user.
- **Restricted Docker Sandbox** (`backend/security/sandbox.py`):
  - Copies the project to an isolated temporary directory (excluding `.git` and `.env`).
  - Executes with `--network=none`, `--read-only`, `--tmpfs /tmp:rw,noexec,nosuid,size=128m`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--pids-limit=64`, non-root user `65534:65534`, and memory/CPU/timeout limits.
  - Rejects shell metacharacters (`;`, `&&`, `|`, `` ` ``, `$()`) and non-allowlisted binaries.
  - **Never** executes arbitrary model-generated shell commands on the host.
- **No Destructive Git Actions**: CodePilot AI generates commit-message suggestions only; it never automatically commits, pushes, or deletes repositories.

---

## Setup & Startup

### Prerequisites

- Python `>= 3.11` and [`uv`](https://docs.astral.sh/uv/)
- Node.js `>= 20` and `npm`
- Docker Desktop / Docker Engine (required for live sandboxed test execution)

### 1. Configure Environment

```bash
cp .env.example .env
# Edit .env and add your own GROQ_API_KEY and/or GEMINI_API_KEY
```

### 2. Install Dependencies & Build Sandbox Image

```bash
# Backend (using uv)
uv sync

# Build the restricted Docker sandbox image (preinstalls pytest for --network=none runs)
docker build -f docker/sandbox.Dockerfile -t codepilot-sandbox:py312 .

# Frontend
cd frontend
npm install
cd ..
```

### 3. Run the Application

In two terminals (or build the frontend and serve from FastAPI):

```bash
# Terminal 1: FastAPI Backend
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: React Frontend (Vite Dev Server)
cd frontend
npm run dev
```

Open `http://localhost:5173` in your browser.

---

## Testing & Verification

### Automated Deterministic Tests (Mocked Providers & Sandbox)

```bash
# Backend unit & integration tests
uv run pytest -v

# Backend linter
uv run ruff check backend tests

# Frontend TypeScript check & production build
cd frontend
npm run build
```

### Live Checks Requiring External Credentials / Services

- **Live Groq / Gemini Connectivity**: Requires valid `GROQ_API_KEY` and/or `GEMINI_API_KEY` in `.env`, verifiable via `POST /api/providers/verify` or the **Verify APIs** button in the UI.
- **Live Docker Sandbox Execution**: Requires a running Docker daemon and the built sandbox image (`codepilot-sandbox:py312` from `docker/sandbox.Dockerfile`).

---

## Known Limitations

- **Docker Daemon Dependency**: If Docker Desktop/Engine is not running, the Testing Agent reports `sandbox_mode: "unavailable"` rather than falling back to unsandboxed host execution.
- **Windows Non-Admin Symlinks**: On Windows hosts without Developer Mode or elevated privileges, creating symlinks in `test_resolve_safe_path_blocks_symlink_escape` is skipped by `pytest`.
- **Single-Node In-Memory Checkpointer**: LangGraph `MemorySaver` holds active graph checkpoints in process memory while task metadata, patches, logs, and test runs persist in SQLite (`data/codepilot.db`).
