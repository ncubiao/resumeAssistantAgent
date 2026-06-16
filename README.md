# resumeAssistantAgent

> **Language / 语言**：**English** · [中文](README.zh-CN.md)

Resume Assistant — a production-grade AI Agent project for **resume parsing, JD matching, and resume optimization**. Built with **LangGraph + FastAPI + Streamlit**.

> A complete learning/hobby project with a full-stack architecture.  
> Default LLM: **Alibaba Cloud DashScope (Qwen)** via OpenAI-compatible API.  
> Also supports **OpenAI** and **DeepSeek**. Multi-modal image parsing available via `qwen3-vl-plus`.

---

## 🏗️ Architecture Overview

```
                          ┌──────────────────────────────────────┐
                          │  Streamlit Frontend (6 pages)         │
                          │  ├── 简历解析 / Resume Parsing          │
                          │  ├── 岗位匹配 / JD Matching             │
                          │  ├── 简历优化 / Optimization            │
                          │  ├── 候选人对比 / Candidate Compare     │
                          │  ├── 智能助手 / AI Chat (Agent)         │
                          │  └── Agent编排 / Agent Orchestration   │
                          └──────────────────┬───────────────────┘
                                             │ HTTP JSON API
                          ┌──────────────────▼───────────────────┐
                          │  FastAPI Backend (Python 3.11)          │
                          │  ┌─── /api/v1/resumes  (upload/CRUD)   │
                          │  ├─── /api/v1/matches  (JD matching)   │
                          │  ├─── /api/v1/optimize (suggestions)   │
                          │  ├─── /api/v1/chat     (conversations) │
                          │  ├─── /api/v1/agent    (orchestration) │
                          │  ├─── /health, /metrics, / (root)      │
                          │  └─── /api/v1/llm/{health,test}        │
                          └────┬──────────────────┬───────────────┘
                               │ Storage          │ AI & Agent
                               │                  │
                    ┌──────────▼──────────┐   ┌──▼─────────────────────────┐
                    │  SQLite (default)    │   │  LLM Client                 │
                    │  (swappable to       │   │  ├── text chat              │
                    │   PostgreSQL)         │   │  ├── JSON extraction        │
                    │  └── conversation     │   │  └── vision (image→text)    │
                    │       + memory         │   │                              │
                    └───────────────────────┘   └──────┬──────────────────────┘
                                                         │ LangGraph Agent
                                                ┌────────▼─────────┐
                                                │  LangGraph        │
                                                │  ├── Parser Node  │
                                                │  ├── Analyzer     │
                                                │  ├── Matcher Node │
                                                │  ├── Optimizer    │
                                                │  └── Chat Agent   │
                                                │                   │
                                                │  FAISS Vector Store │
                                                │  (embeddings cache) │
                                                └────────────────────┘
```

---

## ✨ Features

### Resume Parsing
- **Multi-format upload** — PDF, DOCX, TXT, PNG, JPG, GIF, WebP (up to 20 MB)
- **LLM vision** — Images are parsed via `qwen3-vl-plus` vision model instead of OCR
- **Structured extraction** — name, email, phone, education, skills, work history, projects
- **Heuristic fallback** — Graceful keyword-based parsing when LLM is unavailable
- **CRUD persistence** — Uploaded resumes stored in SQLite (PostgreSQL-supported)

### JD Matching
- **Single resume → JD match** — `POST /api/v1/matches/single`
- **Bulk matching** — Multi-resume ranking against a single JD
- **Structured score** — overall score, strengths, gaps, reasoning

### Resume Optimization
- **Suggestion generation** — Per-section improvement suggestions
- **Paragraph rewriting** — AI-assisted resume section rewrite
- **Optional JD context** — Optimize targeting a specific job description

### AI Assistant (Agent Chat)
- **LangGraph-powered chat agent** — Automatic tool selection
- **4 registered tools** — parse_resume_text, summarize_resume, match_resume_to_jd, generate_optimize_suggestions
- **Conversation persistence** — Multi-turn chat history stored in database
- **Long-term memory** — Per-user memory for preferences and patterns
- **Native tool-calling + prompt-based fallback** — Resilient to LLM provider variations

