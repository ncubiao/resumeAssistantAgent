# resumeAssistantAgent

> **语言 / Language**：**中文** · [English](README.md)

简历小助手 — 一个面向生产环境的 AI Agent 项目，专注于**简历解析、岗位匹配、简历优化**。基于 **LangGraph + FastAPI + Streamlit** 构建。

> 完整的全栈练手项目，技术栈丰富，可作为学习参考或二次开发基础。  
> 默认使用 **阿里云 DashScope（通义千问 / Qwen）** 的 OpenAI 兼容模式作为 LLM。  
> 同时支持 **OpenAI** 和 **DeepSeek**。图片解析通过 `qwen3-vl-plus` 的多模态能力完成（无需传统 OCR）。

---

## 🏗️ 架构一览

```
                          ┌──────────────────────────────────────┐
                          │  Streamlit 前端（6 个页面）            │
                          │  ├── 简历解析                          │
                          │  ├── 岗位匹配                          │
                          │  ├── 简历优化                          │
                          │  ├── 候选人对比                         │
                          │  ├── 智能助手（Agent 对话）             │
                          │  └── Agent 编排（工作流可视化）          │
                          └──────────────────┬───────────────────┘
                                             │ HTTP JSON API
                          ┌──────────────────▼───────────────────┐
                          │  FastAPI 后端（Python 3.11）             │
                          │  ┌─── /api/v1/resumes  (上传/CRUD)     │
                          │  ├─── /api/v1/matches  (JD 匹配)       │
                          │  ├─── /api/v1/optimize (优化建议)       │
                          │  ├─── /api/v1/chat     (对话与历史)     │
                          │  ├─── /api/v1/agent    (工作流运行)     │
                          │  ├─── /health, /metrics, / (根路径)    │
                          │  └─── /api/v1/llm/{health,test}        │
                          └────┬──────────────────┬───────────────┘
                               │ 存储层           │ AI 与 Agent 层
                               │                  │
                    ┌──────────▼──────────┐   ┌──▼─────────────────────────┐
                    │  SQLite（默认）       │   │  LLM Client                 │
                    │ （可切换到 PostgreSQL） │   │  ├── 文本对话              │
                    │  └── 对话与记忆存储     │   │  ├── JSON 提取             │
                    │                      │   │  └── 视觉识别（图片→文本）   │
                    └───────────────────────┘   └──────┬──────────────────────┘
                                                         │ LangGraph Agent
                                                ┌────────▼─────────┐
                                                │  LangGraph 状态图  │
                                                │  ├── 解析节点        │
                                                │  ├── 分析节点        │
                                                │  ├── 匹配节点        │
                                                │  ├── 优化节点        │
                                                │  └── 对话 Agent      │
                                                │                     │
                                                │  FAISS 向量存储      │
                                                │ （嵌入缓存）          │
                                                └────────────────────┘
```

---

## ✨ 功能特性

### 简历解析
- **多格式上传** — PDF、DOCX、TXT、PNG、JPG、GIF、WebP（单文件最大 20 MB）
- **LLM 视觉识别** — 图片通过 `qwen3-vl-plus` 的视觉模型直接解析，无需传统 OCR
- **结构化字段提取** — 姓名、邮箱、电话、学历、技能、工作经历、项目经历
- **启发式降级** — 当 LLM 不可用时，自动切换到关键词模式，保证不中断
- **CRUD 持久化** — 上传后的简历存入 SQLite（可切换到 PostgreSQL）

### 岗位匹配
- **单简历→JD 匹配** — `POST /api/v1/matches/single`
- **批量匹配与排序** — 多份简历同时对标一个 JD，输出排名
- **结构化评分** — 总分、优势、差距、评分理由

### 简历优化
- **建议生成** — 按段给出具体改进建议
- **段落重写** — AI 辅助重写简历章节
- **可选 JD 上下文** — 针对某个岗位描述定向优化

### AI 助手（Agent 对话）
- **LangGraph 驱动的对话 Agent** — 自动根据上下文选择工具
- **4 个注册工具** — parse_resume_text（解析简历）、summarize_resume（简历摘要）、match_resume_to_jd（简历/JD 匹配）、generate_optimize_suggestions（优化建议）
- **多轮对话持久化** — 对话历史存入数据库
- **长期记忆** — 按用户存储偏好与模式
- **原生 tool-calling + 提示词降级双通道** — 对不同 LLM 提供商都能稳定工作

