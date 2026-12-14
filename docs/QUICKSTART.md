# 日常使用指南

要在没有模型和密钥的电脑上试用，先看[离线演示](PORTFOLIO.md)。以下步骤用于持久保存资料。使用远端生成服务前，请确认其端点和允许发送的内容。

## 前置要求

| 项目 | 要求 |
|------|------|
| Python | 3.11 或更高版本 |
| Node.js | 22.13+（仅 Web UI；不支持 Node 23） |
| 内存 | 4GB+（推荐 8GB） |
| API Key | 按实际使用的生成服务配置，离线演示不需要 |

## 第一步：安装

### 使用 pip 安装

```bash
# 克隆项目
git clone https://github.com/caozhangqing85-cyber/dochris.git
cd dochris

# 创建虚拟环境
python3.11 -m venv venv
source venv/bin/activate    # Windows: venv\Scripts\activate

# 推荐安装（API、Office/PDF 与向量/语义检索）
pip install -e ".[standard]"

# 安装 React Web UI 依赖（先使用仓库 .nvmrc 指定的 Node 22）
nvm use
cd frontend && npm ci && cd ..
```

### 使用 PyPI 安装

```bash
pip install "dochris[standard]"
```

> 💡 **提示**：只需 CLI、纯文本解析和关键词检索时使用 `pip install dochris`。`dochris[all]` 安装全部运行时能力，但不包含开发工具；开发环境使用 `dochris[dev,standard]`。React Web UI 的依赖由 `frontend/package.json` 管理。

## 第二步：配置

### 方式 A：交互式初始化（推荐）

```bash
kb init
```

向导会引导你完成所有配置，包括 API Key 输入和目录创建。

预期输出：

```
============================================================
📚 Dochris 知识库初始化向导
============================================================

✅ Python 版本: 3.11.9

📁 创建工作区目录结构...
✅ 已创建 18 个目录

🔑 配置 API Key...
请选择 LLM 提供商:
  1. 智谱 AI (推荐)
  2. OpenAI
  3. OpenRouter (免费模型)
  4. 其他 OpenAI 兼容 API
请输入选项 [1]: 1
请输入 API Key: sk-xxxxxxxx

✅ 配置已保存到 ~/.dochris/knowledge-base/.env

🚀 初始化完成！接下来：
   1. 将文件放入 ~/.dochris/knowledge-base/raw/ 对应子目录
   2. 运行 kb ingest ./examples/portfolio 扫描示例目录
   3. 运行 kb compile 编译知识库
   4. 运行 kb query "关键词" 查询
```

### 方式 B：环境变量

```bash
# 设置 API Key
export OPENAI_API_KEY="your_api_key_here"

# 智谱 AI
export OPENAI_API_BASE="https://open.bigmodel.cn/api/paas/v4"
export MODEL="glm-5.1"

# 或 OpenRouter（免费模型）
# export OPENAI_API_BASE="https://openrouter.ai/api/v1"
# export MODEL="qwen/qwen-2.5-72b-instruct:free"
```

### 方式 C：.env 文件

```bash
# 创建配置文件
cp .env.example ~/.dochris/knowledge-base/.env

# 编辑配置
nano ~/.dochris/knowledge-base/.env
```

填入以下必要配置：

```bash
# 必填：LLM API Key
OPENAI_API_KEY=your_api_key_here
OPENAI_API_BASE=https://open.bigmodel.cn/api/paas/v4
MODEL=glm-5.1

# 可选：工作区路径（默认 ~/.dochris/knowledge-base）
WORKSPACE=~/.dochris/knowledge-base
```

## 第三步：放入你的文件

### 支持的文件格式

| 类型 | 格式 | 存放目录 |
|------|------|---------|
| PDF 文档 | `.pdf` | `raw/pdfs/` |
| 文章/文本 | `.md`, `.txt`, `.html` | `raw/articles/` |
| 音频 | `.mp3`, `.wav`, `.m4a`, `.flac` | `raw/audio/` |
| 视频 | `.mp4`, `.mkv`, `.avi` | `raw/videos/` |
| 电子书 | `.epub`, `.mobi` | `raw/ebooks/` |
| 其他 | `.docx`, `.pptx`, `.csv` 等 | `raw/other/` |

### 选择资料目录

`kb ingest` 扫描传入的目录。省略路径时使用已配置的 `SOURCE_PATH`。日常使用时建议将原始资料目录和工作区分开。切换工作区需设置 `WORKSPACE` 并重启服务，设置页只显示当前路径。

```bash
kb ingest ./examples/portfolio --dry-run
kb ingest ./examples/portfolio
kb status
```

命令行导入可能在 `raw/` 下创建指向源目录的链接。浏览器不会预览工作区外的链接。想在回答里直接核对原文，可以通过「文件管理」上传 Markdown 或纯文本。

### 从 Obsidian 导入

配置好笔记库后，用关键词限定导入范围。先用合成内容验证工作区。

```bash
kb vault seed "阅读笔记" --limit 5
kb vault list
```