### Infrastructure
- **Prometheus metrics** — `/metrics` endpoint
- **Deep health checks** — `/health/deep` (database + LLM reachability)
- **Structured logging** — JSON-formatted logs with correlation IDs
- **API key auth** — Optional, disabled by default (`AUTH_ENABLED=false`)
- **Rate limiting** — Optional per-minute request limits
- **CORS configuration** — Configurable allowed origins

---

## 🧰 Tech Stack

### Backend
| Layer | Components |
|-------|-----------|
| Framework | **Python 3.11** + **FastAPI** 0.110 |
| Validation | **Pydantic v2** (explicit schemas for all tools & endpoints) |
| Database | **SQLite** (default) / **PostgreSQL** (via `DATABASE_URL`) |
| Configuration | `pydantic-settings` + `.env` file |
| Async HTTP | `httpx` for LLM calls |
| Logging | `structlog` (falls back to stdlib `logging`) |

### AI / Agent
| Component | Details |
|-----------|---------|
| Orchestration | **LangGraph** (state graph with nodes: Parser, Analyzer, Matcher, Optimizer, Chat) |
| LLM Abstraction | **Custom `llm_client`** — unified text/vision/JSON calls, with fallbacks |
| Tool Registry | 4 typed tools with explicit Pydantic v2 argument schemas |
| Vector Store | **FAISS** (local file-based, configurable path & dimension) |
| Embeddings | Configurable provider/model, decoupled from the chat LLM |

### LLM Support (OpenAI-Compatible)
| Provider | Models Tested | Notes |
|----------|--------------|-------|
| **DashScope** (Alibaba Cloud) | `qwen3-vl-plus`, `qwen-plus`, `qwen-turbo`, `qwen-max` | Default. `qwen3-vl-plus` supports vision for image parsing. |
| **OpenAI** | `gpt-4o-mini`, `gpt-4o` | Standard OpenAI API |
| **DeepSeek** | `deepseek-chat` | Good reasoning quality, low cost |

### Frontend
| Area | Components |
|------|-----------|
| UI Framework | **Streamlit** (multi-page) |
| Pages | 6 dedicated pages (parsing, matching, optimization, comparison, chat, orchestration) |
| Backend Communication | `requests` + typed API client module |

### DevOps
- **Docker** — `Dockerfile`s for backend & frontend
- **Docker Compose** — Full-stack one-command deployment
- **pytest** — 15+ test files, covers parsing, API, agents, security, vector store, etc.
- **GitHub Actions** — CI workflow included

---

## 🚀 Getting Started

### Prerequisites
- Python **3.11**
- An API key from one of: DashScope, OpenAI, or DeepSeek (for AI features — basic parsing works without!)

### Method 1: Local Development (Recommended)

```bash
# 1) Backend setup
cd backend
python -m venv venv
# Windows:  venv\Scripts\activate
# macOS/Linux: source venv/bin/activate
pip install -r requirements.txt

# 2) Configure environment variables
cp ../.env.example ../.env
#
# Edit ../.env — the essential setting is LLM_API_KEY:
#   LLM_PROVIDER=dashscope
#   LLM_API_KEY=sk-xxxxxxxxxxxxxxxx
#   LLM_MODEL=qwen3-vl-plus
#   LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
#
# Other important settings (defaults are fine for local dev):
#   DATABASE_URL=sqlite:///./resume_agent.db
#   VECTOR_INDEX_PATH=./data/vector_index/faiss_index.bin
#   AUTH_ENABLED=false
#   RATE_LIMIT_ENABLED=false

# 3) Start the backend (http://localhost:8000)
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
#
# Swagger/OpenAPI UI:     http://localhost:8000/docs
# Health check:            http://localhost:8000/health
# LLM health check:        http://localhost:8000/api/v1/llm/health
# Prometheus metrics:      http://localhost:8000/metrics

# 4) In another terminal — start the frontend
cd frontend
pip install -r requirements.txt
streamlit run app.py
# Open http://localhost:8501
```

### Method 2: Docker Compose

```bash
cp .env.example .env
# Edit .env and set LLM_API_KEY
docker-compose up --build
#
# Frontend: http://localhost:8501
# Backend API + Swagger: http://localhost:8000/docs
```

---

## 🔑 Configuration Reference