### 基础设施
- **Prometheus 指标** — `/metrics` 端点
- **深度健康检查** — `/health/deep`（同时检测数据库与 LLM 连通性）
- **结构化日志** — JSON 格式日志，带请求关联 ID
- **API Key 鉴权** — 可选，默认关闭 (`AUTH_ENABLED=false`)
- **限流** — 可选的每分钟请求数限制
- **CORS 配置** — 可配置的跨域来源白名单

---

## 🧰 技术栈

### 后端
| 层级 | 组件 |
|-----|------|
| 框架 | **Python 3.11** + **FastAPI** 0.110 |
| 数据校验 | **Pydantic v2**（所有工具与接口都有显式 schema） |
| 数据库 | **SQLite**（默认） / **PostgreSQL**（通过 `DATABASE_URL` 切换） |
| 配置 | `pydantic-settings` + `.env` 文件 |
| 异步 HTTP | `httpx`（调用 LLM API） |
| 日志 | `structlog`（必要时降级为标准 logging） |

### AI / Agent
| 组件 | 详情 |
|-----|------|
| 编排 | **LangGraph**（状态图，节点类型：Parser、Analyzer、Matcher、Optimizer、Chat） |
| LLM 抽象层 | 自研 `llm_client` — 统一文本/视觉/JSON 调用，带多级 fallback |
| 工具注册 | 4 个类型化工具，每个都带显式 Pydantic v2 参数 schema |
| 向量存储 | **FAISS**（本地文件存储，路径与维度可配置） |
| 嵌入 | 独立于对话 LLM 配置，可单独切提供商/模型 |

### LLM 支持（OpenAI 兼容协议）
| 提供商 | 已测试模型 | 备注 |
|-------|----------|------|
| **DashScope**（阿里云） | `qwen3-vl-plus`, `qwen-plus`, `qwen-turbo`, `qwen-max` | 默认。`qwen3-vl-plus` 支持视觉，可解析图片简历。 |
| **OpenAI** | `gpt-4o-mini`, `gpt-4o` | 标准 OpenAI API |
| **DeepSeek** | `deepseek-chat` | 推理质量好，成本低 |

### 前端
| 区域 | 组件 |
|-----|------|
| UI 框架 | **Streamlit**（多页面） |
| 页面 | 6 个独立页面（解析、匹配、优化、对比、对话、编排） |
| 后端通信 | `requests` + 类型化 API 客户端模块 |

### DevOps
- **Docker** — 后端与前端各有 Dockerfile
- **Docker Compose** — 一键全栈部署
- **pytest** — 15+ 个测试模块，覆盖解析、API、Agent、安全、向量存储等
- **GitHub Actions** — CI 工作流已就绪

---

## 🚀 快速开始

### 前置条件
- Python **3.11**
- 从以下任一平台获取 API Key：DashScope、OpenAI、DeepSeek（AI 功能需 key；基础解析无需）

### 方式 1：本地开发（推荐，适合调试）

```bash
# 1) 后端
cd backend
python -m venv venv
# Windows:  venv\Scripts\activate
# macOS/Linux: source venv/bin/activate
pip install -r requirements.txt

# 2) 配置环境变量
cp ../.env.example ../.env
#
# 编辑 ../.env — 关键设置是 LLM_API_KEY：
#   LLM_PROVIDER=dashscope
#   LLM_API_KEY=sk-xxxxxxxxxxxxxxxx
#   LLM_MODEL=qwen3-vl-plus
#   LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
#
# 其他重要设置（本地开发默认值即可）：
#   DATABASE_URL=sqlite:///./resume_agent.db
#   VECTOR_INDEX_PATH=./data/vector_index/faiss_index.bin
#   AUTH_ENABLED=false
#   RATE_LIMIT_ENABLED=false

# 3) 启动后端 (http://localhost:8000)
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
#
# Swagger UI:               http://localhost:8000/docs
# 基础健康检查:              http://localhost:8000/health
# LLM 配置检查:              http://localhost:8000/api/v1/llm/health
# Prometheus 指标:           http://localhost:8000/metrics

# 4) 另开一个终端启动前端
cd frontend
pip install -r requirements.txt
streamlit run app.py
# 浏览器打开 http://localhost:8501
```

### 方式 2：Docker Compose

```bash
cp .env.example .env
# 编辑 .env，填入 LLM_API_KEY
docker-compose up --build
#
# 前端: http://localhost:8501
# 后端 API + Swagger: http://localhost:8000/docs
```

---

## 🔑 配置参考

