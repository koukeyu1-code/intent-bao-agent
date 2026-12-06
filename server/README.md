# 意向宝智能体 MVP 后端

本目录实现《05-意向宝智能体软件开发方案》的首版后端闭环：

- 本地多角色权限 FastAPI + SQLite；
- 会议资料包、材料上传、持久化阶段任务；
- 身份推荐超时或模型返回无效结果时保留已抽取的意向，任务带警告完成，待核对的说话人仍可人工校验；
- AI 原始意向观察与人工确认后的正式职能状态分层；
- 客户技术采用阶段与正式状态追加版本；
- 看板和历史按来源资料包展示数据属性，证据和 Markdown 导出标注所属资料包的属性；
- 自动初始化清晰标识的真实感模拟数据；
- 模型供应商适配器边界，默认 `mock`，可切换到回环地址上的本地 Ollama；
- 本地 Ollama 模型读取、连接测试、结构化输出校验和可追溯文本意向草稿。
- 管理员 Excel 预检／发布技术所属的平台二、三级菜单；
- 意向字段与平台草稿在同一事务内保存，避免部分更新；
- 分类型上传限额、资料包总量／磁盘余量保护和 DOCX 解压安全校验。

本版本不声称真实模型达到 85% 准确率。正式状态仍必须由产品规划负责人确认。

## 安装与启动

在 `server` 目录中执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload
```

打开：

- API 健康检查：<http://127.0.0.1:8000/api/health>
- Swagger：<http://127.0.0.1:8000/docs>
- OpenAPI：<http://127.0.0.1:8000/api/openapi.json>

默认数据写入：

```text
server/data/
  config/model-settings.json
  database/intent_bao.db
  projects/<project-id>/<package-id>/source/
  logs/
  temp/
```

上传接口不会把物理文件路径返回前端；证据通过受控 API 访问。
`model-settings.json` 只保存提供方、地址和模型名。API Key 只保存在当前后端
进程内存中，不写入配置文件或业务数据库。

## 主要 API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST/GET | `/api/auth/login`、`/api/auth/me` | 获取 Bearer 会话并读取当前用户 |
| GET/PUT | `/api/model-settings` | 查询或保存当前模型配置；密钥只写不读 |
| POST | `/api/model-settings/test` | 测试本地 Ollama 和所选模型 |
| POST | `/api/model-settings/models` | 读取本地 Ollama 已安装模型 |
| GET | `/api/bootstrap` | 首页一次性初始化数据 |
| GET/POST | `/api/meeting-packages` | 查询或创建会议资料包 |
| POST | `/api/meeting-packages/{id}/files` | 上传材料 |
| POST | `/api/meeting-packages/{id}/analyze` | 使用当前活动适配器同步生成 AI 草稿 |
| GET | `/api/meeting-packages/{id}/tasks` | 查询分阶段任务进度 |
| GET | `/api/speakers?package_id=...` | 查询说话人 |
| PATCH/POST | `/api/speakers/{id}/confirm` | 带版本号校验说话人 |
| GET | `/api/intent-observations` | 查询 AI 原始观察 |
| PUT | `/api/intent-observations/{id}/review-draft` | 原子保存人工建议和平台草稿 |
| POST | `/api/intent-observations/{id}/confirm` | 人工确认并生成正式状态版本 |
| GET | `/api/formal-intent-statuses` | 查询正式职能状态 |
| GET | `/api/dashboard/summary` | 看板摘要 |
| GET | `/api/dashboard/technology-matrix` | 技术视角矩阵 |
| GET | `/api/dashboard/customer-matrix` | 客户视角矩阵 |
| GET | `/api/history` | 正式状态历史 |
| GET | `/api/evidence/{id}` | 证据详情 |
| GET | `/api/master-data` | 客户、技术、平台、项目、职能和别名 |
| GET | `/api/platform-taxonomy` | 查询技术及平台二、三级菜单和具体平台 |
| POST | `/api/taxonomy/import/preflight` | 管理员预检 Excel，不写数据库 |
| POST | `/api/taxonomy/import/commit` | 管理员发布预检通过的菜单版本 |

所有列表返回 `{"items": [...], "total": n}`。更新和确认接口携带 `version`，
版本过期时返回 HTTP 409，避免旧页面覆盖新结果。

当前 Ollama 分支能读取 TXT、MD、SRT、VTT、DOCX 和资料包备注。录音、录屏
与 PDF 仍需后续 ASR/OCR/视觉组件；系统不会把未解析材料伪装成模型结果。

## 测试

```powershell
python -m pytest -q
```

测试使用临时 SQLite 数据库和临时文件目录，不修改正式演示数据。

## 本地数据与保留期限

macOS 数据目录由当前系统用户持有，启动时移除根目录的扩展 ACL 并将权限设为 `0700`。转码生成的整轨和切片在每份录音处理结束后删除；服务重启时会清理已结束任务遗留的音轨。原始上传材料仍在资料包目录中。

ASR 断点供重试复用。服务启动时会清理连续 30 天未使用的断点目录中的缓存文件。每次数据库升级通过校验后，自动轮换该数据库生成的迁移备份，保留最近 3 份；单独保存的人工备份可使用其他名称。

## 数据库迁移

应用启动和密码重置前会自动执行 Alembic 升级。已有 SQLite 数据库如需升级，
系统会先在同级 `backups/` 目录创建一致性备份；迁移或结构校验失败时恢复备份并
停止启动，避免带着不完整结构继续运行。仍可在维护窗口手动执行：

```powershell
python -m alembic upgrade head
```

建包接口支持可选字段 `client_request_id`。同一项目中，并发提交或超时重试时复用同一个键会返回同一份资料包。升级前若已有同键重复包，系统将原键保留给最早创建的包（时间相同按 ID 排序），清除其他重复包的重试键。所有历史资料包、附件及参会人均保留。

升级旧库时，系统会合并同一菜单中因大小写不同而重复的规格值和平台，并更新业务记录里的平台引用。如果同一平台因此有两条当前正式记录，按生效日期、确认时间选出当前记录，历史版本仍可追溯。

在“尺寸&分辨率 × 刷新率”菜单中，平台的尺寸以英寸数值保存，分辨率使用菜单中的 FHD、QHD、UHD 缩写。例如，27QHD 对应 27 英寸和 QHD。数据库升级和重复导入会补齐缺失字段，并保留已有人工值及停用状态。

同一资料包再次分析成功后，查询和导出使用本轮草稿，同时保留已有的人工确认记录。重跑的资料校验失败时，正在运行的任务及其资料包状态保持原样。

同一资料包同时只能有一个活动分析任务。普通分析请求复用正在运行的同模型任务。另一模型仍在运行时返回 409。强制重跑和重试会在同一事务中替换旧任务。同一轮替换的重复请求复用新任务，每个任务只允许一个后台处理进程认领。最近成功任务的模型和材料清单都相同时可以复用结果。升级前未记录材料清单指纹的历史任务在下次分析时重新计算一次。分析中及已确认的资料包上传返回 409。

同一条意向被同时确认时，先提交的请求生效，过期版本返回 409。正式职能状态和采用阶段按各自业务键各保留一个当前版本。旧库若存在多个当前版本，升级时依次按生效日期、版本号和确认时间选出当前记录，保留全部历史行。

进入多人/生产部署前，仍应冻结初始元数据迁移、补齐逐版升级演练，并评审是否
切换 PostgreSQL。
