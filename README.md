# 意向宝智能体（Intent-Bao Agent）

> 让客户声音照进产品规划

意向宝把客户会议材料（录音、录屏、PDF、纪要）组织成可追溯、可确认的产品规划意向地图：AI 负责"听懂、看懂并建议"，业务负责人负责"确认结论"。全部模型默认在本机运行，企业真实敏感数据不出本机。

> **给新电脑/新成员的最短路径**：先看 [新电脑运行指南.md](新电脑运行指南.md)，本文是完整说明。

## 一、项目能做什么

上传一次会议的音频/录屏和 PPT/PDF 等材料后，系统在后台自动执行 8 个阶段：

文件预检 → 文档解析 → 音轨与转写 → 说话人分离 → 画面与 PDF 解析 → 资料对齐 → 身份辅助匹配 → 意向抽取

最终产出：带原文证据、说话人、五档态度、采用阶段的可确认意向记录，以及客户/技术视角看板与 CSV/Excel/Markdown 导出。

## 二、模型构成（当前推荐配置）

| 用途 | 模型 | 运行方式 | 文件大小 | 从哪来 |
| --- | --- | --- | --- | --- |
| 意向抽取 / 资料对齐 / 身份推荐 / PDF 理解 | Qwen3.5-9B（`qwen3.5:9b`） | Ollama | 下载约 6.6 GB | `ollama pull qwen3.5:9b`，仓库不含 |
| 语音转写（主模型） | Qwen3-ASR-1.7B `Qwen3-ASR-1.7B.Q8_0.gguf` | llama.cpp server | 约 2.1 GB | Hugging Face 手动下载，仓库不含 |
| 语音转写（多模态 mmproj） | `mmproj-Qwen3-ASR-1.7B-Q8_0.gguf` | llama.cpp server | 约 340 MB | 随 `models` 模型包分发（GitHub Releases / 网盘） |
| llama.cpp 运行库 | `llama-server.exe` + CUDA 运行库 | 本地进程 | 约 557 MB | 随 `models` 模型包分发（GitHub Releases / 网盘） |
| 说话人分离（谁说了什么） | FunASR：fsmn-vad + cam++ | Python（FunASR） | 约 31 MB | 随 `models` 模型包分发；缺失时也可从 ModelScope 自动下载 |