`--limit` 控制实际新增的笔记数量，默认最多 5 篇。已有相同内容会跳过。

## 第四步：编译知识库

```bash
kb compile --limit 10
kb status
```

编译会将资料交给配置的生成服务。若编译失败，先核对模型地址、文件解析结果和失败详情。Web 编译历史中的「重试」只处理原批次中仍符合条件的文件。

### 提高编译速度

```bash
# 使用更多并发
kb compile --concurrency 6

# 后台运行大量文件
nohup kb compile > compile.log 2>&1 &
```

### 查看进度

```bash
# 查看当前状态
kb status

# 质量报告
kb quality --report
```

## 第五步：开始查询

### CLI 查询

```bash
# 语义搜索
kb query "注意力机制在 Transformer 中的作用"

# 查看详细输出
kb --verbose query "图书能续借几次？"

# 限制返回数量
kb query "机器学习优化方法" --top-k 5
```

预期输出：

```
🔍 查询: 注意力机制在 Transformer 中的作用

找到 3 个相关结果:

1. [质量: 95] SRC-0001 - 论文-注意力机制.pdf
   📝 注意力机制是 Transformer 的核心组件，通过计算查询(Query)、
   键(Key)、值(Value) 三个向量的点积注意力来实现...

2. [质量: 88] SRC-0015 - Transformer详解.md
   📝 Transformer 架构完全基于注意力机制，摒弃了传统的循环和卷积...

3. [质量: 82] SRC-0008 - 深度学习综述.pdf
   📝 自注意力机制允许模型在处理序列时直接关注任意位置的信息...
```

### Web UI 查询

```bash
# 终端 A：启动 FastAPI
make web-api

# 终端 B：启动 React/Vite
make web
```

打开浏览器访问 `http://127.0.0.1:3000`，你可以：
- 📝 **查询**：语义搜索知识库
- ⚙️ **编译**：可视化管理编译任务
- 📊 **质量**：查看质量仪表盘
- 🕸️ **图谱**：浏览知识图谱

### API 服务

```bash
# 启动 API 服务
kb serve

# 或指定端口
kb serve --port 9000
```

预期输出：

```
🚀 API 服务已启动
地址: http://127.0.0.1:8000
文档: http://127.0.0.1:8000/docs
```

API 调用示例：

```bash
curl --get http://127.0.0.1:8000/api/v1/query \
  --data-urlencode "q=注意力机制" \
  --data "top_k=5"
```

## 进阶使用

### 质量检查与晋升

```bash
# 查看质量报告
kb quality --report

# 单篇质量检查
kb quality --src-id SRC-0001

# 晋升高质量内容到 wiki 层（质量分 ≥ 85）
kb promote SRC-0001 --to wiki

# 推送到 Obsidian
kb promote SRC-0001 --to obsidian
```

### 知识图谱

```bash
# 查看图谱统计
kb graph stats

# 搜索图谱节点
kb graph search "注意力机制"

# 导出图谱
kb graph export -o graph.json
```

### Obsidian 双向同步

```bash
# 从 Obsidian 拉取笔记
kb vault seed "AI 相关"

# 推送高质量内容到 Obsidian
kb vault promote SRC-0001

# 查看同步状态
kb vault list
```

### Docker 部署

```bash
# 启动 API 与 ChromaDB；.env 不存在时也可解析配置
docker compose --profile api up -d --build

# 验证 liveness / readiness
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

## 常见问题

### API Key 相关

**Q: 如何获取智谱 API Key？**

访问 [https://open.bigmodel.cn/](https://open.bigmodel.cn/) 注册账号，在控制台创建 API Key。新用户有免费额度。

**Q: 有免费方案吗？**

有的！使用 OpenRouter 的免费模型：

```bash
export OPENAI_API_BASE="https://openrouter.ai/api/v1"
export MODEL="qwen/qwen-2.5-72b-instruct:free"
export OPENAI_API_KEY="your_openrouter_key"
```

### 编译失败处理

**Q: 编译时报错 `400 error 1301`**

这是 API 内容审核拦截。系统会自动清洗敏感词。如仍遇到，尝试：
1. 检查文件内容是否包含敏感信息
2. 使用其他 API 提供商

**Q: 质量评分总是很低**

打开「质量监控」的「需要核对」，比较原文、摘要和检查意见。确认原始资料完整后，再决定是否重置。批量重置前请核对弹窗中的文件数。

```bash
kb quality --report
kb quality --src-id SRC-0001
```

### 内存不足

**Q: 编译时内存不够怎么办？**

1. 降低并发数：
   ```bash
   export MAX_CONCURRENCY=1
   kb compile
   ```
2. 使用轻量级查询模型：
   ```bash
   export QUERY_MODEL=glm-4-flash
   ```
3. 使用 FAISS 代替 ChromaDB（更省内存）：
   ```bash
   export VECTOR_STORE=faiss
   ```

### 其他问题

**Q: 如何检查环境是否正常？**

```bash
kb doctor
```

**Q: 如何查看完整配置？**

```bash
kb config
```

**Q: 如何查看版本信息？**

```bash
kb version
```