所有设置通过 `.env` 文件管理（由 Pydantic Settings 加载）。

### 核心设置

| 变量 | 默认值 | 说明 |
|-----|-------|------|
| `APP_ENV` | `dev` | 环境标签（`dev`、`staging`、`prod`） |
| `APP_NAME` | `resumeAssistantAgent` | 服务名（用于日志） |
| `DEBUG` | `true` | 调试模式（额外日志、自动 reload） |
| `BACKEND_HOST` | `0.0.0.0` | 绑定地址 |
| `BACKEND_PORT` | `8000` | 绑定端口 |

### LLM 设置

| 变量 | 默认值 | 说明 |
|-----|-------|------|
| `LLM_PROVIDER` | `dashscope` | `dashscope` / `openai` / `deepseek` 三选一 |
| `LLM_API_KEY` | *必填* | API Key |
| `LLM_MODEL` | `qwen3-vl-plus` | 用于文本与视觉任务的模型 ID |
| `LLM_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | OpenAI 兼容 API 地址 |
| `LLM_TEMPERATURE` | `0.2` | 采样温度（0 = 确定性输出） |
| `LLM_MAX_TOKENS` | `2048` | 最大输出 token 数 |

### 数据库与向量存储

| 变量 | 默认值 | 说明 |
|-----|-------|------|
| `DATABASE_URL` | `sqlite:///./resume_agent.db` | SQLite 或 PostgreSQL 连接串 |
| `VECTOR_INDEX_PATH` | `./data/vector_index/faiss_index.bin` | FAISS 索引文件路径 |
| `VECTOR_DIM` | `1536` | 嵌入向量维度 |

### 文件上传

| 变量 | 默认值 | 说明 |
|-----|-------|------|
| `UPLOAD_DIR` | `./data/uploads` | 上传文件的存储位置 |
| `MAX_FILE_SIZE_MB` | `20` | 单文件最大大小（MB） |

### 安全（可选，默认关闭）

| 变量 | 默认值 | 说明 |
|-----|-------|------|
| `AUTH_ENABLED` | `false` | 是否要求 API Key |
| `API_KEYS` | *空* | 合法 API Key 列表，逗号分隔 |
| `RATE_LIMIT_ENABLED` | `false` | 是否开启每分钟限流 |
| `RATE_LIMIT_PER_MINUTE` | `120` | 每个用户每分钟请求数 |
| `CORS_ALLOW_ORIGINS` | `http://localhost:8501,...` | 允许的跨域来源 |

### 日志

| 变量 | 默认值 | 说明 |
|-----|-------|------|
| `LOG_LEVEL` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `LOG_FORMAT` | `json` | `json` 或 `text` |

---

## 🌐 API 参考

### 简历（`/api/v1/resumes`）

| 方法 | 端点 | 说明 |
|-----|------|------|
| POST | `/upload` | 上传简历文件（PDF/DOCX/TXT/图片）→ 自动解析 |
| POST | `/parse-text` | 解析纯文本简历 |
| GET | `/` | 列出所有已存储简历 |
| GET | `/{resume_id}` | 获取结构化的简历详情 |
| PUT | `/{resume_id}` | 更新简历的结构化字段 |
| DELETE | `/{resume_id}` | 删除一份简历 |

### 岗位匹配（`/api/v1/matches`）

| 方法 | 端点 | 说明 |
|-----|------|------|
| POST | `/single` | 一份简历 vs 一个 JD → 分数 + 优势 + 差距 |
| POST | `/bulk` | 多份简历 vs 一个 JD → 排名结果 |

### 优化（`/api/v1/optimize`）

| 方法 | 端点 | 说明 |
|-----|------|------|
| POST | `/suggestions` | 生成结构化的简历优化建议 |
| POST | `/rewrite` | AI 重写指定的简历章节 |

### 对话 / Agent（`/api/v1/chat`）

| 方法 | 端点 | 说明 |
|-----|------|------|
| POST | `/` | 发送聊天消息；Agent 自动决定是否调用工具 |
| GET | `/conversations` | 列出所有会话 |
| GET | `/conversations/{id}` | 会话详情 + 消息历史 |
| DELETE | `/conversations/{id}` | 删除会话 |
| GET | `/memories` | 某用户的长期记忆条目 |

### Agent（`/api/v1/agent`）

| 方法 | 端点 | 说明 |
|-----|------|------|
| POST | `/run` | 执行可配置的 LangGraph 工作流 |

### LLM 诊断与系统接口

