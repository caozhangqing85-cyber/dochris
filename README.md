# Dochris

> **Doc + Chris** — 用 LLM 锻造你的个人知识库

[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/caozhangqing85-cyber/dochris/ci.yml?branch=main)](https://github.com/caozhangqing85-cyber/dochris/actions)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![PyPI](https://img.shields.io/pypi/v/dochris)](https://pypi.org/project/dochris/)
[![Downloads](https://img.shields.io/pypi/dm/dochris)](https://pypi.org/project/dochris/)
[![Coverage](https://img.shields.io/codecov/c/github/caozhangqing85-cyber/dochris)](https://codecov.io/github/caozhangqing85-cyber/dochris)
[![Docs](https://img.shields.io/badge/docs-mkdocs-material-blue)](https://caozhangqing85-cyber.github.io/dochris/)

**"Doc"** 代表文档，**"Chris"** 是作者的名字。Dochris 意味着：**让文档为 Chris 服务** — 将海量信息锻造为可用的知识。

Dochris 是一个 AI 驱动的知识库编译系统，通过**四阶段流水线**和**四层信任模型**，将散落的文件转化为结构化、可搜索、可验证的知识库，并支持与 Obsidian 双向同步。

## 为什么选择 Dochris？

- **结构化输出**：自动提取摘要、关键点、概念，不再是零散的文件
- **质量把关**：多维度评分系统（0-100 分），确保只有高质量内容进入知识库
- **信任分层**：四层信任模型，从 LLM 生成到人工精选，逐步提升可信度
- **多格式支持**：PDF、音频、视频、电子书、文章，一个系统全搞定
- **Obsidian 联动**：支持双向同步，高质量内容可推送回 Obsidian 笔记库
- **插件系统**：6 个扩展点，支持自定义解析器、编译前后处理、查询增强
- **多 LLM 提供商**：OpenAI 兼容、Ollama 本地模型，轻松切换
- **多向量库**：ChromaDB、FAISS，按需选择
- **Web UI**：React + Vite 可视化界面（查询、管理、编译、质量仪表盘、知识图谱）
- **知识图谱**：D3.js 力导向图可视化概念关系
- **API 文档**：mkdocs-material 自动生成文档站，GitHub Pages 部署

## 系统架构

```
┌─────────────────────────────────────────────────────────┐
│                     📥 输入层                            │
│  原始文件（PDF / MD / TXT / 音频）→ Phase 1: 摄入        │
└──────────────────────┬──────────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────────┐
│                     ⚙️ 处理层                            │
│  Phase 1 → 文本提取（PDF→MD / 音频→TXT）                │
│  Phase 2 → LLM 摘要生成                                  │
│  Phase 2.5 → 补偿（失败重试 / 降级处理）                   │
└──────┬──────────────┬──────────────┬────────────────────┘
       ▼              ▼              ▼
┌──────────┐  ┌──────────────┐  ┌──────────┐
│ Manifests │  │    Wiki      │  │ ChromaDB │
│ 元数据索引  │  │ 结构化知识   │  │ 向量索引   │
└──────────┘  └──────┬───────┘  └─────┬────┘
                     ▼                ▼
              ┌──────────────────────────────┐
              │         📤 输出层             │
              │  Phase 3: 知识检索 + LLM 回答  │
              │  Obsidian 双向同步             │
              └──────────────────────────────┘
```

```
┌─────────────────────────────────────────────────────────────────────┐
│                         四阶段流水线                                  │
├─────────────────────────────────────────────────────────────────────┤
│                                                                      │
│  ┌──────────┐    ┌──────────┐    ┌──────────┐    ┌──────────┐      │
│  │ Phase 1  │───▶│ Phase 2  │───▶│ Phase 3  │───▶│ Phase 4  │      │
│  │  摄入    │    │  编译    │    │  审核    │    │  分发    │      │
│  └──────────┘    └──────────┘    └──────────┘    └──────────┘      │
│       │               │               │               │             │
│       ▼               ▼               ▼               ▼             │
│   扫描文件       LLM 提取       质量评分        晋升信任层          │
│   创建去重       结构化内容       污染检测        同步 Obsidian       │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────┐
│                         四层信任模型                                  │
├─────────────────────────────────────────────────────────────────────┤
│                                                                      │
│  Layer 3: locked/    ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━  锁定  │
│           │                                                         │
│           ▼                                                         │
│  Layer 2: curated/    ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━  人工精选│
│           │                                                         │
│           ▼                                                         │
│  Layer 1: wiki/       ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━  质量审核│
│           │                  (score ≥ 85)                         │
│           ▼                                                         │
│  Layer 0: outputs/    ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━  LLM 生成│
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

## 功能特性

### 四阶段流水线

| 阶段 | 功能 | 输出 |
|------|------|------|
| **Phase 1 摄入** | 扫描文件、去重、创建 manifest | `manifests/sources/SRC-NNNN.json` |
| **Phase 2 编译** | LLM 提取结构化内容 | `outputs/` (摘要+概念) |
| **Phase 3 审核** | 质量评分、污染检测 | 质量分数 0-100 |
| **Phase 4 分发** | 晋升信任层、同步 Obsidian | `wiki/` → `curated/` → Obsidian |

### 四层信任模型

```
Layer 0: outputs/     — LLM 生成，不可信（默认）
Layer 1: wiki/        — 质量分 ≥ 85，半可信
Layer 2: curated/     — 人工精选，可信
Layer 3: locked/      — 锁定保护，不可修改
```

### 质量评分系统

总分 100 分，85 分及格：

| 维度 | 分值 | 说明 |
|------|------|------|
| 摘要长度 | 0-35 | 800-1500 字最优 |
| 关键点完整性 | 0-40 | 4-5 个独立要点 |
| 学习价值 | 0-25 | 方法/策略/技巧密度 |
| 信息密度 | 0-10 | 具体技术/工具密度 |
| 概念完整性 | 0-20 | 3-5 个完整概念 |

## 快速开始

📖 **新手？** 先看 [5 分钟快速上手指南](docs/QUICKSTART.md)，从安装到查询一步步带你走通。

### 系统要求

- Python 3.11+
- Node.js 22.13+（仅 React Web UI；不支持 Node 23）
- 4GB+ RAM（推荐 8GB）
- OpenAI 兼容的 API Key

### 安装

```bash
# 克隆项目
git clone https://github.com/caozhangqing85-cyber/dochris.git
cd dochris

# 创建虚拟环境
python3.11 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 轻量安装：CLI、纯文本解析与关键词检索
pip install -e .

# 推荐安装：API、Office/PDF 与向量/语义检索
pip install -e ".[standard]"

# 全部运行时能力（另含音频、OCR、Ollama、LEANN；不含开发工具）
pip install -e ".[all]"

# 安装 React Web UI 依赖（先使用仓库 .nvmrc 指定的 Node 22）
nvm use
cd frontend && npm ci && cd ..

# 创建配置文件
cp .env.example .env
# 编辑 .env 填入你的 API Key
```

### 配置

在 `.env` 文件中添加：

```bash
# LLM API 配置（必需）
OPENAI_API_KEY=your_api_key_here
OPENAI_API_BASE=https://open.bigmodel.cn/api/paas/v4
MODEL=glm-5.1

# 查询专用模型（可选，默认 glm-4-flash）
QUERY_MODEL=glm-4-flash

# 工作区路径（可选，默认 ~/.dochris/knowledge-base）
WORKSPACE=~/.dochris/knowledge-base

# 本地 LLM 配置（可选，用于兜底）
LOCAL_LLM_BASE_URL=http://localhost:11434/v1
LOCAL_LLM_MODEL=qwen:14b
```

### 使用流程

```bash
# 1. 查看系统状态
kb status

# 2. 摄入文件（扫描源文件并创建 manifest）
kb ingest

# 3. 编译（LLM 提取结构化内容）
kb compile 10          # 编译前 10 个文件
kb compile --concurrency 4  # 使用 4 个并发

# 4. 查询知识库
kb query "费曼技巧"

# 5. 质量检查与晋升
kb quality --report
kb promote SRC-0001 --to wiki
kb promote SRC-0001 --to obsidian
```

### 启动 Web UI

开发环境使用两个终端，先启动 API，再启动 React：

```bash
# 终端 A：FastAPI，http://127.0.0.1:8000
make web-api

# 终端 B：React/Vite，http://127.0.0.1:3000
make web
```

打开 `http://127.0.0.1:3000`。API liveness 为 `/health`，工作区 readiness 为 `/ready`，OpenAPI 文档位于 `http://127.0.0.1:8000/docs`。

生产容器会把 React/Vite 产物构建到独立 Nginx 镜像，并通过同源 `/api` 代理访问 FastAPI：

```bash
docker compose --profile api up -d --build
```

完整产品默认位于 `http://127.0.0.1:3000`，API 仍位于 `http://127.0.0.1:8000`。详细健康检查、端口和持久化说明见 [Docker 部署](docs/advanced/docker.md)。

### 5 分钟快速体验

#### 无 API Key：只读笔记审计

完成上面的轻量安装后，也可以先运行完全离线的合成演示：

```bash
python scripts/demo_storage_audit.py
```

它在临时目录复制虚构笔记，通过真实 CLI 检查重复文件、缺失链接与同名歧义，再验证输入文件和目录没有变化；不需要模型、数据库或云端密钥。示例与预期结果见 [examples/storage-audit](examples/storage-audit)。

对指定的 Dochris 工作区运行：

```bash
kb storage audit --workspace /absolute/path/to/workspace --json --check-links
```

显式指定工作区的审计不加载 `.env` 或默认工作区配置，也不初始化日志或模型客户端。去掉 `--check-links` 保持原重复审计 JSON 字段；开启后额外返回 `links`，包含 `source`、`line`、`target`、`status`、`reason`。存在 `missing` 或 `ambiguous` 时仍输出完整报告，但退出码为 1，便于 CI 检查；只有正常或跳过项时为 0（`skipped` 不代表已经验证有效）。工作区不存在、无法读取、UTF-8 错误或不安全扫描软链也会非零退出并返回错误。命令只报告，不迁移、删除或修复目标工作区笔记；Python 自身可能在安装目录产生 `__pycache__`，演示和子进程测试已禁用字节码写入。

检查范围是 `outputs/concepts`、`outputs/summaries`、`wiki/concepts`、`wiki/summaries` 的 `.md` 文件，不是任意 Obsidian 仓库的全量校验。支持 `[[名称]]`、`[[名称|别名]]`、`[[名称#标题]]` 和简单相对 Markdown `.md` 链接。裸 wikilink 在这四个目录按文件名匹配，同名报告 `ambiguous`；带路径的 wikilink 从工作区根解析，Markdown 链接从当前笔记目录解析。标题/块锚点只检查文件部分，不验证锚点内容。

外链、纯锚点、越界路径、内联代码中的链接、图片以及带标题/括号等复杂链接目标报告 `skipped`；围栏代码、引用式链接和 HTML 链接不参与解析。这是有限语法检查器，不是完整 Markdown/Obsidian 解析器。开启链接检查时允许目标仍在工作区内、存在且为普通文件的文件软链别名；扫描目录软链、越界/失效/指向非常规文件的软链会在重复文件哈希前被拒绝，避免读取外部内容。请在没有并发写入的稳定工作区运行。

#### 模型编译体验

```bash
# 1. 创建测试目录
mkdir -p ~/test-kb/raw/pdfs
cp your-file.pdf ~/test-kb/raw/pdfs/

# 2. 设置工作区
export WORKSPACE=~/test-kb

# 3. 摄入文件
kb ingest

# 4. 编译
kb compile

# 5. 查看结果
cat ~/test-kb/outputs/summaries/SRC-0001.md
```

## 使用示例

📖 **想看看实际使用场景？** 查看 [使用示例](docs/EXAMPLES.md)，包含 5 个真实场景：

| 场景 | 说明 |
|------|------|
| 学术论文管理 | PDF 论文 → 知识库 → 语义查询 |
| 播客/课程笔记 | 音频转录 → 编译 → 关键观点提取 |
| Obsidian 笔记增强 | 双向同步，高质量内容自动推送 |
| 电子书知识提取 | EPUB/MOBI → 概念 + 摘要 |
| 团队知识共享 | API 服务 + Web UI + Docker 部署 |

## 目录结构

```
knowledge-base/
├── src/dochris/              # 主包
│   ├── cli/                      # CLI 命令
│   ├── core/                     # 核心模块
│   │   ├── llm_client.py         # LLM 异步客户端
│   │   ├── summary_generator.py  # 基础摘要生成器
│   │   ├── hierarchical_summarizer.py  # 分层摘要器（Map-Reduce）
│   │   ├── quality_scorer.py     # 质量评分
│   │   ├── text_chunker.py       # 文本分块
│   │   ├── retry_manager.py      # 重试管理
│   │   └── cache.py              # 缓存管理
│   ├── parsers/                  # 文件解析器
│   │   ├── pdf_parser.py         # PDF 解析（5 种回退策略）
│   │   ├── doc_parser.py         # 文档解析
│   │   └── code_parser.py        # 代码解析
│   ├── phases/                   # 流水线阶段
│   │   ├── phase1_ingestion.py   # 摄入阶段
│   │   ├── phase2_compilation.py # 编译阶段
│   │   ├── phase3_query.py       # 查询阶段
│   │   ├── query_engine.py       # 查询引擎
│   │   └── query_utils.py        # 查询工具
│   ├── llm/                      # LLM 抽象层
│   │   ├── base.py               # LLM Provider 协议
│   │   ├── openai_compat.py      # OpenAI 兼容实现
│   │   └── ollama.py             # Ollama 本地模型实现
│   ├── vector/                   # 向量库抽象层
│   │   ├── base.py               # VectorStore 协议
│   │   ├── chromadb_store.py     # ChromaDB 实现
│   │   └── faiss_store.py        # FAISS 实现
│   ├── plugin/                   # 插件系统
│   │   ├── registry.py           # 插件注册中心
│   │   ├── loader.py             # 插件加载器
│   │   └── hookspec.py           # Hook 定义
│   ├── settings/                 # 配置管理（拆分为子模块）
│   ├── workers/                  # 工作进程
│   ├── quality/                  # 质量管理
│   ├── compensate/               # 失败补偿
│   ├── admin/                    # 管理工具
│   ├── vault/                    # Obsidian 集成
│   ├── exceptions.py             # 异常层次结构
│   ├── types.py                  # 类型定义
│   ├── protocols.py              # 协议定义
│   └── constants.py              # 全局常量
├── tests/                        # 测试文件
├── docs/                         # 文档
├── manifests/                    # Manifest 存储
├── raw/                          # 原始文件（符号链接）
├── outputs/                      # Layer 0: LLM 产物
├── wiki/                         # Layer 1: 经审核
├── curated/                      # Layer 2: 人工精选
└── logs/                         # 编译日志
```

## CLI 命令参考

| 命令 | 说明 |
|------|------|
| `kb status` | 显示系统状态概览 |
| `kb ingest [path]` | Phase 1: 摄入文件 |
| `kb compile [limit]` | Phase 2: 编译文档 |
| `kb query "关键词"` | Phase 3: 查询知识库 |
| `kb promote <id> --to <target>` | 晋升到信任层 |
| `kb quality [--report]` | 质量检查 |
| `kb plugin list` | 列出所有插件 |
| `kb plugin info <name>` | 查看插件详情 |
| `kb plugin enable <name>` | 启用插件 |
| `kb plugin disable <name>` | 禁用插件 |
| `kb plugin load <path>` | 手动加载插件 |
| `kb vault seed "主题"` | 从 Obsidian 拉取笔记 |
| `kb config` | 显示当前配置 |
| `kb version` | 显示版本信息 |

## 插件系统

Dochris 提供轻量级插件系统，允许开发者通过 Hook 扩展系统功能。

### 可用扩展点

| Hook | 触发时机 | 用途 |
|------|---------|------|
| `ingest_parser` | Phase 1 摄入文件时 | 自定义文件解析器（如 EPUB、MOBI） |
| `pre_compile` | Phase 2 编译前 | 文本清洗、格式转换、元数据增强 |
| `post_compile` | Phase 2 编译后 | 发送通知、更新索引、触发其他流程 |
| `quality_score` | 质量评分时 | 自定义评分算法 |
| `pre_query` | Phase 3 查询前 | 查询扩展、拼写纠正、意图识别 |
| `post_query` | Phase 3 查询后 | 结果重排、过滤、聚合 |

### 编写插件

```python
# my_plugin.py
from dochris.plugin import hookimpl

@hookimpl
def pre_compile(text: str, metadata: dict) -> tuple[str, dict]:
    """编译前处理：清理特殊字符"""
    clean_text = text.replace("\\x00", "")
    metadata["processed"] = True
    return clean_text, metadata

@hookimpl
def post_compile(src_id: str, result: dict) -> None:
    """编译后通知"""
    if result.get("status") == "compiled":
        print(f"✓ 编译完成: {src_id}")
```

### 安装和使用插件

1. **目录加载**：将插件文件放入插件目录
   ```bash
   # 默认目录
   ~/.dochris/knowledge-base/plugins/
   
   # 或通过配置指定
   export PLUGIN_DIRS=/path/to/plugins
   ```

2. **手动加载**：使用 CLI 命令加载
   ```bash
   kb plugin load /path/to/my_plugin.py
   ```

3. **管理插件**
   ```bash
   kb plugin list              # 列出所有插件
   kb plugin info my_plugin    # 查看插件详情
   kb plugin enable my_plugin  # 启用插件
   kb plugin disable my_plugin # 禁用插件
   ```

### 示例插件

项目提供了几个示例插件供参考：

- `examples/plugins/epub_parser.py` — EPUB 电子书解析
- `examples/plugins/compile_notify.py` — 编译完成通知
- `examples/plugins/query_enhance.py` — 查询增强

## 多 LLM 提供商

Dochris 支持多种 LLM 后端：

```bash
# OpenAI 兼容 API（默认）
LLM_PROVIDER=openai_compat
OPENAI_API_BASE=https://api.openai.com/v1

# Ollama 本地模型
LLM_PROVIDER=ollama
LOCAL_LLM_BASE_URL=http://localhost:11434/v1
LOCAL_LLM_MODEL=qwen:14b
```

切换提供商只需修改配置，无需改动代码。

## 多向量库

```bash
# ChromaDB（默认）
VECTOR_STORE=chromadb

# FAISS
VECTOR_STORE=faiss
```

## 项目状态

| 指标 | 数值 |
|------|------|
| 测试 | 见 CI 状态徽章（动态） |
| 覆盖率 | 见 Codecov 徽章（动态） |
| 类型检查 | mypy 0 errors |
| 代码规范 | ruff 0 errors |
| Python | 3.11+ |
| 许可证 | MIT |
| 版本 | 见 PyPI 徽章（动态） |

## 常见问题

📖 更多常见问题和解决方案请参阅 [快速上手指南 - 常见问题](docs/QUICKSTART.md#常见问题)。

### Q: 编译时出现 API 内容过滤错误（400, error 1301）

A: 这是智谱 API 的内容审核机制。系统会自动清洗敏感词，如仍遇到问题，可尝试使用其他 API 提供商。

### Q: 质量评分总是 10 分

A: 这是评分算法与模型输出不匹配的问题。重试编译通常会获得正确分数。

### Q: 如何加快编译速度

A: 修改 `MAX_CONCURRENCY` 参数提高并发数（默认 3），或使用 `nohup` 后台运行。

## 开发

### 运行测试

```bash
# 安装推荐运行能力和测试依赖
pip install -e ".[dev,standard]"

# 运行测试
pytest tests/ -v

# 查看覆盖率
pytest tests/ --cov=dochris --cov-report=term-missing
```

### 代码规范

- 遵循 PEP 8
- 使用类型注解
- Docstring 使用中文
- 单行长度不超过 100 字符
- 使用 Ruff 进行代码检查和格式化

## 贡献

欢迎提交 Issue 和 Pull Request！详见 [CONTRIBUTING.md](CONTRIBUTING.md)

## 变更日志

详见 [CHANGELOG.md](CHANGELOG.md)

## 安全

如发现安全漏洞，请查看 [SECURITY.md](SECURITY.md) 了解报告流程。

## 许可证

MIT License — 详见 [LICENSE](LICENSE)

## 致谢

- [markitdown](https://github.com/microsoft/markitdown) — 多格式文件解析
- [ChromaDB](https://www.trychroma.com/) — 向量数据库
- [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) — 中文语义嵌入

---

**Made with ❤️ for personal knowledge management**