All settings are managed via `.env` file (loaded by Pydantic Settings).

### Core Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `APP_ENV` | `dev` | Environment tag (`dev`, `staging`, `prod`) |
| `APP_NAME` | `resumeAssistantAgent` | Service name used in logs |
| `DEBUG` | `true` | Debug mode (extra logging, auto-reload) |
| `BACKEND_HOST` | `0.0.0.0` | Bind address |
| `BACKEND_PORT` | `8000` | Bind port |

### LLM Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `LLM_PROVIDER` | `dashscope` | One of: `dashscope`, `openai`, `deepseek` |
| `LLM_API_KEY` | *(required)* | Your API key |
| `LLM_MODEL` | `qwen3-vl-plus` | Model ID to use for text & vision tasks |
| `LLM_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | OpenAI-compatible API endpoint |
| `LLM_TEMPERATURE` | `0.2` | Sampling temperature (0 = deterministic) |
| `LLM_MAX_TOKENS` | `2048` | Max output tokens |

### Database & Vector Store

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite:///./resume_agent.db` | SQLite / PostgreSQL connection string |
| `VECTOR_INDEX_PATH` | `./data/vector_index/faiss_index.bin` | FAISS index file path |
| `VECTOR_DIM` | `1536` | Embedding vector dimension |

### File Uploads

| Variable | Default | Description |
|----------|---------|-------------|
| `UPLOAD_DIR` | `./data/uploads` | Where uploaded files are stored |
| `MAX_FILE_SIZE_MB` | `20` | Max individual upload size |

### Security (Optional, Disabled by Default)

| Variable | Default | Description |
|----------|---------|-------------|
| `AUTH_ENABLED` | `false` | Require API key on all endpoints |
| `API_KEYS` | *(empty)* | Comma-separated list of valid API keys |
| `RATE_LIMIT_ENABLED` | `false` | Enable per-minute rate limiting |
| `RATE_LIMIT_PER_MINUTE` | `120` | Requests per minute per user |
| `CORS_ALLOW_ORIGINS` | `http://localhost:8501,...` | Allowed CORS origins |

### Logging

| Variable | Default | Description |
|----------|---------|-------------|
| `LOG_LEVEL` | `INFO` | One of: `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `LOG_FORMAT` | `json` | `json` or `text` |

---

## 🌐 API Reference

### Resumes (`/api/v1/resumes`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/upload` | Upload a resume file (PDF/DOCX/TXT/image) → auto-parse |
| POST | `/parse-text` | Parse a plain-text resume |
| GET | `/` | List all stored resumes |
| GET | `/{resume_id}` | Get detailed parsed resume data |
| PUT | `/{resume_id}` | Update a resume's structured fields |
| DELETE | `/{resume_id}` | Delete a resume |

### Matching (`/api/v1/matches`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/single` | Match one resume against one JD → score + strengths + gaps |
| POST | `/bulk` | Match multiple resumes against one JD → ranked results |

### Optimization (`/api/v1/optimize`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/suggestions` | Generate structured optimization suggestions for a resume |
| POST | `/rewrite` | AI-rewrite a specific resume section |

### Chat / Agent (`/api/v1/chat`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/` | Send a chat message; the agent decides whether to call tools |
| GET | `/conversations` | List all conversations |
| GET | `/conversations/{id}` | Conversation detail + message history |
| DELETE | `/conversations/{id}` | Delete a conversation |
| GET | `/memories` | Long-term memory entries for a user |

### Agent (`/api/v1/agent`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/run` | Execute a LangGraph workflow with explicit node configuration |

### LLM Diagnostics

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/llm/health` | LLM configuration status (provider, API key presence, reachability) |
| POST | `/api/v1/llm/test` | Send a test prompt, get the raw LLM response |
| GET | `/health` | Basic service health |
| GET | `/health/deep` | Deep health check (database + LLM reachability) |
| GET | `/metrics` | Prometheus metrics endpoint |

### Quick cURL Examples

```bash
# Check LLM configuration status
curl -s http://localhost:8000/api/v1/llm/health | python -m json.tool

# Test LLM directly
curl -s -X POST http://localhost:8000/api/v1/llm/test \
     -H "Content-Type: application/json" \
     -d '{"prompt":"Introduce yourself in one sentence"}'