| 方法 | 端点 | 说明 |
|-----|------|------|
| GET | `/api/v1/llm/health` | LLM 配置状态（提供商、API Key 存在性、连通性） |
| POST | `/api/v1/llm/test` | 发送测试 prompt，返回原始 LLM 响应 |
| GET | `/health` | 基础服务健康检查 |
| GET | `/health/deep` | 深度健康检查（含数据库 + LLM 连通性） |
| GET | `/metrics` | Prometheus 指标端点 |

### cURL 快速示例

```bash
# 查看 LLM 配置状态
curl -s http://localhost:8000/api/v1/llm/health | python -m json.tool

# 直接测试 LLM
curl -s -X POST http://localhost:8000/api/v1/llm/test \
     -H "Content-Type: application/json" \
     -d '{"prompt":"用一句话介绍你自己"}'

# 解析一份文本简历
curl -s -X POST http://localhost:8000/api/v1/resumes/parse-text \
     -H "Content-Type: application/json" \
     -d '{"text":"张三，zs@x.com，5 年 Python 后端经验，熟悉 FastAPI、PostgreSQL、Docker。"}' \
     | python -m json.tool

# 简历与 JD 匹配
curl -s -X POST http://localhost:8000/api/v1/matches/single \
     -H "Content-Type: application/json" \
     -d '{
           "resume_text": "张三，5 年 Python 后端经验，熟悉 FastAPI、PostgreSQL、Docker。",
           "jd_text": "招聘资深 Python 工程师，要求 4 年以上经验。技术要求：FastAPI、PostgreSQL、Docker，有云平台经验。"
         }' | python -m json.tool
```

---

## 📂 项目结构

```
resumeAssistantAgent/
├── backend/                          # FastAPI 后端
│   ├── app/
│   │   ├── main.py                   # 应用入口：路由 + 健康检查 + 指标
│   │   ├── api/                      # REST 路由模块
│   │   │   ├── resume.py             #  /api/v1/resumes（上传、CRUD、文本解析）
│   │   │   ├── match.py              #  /api/v1/matches（单份/批量）
│   │   │   ├── optimize.py           #  /api/v1/optimize（建议生成、重写）
│   │   │   ├── chat.py               #  /api/v1/chat（Agent 对话 + 会话历史）
│   │   │   └── agent.py              #  /api/v1/agent（LangGraph 工作流运行器）
│   │   ├── agents/                   # AI Agent 核心
│   │   │   ├── chat_agent.py         #  对话 Agent（原生工具调用 + 降级）
│   │   │   ├── graph.py              #  LangGraph 状态图定义
│   │   │   ├── nodes/                #  Agent 节点实现
│   │   │   │   ├── parser_agent.py   #   简历 → 结构化 JSON
│   │   │   │   ├── analyzer_agent.py #   深度分析
│   │   │   │   ├── matcher_agent.py  #   简历 vs JD 打分
│   │   │   │   └── optimizer_agent.py#   优化建议生成
│   │   │   ├── prompts/              #  提示词模板（.txt 文件）
│   │   │   └── tools/                #  工具注册表与函数模块
│   │   │       ├── __init__.py       #   get_all_tools()、invoke_tool()、Pydantic schemas
│   │   │       ├── resume_tools.py   #   parse_resume_text、summarize_resume
│   │   │       ├── match_tools.py    #   match_resume_to_jd
│   │   │       └── optimize_tools.py #   generate_optimize_suggestions
│   │   ├── services/                 # 业务逻辑层
│   │   │   ├── resume_parser.py      #   文件提取（PDF/DOCX/TXT/图片 → 文本）
│   │   │   ├── resume_repository.py  #   简历 CRUD 持久化
│   │   │   ├── match_service.py      #   匹配算法
│   │   │   ├── embedding.py          #   嵌入生成（用于向量搜索）
│   │   │   ├── vector_store.py       #   FAISS 向量存储
│   │   │   ├── memory_service.py     #   用户长期记忆
│   │   │   └── conversation_repository.py  # 对话历史持久化
│   │   ├── core/                     # 基础设施
│   │   │   ├── config.py             #   Pydantic v2 设置（.env 加载）
│   │   │   ├── database.py           #   SQLAlchemy 初始化（SQLite/PostgreSQL）
│   │   │   ├── init_db.py            #   启动时数据库初始化
│   │   │   ├── security.py           #   API Key 鉴权依赖
│   │   │   ├── middleware.py         #   请求/响应中间件（CORS、日志）
│   │   │   ├── metrics.py            #   Prometheus 指标收集器
│   │   │   └── logging.py            #   structlog 配置
│   │   ├── utils/                    # 共享工具
│   │   │   ├── llm_client.py         #   统一 LLM 客户端（文本、视觉、JSON）
│   │   │   └── helpers.py            #   文本清理、截断、哈希
│   │   └── models/                   # Pydantic + SQLAlchemy 数据模型
│   ├── tests/                        # pytest 套件（15+ 测试模块）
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
│   ├── eval/                         # 评估框架（golden dataset + 指标）
│   ├── requirements.txt
│   └── pyproject.toml
│
├── frontend/                         # Streamlit 多页面 UI
│   ├── app.py                        # 首页 + 导航
│   ├── components/                   # 共享 UI 组件（API 客户端、选择器等）
│   ├── pages/                        # 6 个独立页面
│   │   ├── 1_简历解析.py             #  简历上传与解析
│   │   ├── 2_岗位匹配.py             #  简历/JD 匹配
│   │   ├── 3_简历优化.py             #  AI 优化建议
│   │   ├── 4_候选人对比.py           #  多候选人对比
│   │   ├── 5_智能助手.py             #  Agent 对话助手
│   │   └── 6_Agent编排.py            #  LangGraph 工作流检视
│   └── requirements.txt
│
├── docker/
│   ├── backend.Dockerfile
│   └── frontend.Dockerfile
│
├── data/
│   ├── samples/                      # 测试用的示例简历和 JD
│   └── uploads/                      # （运行时）上传的文件
│
├── scripts/
│   └── test_llm.py                   # CLI 工具：LLM 配置检查 + 连通性测试
│
├── docs/                             # 架构与规划文档
│   ├── PROJECT_PLAN.md
│   ├── ARCHITECTURE.md
│   ├── TECH_STACK.md
│   ├── AGENT_WORKFLOW.md
│   └── API_DESIGN.md
│
├── .github/workflows/                # CI（pytest + 构建检查）
├── .env.example                      # 环境变量的模板文件
├── docker-compose.yml                # 全栈一键部署
├── Makefile
├── README.zh-CN.md                   # 中文版（本文件）
├── README.md                         # English（默认）
└── LICENSE                           # MIT
```