> **仓库分工**：GitHub 代码仓库只放代码，不含任何模型文件。本地运行所需的
> llama.cpp / mmproj / FunASR（共约 900 MB）统一打成 `models-<版本>.zip`，
> 通过 [GitHub Releases](https://github.com/koukeyu1-code/intent-bao-agent/releases)
> 分发（当前版本见下方 5.1）；`qwen3.5:9b` 与 2.1 GB 的 ASR 主模型仍需各自
> 单独安装（见 5.2）。

可选：Tesseract OCR（含简体中文 `chi_sim` 语言包），用于录屏关键帧文字识别；没有它视频画面 OCR 会跳过，不影响其他链路。

> **为什么用 9B 而不是 27B**：9B（Q4）占用约 6.6 GB 显存，16 GB 显卡可完整放下，实测生成速度约 90+ token/s；27B 模型文件约 18 GB，16 GB 显存放不下会被挤到 CPU，速度大幅下降。意向抽取质量经真实长会议验证可满足使用。更早文档中的 `qwen3.6-27b` 方案已弃用，无需再导入。

## 三、目录结构

```text
app/                前端（React / Next.js + TypeScript）
server/             后端（FastAPI + SQLite + SQLAlchemy），依赖 server/requirements.txt
models/             本地模型与运行库（仓库只保留说明文件，模型本体随发布包分发）
  qwen3-asr/        Qwen3-ASR：放置说明 + 主 GGUF / mmproj（模型包外部分发）
  llama.cpp/        llama-server 运行时与 CUDA 库（模型包外部分发）
  funasr/           FunASR 说话人分离模型（模型包外部分发）
  ffmpeg/bin/      可选的本地 FFmpeg / FFprobe；也可安装到系统 PATH
  ollama/           旧 27B Modelfile（已弃用）
samples/            演示素材
scripts/            安装/启动/停止/ASR 服务脚本
runtime/            运行期目录（日志、pid，自动生成，Git 忽略）
docs/               开发方案、开发文档、测试报告、开题报告
```

## 四、环境要求

- Windows 10/11（脚本为 PowerShell）或 macOS 12+ / Apple Silicon（脚本为 Bash）
- Python 3.11+（建议 3.12，Windows 安装时勾选 **Add to PATH**）
- Node.js 22.13+ 与 pnpm（`npm install -g pnpm`）
- FFmpeg / FFprobe（安装脚本可自动用 winget 安装）
- 意向模型服务：Ollama（[下载](https://ollama.com/download)）或本地 OpenAI 兼容服务（例如 LM Studio，二选一）
- Git（用于克隆代码仓库）
- NVIDIA 显卡建议 8 GB 显存以上，16 GB 体验最佳；无显卡可运行但速度慢
- 硬盘剩余空间建议 ≥ 20 GB（依赖 + 全套模型）

## 五、从零跑通（新电脑）

### 5.1 获取代码与模型运行包

代码仓库不包含模型文件，先克隆代码：

```powershell
git clone --branch version-4.0 https://github.com/koukeyu1-code/intent-bao-agent.git
cd intent-bao-agent
```

再从 **GitHub Releases** 下载当前版本的
[models-0.1.0.zip](https://github.com/koukeyu1-code/intent-bao-agent/releases/download/v0.1.0/models-0.1.0.zip)
（含 llama.cpp 运行库、Qwen3-ASR mmproj、FunASR 模型，约 590 MB），
解压到项目根目录，使目录结构形如：

```text
models/
  qwen3-asr/mmproj-Qwen3-ASR-1.7B-Q8_0.gguf
  llama.cpp/llama-server.exe
  funasr/models/...
```

检查关键文件存在且大小正常（不是几百字节的空文件）：

```powershell
Get-Item models\llama.cpp\llama-server.exe | Select-Object Length
Get-Item models\qwen3-asr\mmproj-Qwen3-ASR-1.7B-Q8_0.gguf | Select-Object Length
```

`llama-server.exe` 可以是约 9 KB 的正常启动器，需要同目录的 `llama-server-impl.dll`、
`llama.dll`、`ggml*.dll`、`mtmd.dll` 等运行库；不要仅凭 EXE 较小就判断模型包损坏。
GGUF 主模型和 mmproj 则应分别约 2.17 GB、356 MB，且文件开头为 `GGUF`，不能是下载错误网页或 Git LFS 指针。

如果暂时没有模型包，代码仍可启动并体验"模拟分析"界面；真实语音转写需先补齐模型包。

### 5.2 安装两个仓库外的模型

**（1）意向抽取大模型（Ollama）**

```powershell
ollama pull qwen3.5:9b
ollama list   # 应看到 qwen3.5:9b
```

使用 LM Studio 等本地 OpenAI 兼容服务时，可跳过 Ollama 安装，在该服务中下载并加载意向模型、启动 API；配置方式见 5.5。

**（2）ASR 主模型（2.1 GB，仓库放不下）**

任选一种方式，把文件下载到 `models/qwen3-asr/`：

```powershell
# 方式 A：huggingface-cli
pip install -U "huggingface_hub[cli]"
huggingface-cli download Qwen/Qwen3-ASR-1.7B-GGUF Qwen3-ASR-1.7B.Q8_0.gguf --local-dir models\qwen3-asr
```

或浏览器打开 [Qwen/Qwen3-ASR-1.7B-GGUF](https://huggingface.co/Qwen/Qwen3-ASR-1.7B-GGUF)，下载 `Qwen3-ASR-1.7B.Q8_0.gguf` 后放到 `models/qwen3-asr/`。

放置后应形如：

```text
models/qwen3-asr/
  Qwen3-ASR-1.7B.Q8_0.gguf            ← 手动下载
  mmproj-Qwen3-ASR-1.7B-Q8_0.gguf     ← 模型包解压后得到
  !下载模型到此处.txt
```

### 5.3 安装依赖

双击 **首次安装依赖.bat**，脚本会自动：

1. 创建后端 Python 虚拟环境 `server/.venv`；
2. 安装 PyTorch（优先 CUDA 版，失败自动回退 CPU 版）及后端依赖；
3. 安装前端依赖（pnpm install）；
4. 缺失时通过 winget 安装 FFmpeg；
5. 检查 Ollama、Tesseract、模型文件并给出警告。

也可以手动执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1
```

**macOS（Apple Silicon）**：先安装系统组件，再运行 Bash 版脚本（行为与 Windows 版一致：
创建 `server/.venv`、安装 PyTorch（macOS 版自带 MPS 加速）与后端依赖、`pnpm install`，并检查
Ollama / llama-server / 模型文件）：

```bash
brew install python@3.12 node pnpm ffmpeg llama.cpp   # 关键帧 OCR 另需：brew install tesseract tesseract-lang
scripts/setup-local.sh
```

### 5.4 启动

先确认媒体工具可运行。未安装系统 FFmpeg 时，可从 [FFmpeg 官网列出的 Windows 构建](https://ffmpeg.org/download.html#build-windows)
下载完整包，将两个真实程序放到 `models/ffmpeg/bin/`。后端支持自动查找这个目录：

```powershell
models\ffmpeg\bin\ffmpeg.exe -version
models\ffmpeg\bin\ffprobe.exe -version
```

仅有文件名并不代表安装成功；若 `.exe` 实际是下载失败的 JSON/HTML 文本，需重新获取完整包。
FFmpeg 用于音轨提取、切片与抽帧，FFprobe 用于时长和时间轴探测，两者都需准备好。

双击 **启动意向宝.bat**，或执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
```

脚本会依次拉起：

| 服务 | 地址 |
| --- | --- |
| ASR 语音服务（llama.cpp） | http://127.0.0.1:8099 |
| 后端（FastAPI） | http://127.0.0.1:8000/docs |
| 前端 | http://localhost:3000 |

首次启动前端需要 1~2 分钟编译页面。启动窗口若显示黄色警告"未找到 ASR 模型"，说明 5.1/5.2 的文件没放齐。

停止服务：双击 **停止意向宝.bat**（或 `scripts\stop-local.ps1`）。

macOS 上启动用 `scripts/start-local.sh`（或双击 **启动意向宝.command**），三个服务的地址与上表一致；
停止用 `scripts/stop-local.sh`（或 **停止意向宝.command**）。可选参数：`--no-browser`、
`--backend-port`、`--frontend-port`、`--asr-port`。macOS 的 ASR 运行时来自 Homebrew 的
`llama-server`（`brew install llama.cpp`），模型 GGUF 文件与 Windows 通用，放在相同位置即可。

前端端口会随启动器传给后端。默认端口和启动器当前记录的前端端口均支持同机的 `localhost`、`127.0.0.1` 来源。macOS 补启单个服务会保留其他服务的运行记录。停止脚本先核对进程的启动时间、项目和端口参数，再等待最多 10 秒正常退出。

### 5.5 首次登录与模型配置

代码仓库不包含默认密码。首次启动后，凭据生成在：

```text
server/data/config/initial-login-credentials/
  admin.txt    系统管理员
  planner.txt  产品规划用户
```

用其中账号登录 http://localhost:3000 后，进入 **模型设置** 页，填写并点击“测试并保存”：

| 配置项 | 值 |
| --- | --- |
| 模型提供方 | 本地 Ollama |
| Ollama 地址 | `http://127.0.0.1:11434` |
| 模型名称 | `qwen3.5:9b` |
| ASR 提供方 | llama.cpp |
| ASR 地址 | `http://127.0.0.1:8099` |
| ASR 模型名称 | `qwen3-asr` |

保存后请把临时凭据文件保存到密码管理器并删除。若忘记密码，双击 **重置意向宝登录密码.bat**。

也可使用已支持的**本地 OpenAI 兼容服务**（例如 LM Studio）：选择相应提供方，填写实际运行的地址
（LM Studio 常用 `http://127.0.0.1:1234`）及其 `/v1/models` 返回的模型 ID。
此模式的模型由该服务管理，不必放进本项目 `models/`，也不要求同时安装 Ollama；仍需启动对应服务并测试连接。
ASR 是独立配置：本项目启动脚本固定使用 `http://127.0.0.1:8099`，旧配置若保存了 `8081`，请在模型设置页改为实际地址后保存。
更新代码只更正新配置的默认值，不会覆盖已有模型设置。

## 六、页面使用流程

1. 模型设置中确认意向模型与 ASR 均显示"已连接"；
2. 新建会议资料包：选项目/客户，填会议标题、日期、数据级别，可先添加参会人；
3. 支持单独上传有文字的 PDF，也可同时选择录音、录屏、PDF 和人工纪要。录音或转写稿没有配套 PDF 或录屏时，负责人可在创建时填写原因。已有资料包可在详情中填写原因并直接启动分析。
4. 启动分析后可在资料包页查看八个阶段。收到引文来源复核提示时，在资料包详情的“意向抽取”阶段对照候选原件位置，选定来源后生成待确认草稿。
   - 分析中只刷新当前批次的进度，结束后更新看板和业务数据。正在分析的资料包不能重复启动。详情中可以停止分析，结束后可直接进入本场核对或选择重新分析。
   - `GET /api/meeting-packages/{package_id}/tasks` 不带参数时返回全部历史，传 `latest_only=true` 只读最新批次，传 `analysis_run_id` 优先读取该资料包内的指定批次。
5. 分析完成后进入“说话人校验台”。选择本场的一位说话人，可对照各段转写，点击播放该段录音或录屏原声，再填写姓名、角色、组织和职能。后台刷新时会保留已编辑的字段，勾选核对后提交。只有字幕或无法定位原件的片段仍可按文字核对。
   - 所有引文均须与原件逐字匹配。出处有多个候选时须人工复核。若本轮模型给出的意向全部未通过校验且没有可复核的来源，任务显示失败，上一轮有效草稿仍保留。部分未通过时，详情会列出未生成草稿的数量。
   - 正文行首署名与本场名册唯一匹配且职能一致时，系统直接推荐该参会人。原文同时标出角色和姓名时，可从本场唯一匹配的名册记录补齐缺失的职能。所有推荐仍需人工确认。确认后可连续核对本场其他说话人。
6. 再到“意向确认台”逐条核对 AI 草稿的原文引用、技术、职能、五档态度、采用阶段，填写复核理由后确认。低置信度或历史冲突需逐条复核。批量操作只处理当前筛选范围内已勾选的意向，支持同一筛选下跨页勾选。
   - 可按客户、项目、技术、人员或引文检索，用“确认并看下一条”连续复核。每条单独填写理由。批量提交前会检查同场同一采用范围的阶段是否一致，冲突时需先人工核定并修改。
7. 在客户或技术视角看板查看正式意向，点击证据可看到人工确认的态度，包括“未知”。从历史页打开证据时，抽屉显示所选版本当时的结论。资料包详情页可导出 CSV、Excel 和 Markdown，正式结论附该版本的平台、采用阶段和本包来源引文及位置。缺少历史依据的字段留空。
   - 在“证据下钻”中，管理员和普通用户可点击“试听原音”核对所引录音或录屏，也可点击“查看 PDF 第 N 页”放大核对原文。预览只读取该条证据的音频片段（最长 60 秒）或所引单页（PNG 长边不超过 1600 像素）。关闭抽屉会停止试听并释放预览。
   - 只读账户仅可查看摘录。源自字幕、缺失原件、分析批次不明或原件校验不通过时，抽屉会说明原因。历史证据只按当时的来源定位，不会借用同场其他原件或最新分析结果。
8. 竞争看板按技术、客户、有效平台、项目和职能比较。双方都有明确态度，且较高一方至少为 4 档时才计为优势。单方记录可查看，缺少对照的职能会单独提示。

演示素材在 `samples/`：`three_speakers.wav`（三说话人录音）、`test_audio_tangpoems.mp3`（单人朗读）、`test_screen_recording.mp4`（含语音的演示录屏）、`test_real_chinese_doc.pdf`（中文样例 PDF）。

同包全部录音和录屏分别处理，并保留各自来源和时间轴；不同文件、不同分析轮次不会因同名说话人标签自动合并。
人工拆分说话人仅迁移原文和时间证据能明确归属的意向，来源不确定时会拒绝拆分。
亮点规格支持新增、修改和清空。模型设置的清除密钥操作独立于未保存表单，仅清除当前后端进程的密钥；环境变量配置的密钥会在重启时重新加载。
注销请求失败也会退出本地业务页面。CSV/XLSX 导出将可能被解释为公式的证据写为文本，原始证据仍保留在数据库。

评测默认使用最近成功分析轮次的 AI 原始预测，通过评测 API 的 `analysis_run_id` 可重评指定的成功批次。相同引文按一对一配对，分别统计字段不一致、漏检和多抽。四字段准确率以全部金标为分母，核对技术、职能、态度和采用阶段。未知误判率以态度未知的金标为分母，未知漏检单列。

自动证据链覆盖率以全部金标为分母，统计匹配后能从模型自动定位的证据查回本包原件和对应位置的记录。报告另外列出人工选源后可追溯、待选来源及证据无效的记录。现有五列金标没有人工指定的原件位置，无法据此判定模型是否选中了标注人预期的那次发言。

## 七、手动执行命令（不用 .bat）

```powershell
# 安装依赖
powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1

# 启动
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1

# 停止
powershell -ExecutionPolicy Bypass -File scripts\stop-local.ps1

# 重置登录密码（admin 或 planner）
cd server
powershell -ExecutionPolicy Bypass -File "..\重置意向宝登录密码.bat"
```

macOS（Bash）等价命令：

```bash
# 安装依赖
scripts/setup-local.sh

# 启动（可加 --no-browser）
scripts/start-local.sh

# 停止
scripts/stop-local.sh

# 重置登录密码（admin 或 planner，--generate 生成强密码）
scripts/reset-password.sh admin --generate
```

## 八、测试

```powershell
# 后端（在 server 目录）
.venv\Scripts\python.exe -m pytest -q

# 前端（在项目根目录，需 Node；会先构建再跑测试）
npm test

# 本地前端和 Cloudflare 模板分别做类型检查
pnpm run typecheck
```

`tsconfig.json` 与 `tsconfig.cloudflare.json` 分离浏览器/Workers 全局类型；Cloudflare 检查覆盖 `worker/`、`db/`、`examples/d1/`。
`worker/worker-configuration.d.ts` 由现有 Wrangler 生成。改变 `wrangler.types.jsonc` 后，运行 `pnpm run types:cloudflare` 再检查；该配置仅用于类型生成，不用于部署。
后端 pytest 自动用进程专属的临时数据目录覆盖继承的 `INTENT_BAO_DATA_DIR`，并清除继承的 `INTENT_BAO_DATABASE_URL`。同时运行多个 pytest 进程时，请为每个进程指定独立的 `--basetemp`。

## 九、常见问题

| 现象 | 处理 |
| --- | --- |
| 启动提示未找到 ASR 模型 / ASR 服务不可用 | 检查 `models/qwen3-asr/`、`models/llama.cpp/` 文件是否齐全（5.1/5.2），补齐后重新启动 |
| 页面一直显示"模拟分析" | 意向模型服务未启动，或模型设置没保存成功；启动所选 Ollama / 本地 OpenAI 兼容服务后重测 |
| `ollama pull` 很慢或失败 | 先 `ollama pull` 小模型确认网络，再重试；也可设置 `OLLAMA_HOST` 等常规环境变量 |
| 登录无默认密码 | 查看 `server/data/config/initial-login-credentials/` 或重置密码 |
| 前端/后端端口被占用 | 停掉占用 3000/8000/8099 的进程后重启 |
| Windows 下直接 `npm start` 页面缺少脚本或样式 | 当前 vinext 0.0.50 预构建静态资源路径存在 Windows 兼容问题；本地请使用 `启动意向宝.bat`，该脚本运行已验证的 dev 服务 |
| `models/` 目录缺失或文件很小 | 未下载/解压模型包，从 GitHub Releases / 网盘获取后放回根目录 |
| 无 NVIDIA 显卡或显存 < 8 GB | 仍可运行但慢；可把上下文调小（见下方"可选调优"） |
| 说话人分离结果为空 | 确认已安装 FunASR 且网络可访问 ModelScope（缺失模型会自动下载一次） |

### 可选调优：上下文窗口

默认预算按 `num_ctx=32768` 计算。可在启动前设置环境变量：

```powershell
$env:INTENT_BAO_LLM_NUM_CTX = "16384"
启动意向宝.bat
```

Ollama 请求会携带这个值。OpenAI 兼容服务的实际上下文必须在模型服务中设置，环境变量不会替 LM Studio 重新加载模型；两侧应保持一致。
程序按完整提示、材料、主数据、结构约束、格式回退提示和输出预留保守估算 token，并分批处理超长单项；估算不是服务端精确 tokenizer，服务端仍拒绝时会显示明确的上下文错误。

其他可选环境变量（macOS 的 `scripts/start-local.sh` 已默认分别设为 10240 / 60）：

- `INTENT_BAO_LLM_MAX_OUTPUT_TOKENS`：意向模型单次生成输出上限（默认 2048）。长会议的"身份辅助匹配/意向抽取"单批 JSON 较大时调大，可避免"达到输出上限"截断。
- `INTENT_BAO_ASR_TIMEOUT_SECONDS`：ASR 单次转写等待上限（默认 180）。非语音段（配乐/转场）会让 ASR 迟迟不返回，调小可加快这类片段的"置空跳过"。

## 十、仓库分工与发布说明（方案 B）

- **代码仓库只放代码**：`models/llama.cpp/`、`models/funasr/`、ASR 的两个 GGUF、
  旧 `models/ollama/` 均已在 `.gitignore` 排除，任何人不得 `git add -f` 强行加入。
- **模型运行包**：发布新版本时，把本地 `models/llama.cpp`、
  `models/qwen3-asr/mmproj-Qwen3-ASR-1.7B-Q8_0.gguf`、`models/funasr`
  打成 `models-<版本>.zip`（约 900 MB）作为 GitHub Release 附件，或放网盘并把
  地址写进 README。打包命令（在项目根目录执行，输出放到仓库外）：

  ```powershell
  tar.exe -a -c -f D:\release\models-0.1.0.zip `
    models/llama.cpp `
    models/qwen3-asr/mmproj-Qwen3-ASR-1.7B-Q8_0.gguf `
    models/funasr
  ```
  归档内必须保留 `models/` 和各子目录层级，解压后直接得到项目根目录的 `models/`；不要把模型文件压平，也不要多套一层 `models-0.1.0/`。
- **仍需单独安装的模型**：`qwen3.5:9b`（Ollama）与
  `Qwen3-ASR-1.7B.Q8_0.gguf`（Hugging Face，约 2.1 GB）。
- `server/data/`（数据库、上传文件、初始凭据、模型设置）、`node_modules/`、`.venv/`、`runtime/` 均已被 `.gitignore` 排除，不会提交。

## 十一、当前边界与已知缺口

- 说话人分离为声纹聚类（FunASR），不建立跨会议声纹库；同一说话人被停顿切成多段可正确归组。
- ASR 长会议按不超过 30 秒的窗口处理；短片段失败时仅在不跨入相邻说话人发言的范围内补充上下文重试。重试后仍为空或被 ASR 判为音频过短的片段保留原时间范围，正文置空，继续处理其余片段与后续阶段。
- 资料包详情显示“未识别置空”数量，并可展开查看材料、时间和原因。空正文不用于身份匹配、资料对齐或意向抽取，不自动认定为静音，也不编造内容；全包没有任何可用正文时，相应模型阶段标为不适用。
- 成功转写块立即保存在 `server/data/temp/asr-checkpoints/`。重跑在文件内容、模型配置、热词和分段边界一致时复用成功块，仅重新请求缺失/未识别块；空占位不写入成功缓存，旧版本未保存的结果无法恢复。
- 原始产物 API `/api/analysis-runs/{run_id}/artifacts` 返回轮次 `status`、`artifacts_available` 和错误原因；未成功完成或请求取消的轮次返回空产物列表，避免把多文件处理中的部分结果当作完整证据。
- ASR 服务连接、超时、响应格式、切片或文件读取等基础故障仍会明确报错；连续基础故障会提前结束并记录错误类别、材料和时间范围。空正文不计入连续基础故障，不阻断整场分析。
- “资料对齐”过滤空正文，保留每个转写片段与全部页面、关键帧的候选配对。Ollama 和 OpenAI 兼容适配器按实际上下文分批，每批最多 16 个片段、128 个配对。模型使用批内短编号，保存时按类型还原原件 ID。其他未声明批次容量的适配器沿用每批最多 4 个片段、8 个候选的限制。每次请求保留 2048 token 输出预算。仅遇到输出耗尽（`finish_reason=length`）时二分重试，每个原始批次含首次最多请求 7 次，共享 480 秒耗时上限。
- 对齐重试仍失败时保留已成功的关系，记录未完成对齐的材料、片段时间和原因，继续身份辅助匹配及意向抽取。详情显示“已完成，有未对齐项”和受影响片段数，可展开核查；这些片段也可能已与部分资料成功匹配，未完成的关系不作为证据。正常返回零条关系不算错误，无可对齐材料则标记不适用。程序或数据库异常仍按失败处理，取消请求仍结束任务。
- PDF 重跑只使用当前轮解析页，保留历史页用于追溯。同一文件同一位置的重复输出去重，不同文件的相同原文保留各自来源。
- 关键帧 OCR 对演示级字号效果良好，小字号正文识别率有限。
- 重试会新建分析轮次并复用有效 ASR 缓存，其它模型阶段仍重新运行。重启会将未结束任务明确标为失败，保留已完成阶段和中断原因。
- 前端按后台终态持续观察任务，断网后恢复查询，详情关联最新会议数据；模型请求展示批次、耗时和重试状态，并有总耗时上限。会议转写全文浏览为后续增强项。
- `retention_days` 保存期限已建模，尚无自动清理任务。