# Parse a resume from text
curl -s -X POST http://localhost:8000/api/v1/resumes/parse-text \
     -H "Content-Type: application/json" \
     -d '{"text":"John Doe, jd@x.com, 5 years Python backend, FastAPI, PostgreSQL, Docker."}' \
     | python -m json.tool

# Match a resume to a JD
curl -s -X POST http://localhost:8000/api/v1/matches/single \
     -H "Content-Type: application/json" \
     -d '{
           "resume_text": "John Doe, 5 years Python backend, FastAPI, PostgreSQL, Docker.",
           "jd_text": "We are looking for a Senior Python Engineer with 4+ years of experience. Requirements: FastAPI, PostgreSQL, Docker, cloud experience."
         }' | python -m json.tool
```

---

## 📂 Project Structure

```
resumeAssistantAgent/
├── backend/                          # FastAPI backend
│   ├── app/
│   │   ├── main.py                   # App entry point — routes + health + metrics
│   │   ├── api/                      # REST route modules
│   │   │   ├── resume.py             #  /api/v1/resumes (upload, CRUD, parse-text)
│   │   │   ├── match.py              #  /api/v1/matches (single, bulk)
│   │   │   ├── optimize.py           #  /api/v1/optimize (suggestions, rewrite)
│   │   │   ├── chat.py               #  /api/v1/chat (agent chat + conv history)
│   │   │   └── agent.py              #  /api/v1/agent (LangGraph workflow runner)
│   │   ├── agents/                   # AI agent core
│   │   │   ├── chat_agent.py         #  Chat agent w/ tool-calling + fallback
│   │   │   ├── graph.py              #  LangGraph state graph definition
│   │   │   ├── nodes/                #  Agent node implementations
│   │   │   │   ├── parser_agent.py   #   Resume → structured JSON parser
│   │   │   │   ├── analyzer_agent.py #   Deep analysis
│   │   │   │   ├── matcher_agent.py  #   Resume vs JD scoring
│   │   │   │   └── optimizer_agent.py#   Optimization suggestions
│   │   │   ├── prompts/              #  Prompt templates (.txt)
│   │   │   └── tools/                #  Tool registry + function modules
│   │   │       ├── __init__.py       #   get_all_tools(), invoke_tool(), Pydantic schemas
│   │   │       ├── resume_tools.py   #   parse_resume_text, summarize_resume
│   │   │       ├── match_tools.py    #   match_resume_to_jd
│   │   │       └── optimize_tools.py #   generate_optimize_suggestions
│   │   ├── services/                 # Business logic layer
│   │   │   ├── resume_parser.py      #   File extraction (PDF/DOCX/TXT/image → text)
│   │   │   ├── resume_repository.py  #   Resume CRUD persistence
│   │   │   ├── match_service.py      #   Matching algorithms
│   │   │   ├── embedding.py          #   Embedding generation (for vector search)
│   │   │   ├── vector_store.py       #   FAISS vector store
│   │   │   ├── memory_service.py     #   Long-term user memory
│   │   │   └── conversation_repository.py  # Chat history persistence
│   │   ├── core/                     # Infrastructure
│   │   │   ├── config.py             #   Pydantic v2 settings (.env loader)
│   │   │   ├── database.py           #   SQLAlchemy setup (SQLite/PostgreSQL)
│   │   │   ├── init_db.py            #   DB initialization on startup
│   │   │   ├── security.py           #   API key auth dependency
│   │   │   ├── middleware.py         #   Request/response middleware (CORS, logging)
│   │   │   ├── metrics.py            #   Prometheus metrics collector
│   │   │   └── logging.py            #   structlog configuration
│   │   ├── utils/                    # Shared utilities
│   │   │   ├── llm_client.py         #   Unified LLM client (text, vision, JSON)
│   │   │   └── helpers.py            #   Text cleanup, truncation, hashing
│   │   └── models/                   # Pydantic + SQLAlchemy models
│   ├── tests/                        # pytest suite (15+ test modules)
│   │   ├── test_resume_parser.py
│   │   ├── test_resume_db.py
│   │   ├── test_agent_api.py
│   │   ├── test_api.py
│   │   ├── test_analyzer.py
│   │   ├── test_graph.py
│   │   ├── test_conversation.py
│   │   ├── test_memory.py
│   │   ├── test_embedding.py
│   │   ├── test_vector_store.py
│   │   ├── test_helpers.py
│   │   ├── test_eval.py
│   │   ├── test_search.py
│   │   ├── test_security.py
│   │   ├── test_chat_roles.py
│   │   └── test_observability.py
│   ├── eval/                         # Evaluation harness (golden dataset + metrics)
│   ├── requirements.txt
│   └── pyproject.toml
│
├── frontend/                         # Streamlit multi-page UI
│   ├── app.py                        # Home page + navigation
│   ├── components/                   # Shared UI components (API client, selector, etc.)
│   ├── pages/                        # 6 dedicated pages
│   │   ├── 1_简历解析.py             #  Resume upload & parsing
│   │   ├── 2_岗位匹配.py             #  Resume vs JD matching
│   │   ├── 3_简历优化.py             #  AI optimization suggestions
│   │   ├── 4_候选人对比.py           #  Multi-candidate comparison
│   │   ├── 5_智能助手.py             #  Agent-powered chat assistant
│   │   └── 6_Agent编排.py            #  LangGraph workflow inspection
│   └── requirements.txt
│
├── docker/
│   ├── backend.Dockerfile
│   └── frontend.Dockerfile
│
├── data/
│   ├── samples/                      # Sample resumes & JDs for testing
│   └── uploads/                      # (runtime) uploaded files
│
├── scripts/
│   └── test_llm.py                   # CLI tool: LLM config check + ping test
│
├── docs/                             # Architecture & planning documents
│   ├── PROJECT_PLAN.md
│   ├── ARCHITECTURE.md
│   ├── TECH_STACK.md
│   ├── AGENT_WORKFLOW.md
│   └── API_DESIGN.md
│
├── .github/workflows/                # CI (pytest + build checks)
├── .env.example                      # Template for environment variables
├── docker-compose.yml                # Full-stack one-command deployment
├── Makefile
├── README.md                         # English (default) — this file
├── README.zh-CN.md                   # 中文版
└── LICENSE                           # MIT
```

---

## 🧪 Testing

The project has 15+ test modules covering parsing, API, agents, vector store, security, and observability.

```bash
cd backend
pip install pytest pytest-cov
python -m pytest tests/ -v --cov=app --cov-report=term-missing
```

**Key feature**: All tests pass even **without an LLM API key**, because the parser agent has a heuristic keyword-based fallback that runs deterministically on pattern matching.

---

## 📖 Additional Documentation

- `docs/PROJECT_PLAN.md` — Project phase breakdown, goals, and milestones
- `docs/ARCHITECTURE.md` — Full architecture diagrams and design decisions
- `docs/TECH_STACK.md` — Detailed tech stack rationale
- `docs/AGENT_WORKFLOW.md` — LangGraph state graph, node definitions, tool-calling flow
- `docs/API_DESIGN.md` — REST API design principles and conventions

---

## 🎯 Roadmap & Progress

| Phase | Status | Details |
|-------|--------|---------|
| Phase 1 — Resume Parsing | ✅ Done | PDF/DOCX/TXT/image upload, LLM-structured JSON, heuristic fallback |
| Phase 2 — Database & Persistence | ✅ Done | SQLite (swappable to PostgreSQL), resume CRUD, conversation history |
| Phase 3 — AI Agent Core | ✅ Done | LangGraph state graph, 5 node types, typed tool registry, robust JSON parsing |
| Phase 4 — JD Matching | ✅ Done | Resume/JD scoring, strengths, gaps, bulk matching |
| Phase 4 — Resume Optimization | ✅ Done | Per-section suggestions, paragraph rewrite |
| Phase 5 — Streamlit UI | ✅ Done | 6 dedicated pages: parsing, matching, optimization, comparison, chat, orchestration |
| Phase 6 — CI/CD + Observability | ✅ Done | GitHub Actions, Prometheus metrics, structured logging, deep health checks |
| Phase 7 — Vector Search (embeddings) | In progress | FAISS index, semantic candidate ranking |

---

## 📝 License

MIT