---

## 🧪 测试

项目有 15+ 个测试模块，覆盖解析、API、Agent、向量存储、安全、可观测性等各个层面。

```bash
cd backend
pip install pytest pytest-cov
python -m pytest tests/ -v --cov=app --cov-report=term-missing
```

**重要特性**：所有测试在**没有 LLM API Key** 的环境里也能通过。这是因为解析 Agent 有一个基于关键词的启发式 fallback，它可以在没有 LLM 的情况下以确定的方式运行。

---

## 📖 更多文档

- `docs/PROJECT_PLAN.md` — 项目阶段划分、目标与里程碑
- `docs/ARCHITECTURE.md` — 完整架构图与设计决策
- `docs/TECH_STACK.md` — 技术栈选型的详细说明
- `docs/AGENT_WORKFLOW.md` — LangGraph 状态图、节点定义、工具调用流程
- `docs/API_DESIGN.md` — REST API 设计原则与约定

---

## 🎯 路线图与进度

| 阶段 | 状态 | 详情 |
|-----|------|------|
| 阶段 1 — 简历解析 | ✅ 完成 | PDF/DOCX/TXT/图片上传，LLM 结构化 JSON，启发式 fallback |
| 阶段 2 — 数据库与持久化 | ✅ 完成 | SQLite（可切 PostgreSQL），简历 CRUD，对话历史 |
| 阶段 3 — AI Agent 核心 | ✅ 完成 | LangGraph 状态图，5 种节点，类型化工具注册，稳健 JSON 解析 |
| 阶段 4 — 岗位匹配 | ✅ 完成 | 简历/JD 打分、优势、差距、批量匹配 |
| 阶段 4 — 简历优化 | ✅ 完成 | 按段建议、段落重写 |
| 阶段 5 — Streamlit UI | ✅ 完成 | 6 个页面：解析、匹配、优化、对比、对话、编排 |
| 阶段 6 — CI/CD + 可观测性 | ✅ 完成 | GitHub Actions、Prometheus 指标、结构化日志、深度健康检查 |
| 阶段 7 — 向量搜索（嵌入） | 进行中 | FAISS 索引、语义化候选人排名 |

---

## 📝 License

MIT
