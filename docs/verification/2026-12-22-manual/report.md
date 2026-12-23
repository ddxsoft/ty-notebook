# 手工功能验证报告（2026-12-22）

## 环境与启动

- 浏览器：Chrome（由桌面自动化新开窗口），全程通过页面控件、文件选择器、原生确认框和键盘操作完成；服务端日志与数据库只用于旁证和确认测试数据清理。
- ZenKB：`http://127.0.0.1:8768`，产品 `2.1.0`，Contract `3.2`，API + worker 在线。
- Taiyi Notebook：`http://127.0.0.1:3000`，FastAPI `http://127.0.0.1:8000`，Celery worker 在线，Ollama `embeddinggemma:latest` 在线，PostgreSQL `5433`、Redis `6380` 在线。
- `8080` 已被一个无响应的 `svchost.exe` 监听占用，因此 Next 前端改用 `3000`；`NEXT_FRONTEND_URL` 本来也是 `http://localhost:3000`。
- ZenKB 启动前已先备份原 SQLite 数据库，再执行 `zenkb migrate`；Taiyi 后端执行 `alembic upgrade head`（`c8d9e0f1a2b3 -> d9e0f1a2b3c4`）。
- 本机环境变量 `NO_PROXY` 同时存在大小写两个副本，其中 `no_proxy` 含 `[::1]`，会导致 httpx 解析异常。后端、Celery 通过进程内环境清理绕过，未修改仓库配置。

## ZenKB 结果

| 模块 | 验证操作 | 结果 |
|---|---|---|
| 登录与状态 | 一次性管理员入口登录；刷新状态；展开“服务状态与首次使用” | PASS：management/retrieval/ingestion 可用；vision_not_selected；OCR 未启用；Worker 心跳正常 |
| 知识库 | 新建“手工验证-20261222”→改名为“手工验证-已改名-20261222”；查看既有 `taiyi` | PASS |
| 导入资料 | 选择本地 Markdown，填标题“手工验证资料”和标签“手工验证,版本A”；任务页刷新并打开任务 | PASS：资料入库任务完成，发布版本成功 |
| 文档元数据 | 编辑标题为“手工验证资料-已编辑”，追加标签“已编辑” | PASS |
| 文档修订 | 上传第二版 Markdown；查看版本下拉、当前版本和历史版本 | PASS：当前版本显示第二版标记；切到历史修订仍显示第一版原文及固定版本号 |
| 检索 | 检索“阴符经 癸度 主要内容”；点击“定位原文”；检索“竹影-9051”；检查引用；标记相关 | PASS：返回 8 条；定位原文进入固定版本高亮片段；第二版新词可检索；引用身份一致；反馈已记录 |
| 任务 | 刷新列表；打开任务详情；查看事件时间线 | PASS：解析、切分、编码、发布阶段可见；历史清理预演和备份均成功 |
| 客户端 | 查看既有 `ty-notebook-m2-local`；创建测试客户端并授权测试库；追加下载原件/显式反馈；轮换密钥；撤销 | PASS：一次性密钥提示；授权版本 1→2；详情勾选状态与能力一致；轮换弹新密钥；撤销后状态“已撤销 · 授权版本 4” |
| 维护 | 刷新服务与代次列表；查看已注册嵌入规格、离线恢复说明；运行历史清理预演；创建不包含模型的一致性备份 | PASS：预演完成“符合条件 0、保护 4、实际回收 0 字节”；备份任务提示“备份已核验” |
| 归档/恢复/删除 | 归档测试库；检索确认隔离；从“已归档的库”恢复；删除测试库并确认清理任务 | PASS：归档后查询“竹影-9051”不再返回测试资料；恢复成功；`delete_collection` 任务 succeeded，测试库从列表消失 |

未执行或未验证的 ZenKB 项目：模型导入/登记、重建索引/激活新代次、远程模型探测、真实历史清理、实际恢复演练、原件下载、密钥复制；未改动既有 `taiyi` 知识库内容。客户端密钥只查看到一次性展示状态，未写入证据文件。

## Taiyi Notebook 结果

| 模块 | 验证操作 | 结果 |
|---|---|---|
| 概览/资料库 | 首页加载；资料搜索“阴符经”；“全部/本地/笔记/ZENKB”筛选；打开 ZenKB 集合配置弹窗并切换“指定本空间集合”查看复选框后取消 | PASS：初始 2 条 ZenKB 资料；搜索 1 条；集合数与状态正常；三态设置 UI 可操作（未保存修改） |
| 上传本地文档 | 选择 Markdown；切回“本地”筛选 | PARTIAL：资料出现且可检索、可阅读；后台转换接口 404（见下） |
| 笔记 | 新建→改标题/正文→保存→刷新→重新打开→删除（确认框） | PASS：刷新后内容存在；删除后 Notes 面板为空 |
| 本地资料问答 | 勾选上传文档；新建会话；问测试值/校验标记 | PASS：多步思考可见；返回“东湖-4729”“桐花-8130”；本地引用 `#1` 可点 |
| 引用抽屉 | 打开本地引用；点击“在阅读器中打开并定位” | PASS：抽屉显示片段/资料 ID；新标签页阅读器暖琥珀高亮命中段落 |
| ZenKB 问答 | 新会话问《阴符经癸度》核心主题 | PASS：出现两次 `Searching ZenKB`、查询/命中 10 条/RRF/耗时胶囊、`zk-1` 等引用；回答覆盖题名、数理、三才、九宫、杀机盗机、奇门 |
| ZenKB 验签 | 点 `zk-1` 引用；在抽屉中打开“在阅读器中打开并定位（L.1）” | PASS：抽屉显示“已验签 · 证据原文”、chunk/revision/相邻片段；新标签页定位并高亮首段 |
| 阅读书库 | 查看继续阅读、筛选、搜索框、导入书籍/网页弹窗 | PASS：导入网页对 `http://127.0.0.1:3000/` 明确拒绝（非公网地址）；书籍弹窗列出 EPUB/PDF/MD/TXT；未提交新书籍或公开网页 |
| 阅读器（本地） | 从引用深链进入；目录切到第 2 章；加书签并打开书签列表；切字号 L/M；进入/退出专注模式 | PASS：章节 2/3、进度 67% 已保存；书签计数 1、可打开列表；字号与专注模式按钮状态正确 |
| 双语翻译 | 翻译设置选 English；切“左右对照”；等待流式翻译；点“校对编辑”改写并保存；观察“已校对” | PASS：首段自动生成英文；校对保存后显示人工译文和“已校对”标记；重新打开后仍保留 |
| 术语/后台任务 | Companion → 术语与任务 → 新增本书专属术语“铜壶→bronze kettle”；翻译设置 → 预翻译全书 → 确认；查看最近任务；翻到下一章看未人工校对的译文 | PASS：任务“已完成，完成 2，跳过 1，失败 0”；下一章译文出现 “The bronze kettle test value is ...”；人工校对段被跳过 |
| Companion 阅读笔记 | 点击“摘录到笔记” | PASS：自动打开阅读笔记，创建“阅读笔记 · sample-zenkb-upload.md”，含原文、人工译文、书名/章节出处，并提示已摘录保存 |
| Companion AI | 在段工具条点“问 AI”；核对引用卡片后提问 | PASS：UI 显示引用预览；回答正确说明段落的验证用途，并结合了人工译文 |
| 播客页 | 初始加载并点击刷新，显示总数/可播放/处理中/列表/播放详情 | PASS（空状态）：初始 0/0/0；后发起后台播客生成但卡在首次模型下载，见下 |
| 团队页 | 查看空间、角色、成员、邀请、角色概览、权限说明 | PASS（只读）：Owner / 24 项 Admin、16 项 Editor、7 项 Viewer；未点击“生成邀请链接”（会写入邀请记录并自动覆盖剪贴板） |

## 发现的问题与观察

### 1. 本地文档转换链路 404（高优先级）

上传测试 Markdown 后，Celery 日志明确记录：

- `POST http://localhost:3000/api/convert-to-blocknote` → `404 Not Found`，随后警告 `document will not be editable`；
- 保存新笔记触发 `reindex_document`，又出现 `POST http://localhost:3000/api/convert-to-markdown` → `404 Not Found`，任务记录 `Failed to convert document ... to markdown`。

代码核对：后端 `app/utils/blocknote_converter.py` 调用上述两个前端路由，但 `ty_web/app/api` 实际只有 `chat/route.ts`。因此上传文档虽然能解析、向量化、问答、阅读，但 BlockNote 可编辑内容/笔记回写索引链路不完整。

### 2. 提取笔记后修改会触发失败的 reindex（同上根因）

阅读笔记“已摘录并保存”在 UI 上成功；后台随后对它调用上述 `/api/convert-to-markdown` 却 404，日志为 `Failed task document_reindex ... succeeded`（任务外层消费成功但实际错误已记录）。这会影响笔记进入知识库索引。

### 3. 上传完成后的列表刷新不同步（低优先级）

Markdown 上传后等待后台任务完成，首页仍为空；切到“本地”筛选后才出现。删除笔记后 Notes 面板立即更新，但 SourcePanel 仍展示已删除笔记及旧计数，直到刷新页面。删除本地文档后，阅读书库仍保留其条目，必须再次“移除”才能从书库消失。

### 4. 顶栏“设置”按钮无响应（低优先级）

首页/阅读页点击齿轮只出现焦点环，没有弹窗或页面变化；`top-bar.tsx` 中该按钮没有 `onClick`。可能是有意占位，但当前用户无法使用。

### 5. 其他观察

- 阅读书库对本地文档的“从书库移除”确认文案仍写“不会删除原始 ZenKB 文档”，对本地文档不准确。
- 点击目录切章节后地址栏仍停留入口 `chapter/block` 参数；刷新后回到入口章节（入口深链的预期行为与目录导航未同步 URL 的边界，建议复核）。
- 播客后台任务状态未反映到播客页“处理中”；该页只在持久化播客记录产生后才会显示，生成期间需手动刷新，且不会显示进行中的任务。

## 播客生成实测（18:41，历史记录，后续见补充验证）

在已完成问答的会话中要求“约 1 分钟中文播客，标题手工验证播客”。模型调用 `generate_podcast`；聊天显示 `Generating podcast / Audio generation started / Processing in background`，任务 ID `c3a2e3f3-2299-4e36-8f30-c514cd61147a`。Celery worker 收到 `generate_content_podcast`，完成 LLM 脚本生成后初始化 Kokoro TTS，并尝试首次下载 `hexgrad/Kokoro-82M`。Hugging Face 的 `.incomplete` 文件持续停在 0 字节约 3 分钟，worker 无 CPU 推进，数据库没有 Podcast 行，播客页刷新后仍是 0 条。因此人工中止了本次测试任务、清除了测试任务的未确认消息与 Redis 活跃标记并重启了 worker；音频播放/下载/删除及音频生成成功路径均未验证。重启后 worker 已 ready，队列为空，服务正常。

## 测试数据与清理

- ZenKB：测试库、测试资料（含两版）已删除；测试客户端已撤销但仍作为“已撤销”记录保留；历史清理预演/备份任务和新建备份保留；既有 `taiyi` 与 `ZenKB 本地调试` 未删除。
- Taiyi：上传的测试 Markdown、两条测试笔记（手工验证笔记、阅读笔记）、阅读书库中的测试条目均已删除；数据库查询 `documents` / `reader_items` / `reader_glossary_terms` 中对应测试数据为 0。测试中新建的 3 个会话（本地问答、伴读、ZenKB 问答/播客请求）因页面无删除入口，改为通过后端 `DELETE /api/v1/threads/{id}` 清理；仅保留原有的两个 `M1 联调会话`。被中止的播客测试无 Podcast 记录、无活跃任务。
- 既有 ZenKB 书籍《阴符经癸度》在书库中的阅读进度受打开/深链测试影响，从验证前的 55% 变为约 1%；内容未改动。
- 证据目录中的 `sample-zenkb-upload*.md` 是本次创建的测试输入，仅作复现材料。

## 证据截图

截图位于本报告同目录，按验证顺序命名：`zenkb-01-status.webp` 到 `zenkb-05-new-revision-search.webp`；`ty-01-local-chat.webp` 到 `ty-11-zenkb-citation.webp`。

## 补充验证：播客生成与播放（19:47–20:10）

### 1. 生成环境的两个阻塞项及处理

- **Kokoro 模型缓存**：首次生成时 Hugging Face 的 327 MB 权重下载只有约 18 KB/s，`.incomplete` 停在 0 字节。已从 ModelScope 官方镜像 `hexgrad/Kokoro-82M` 下载权重和全部 54 个 voices 到 Hugging Face 本地缓存；权重 SHA-256 `496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4` 与 Hugging Face LFS OID 一致。Celery worker 随后以 `HF_HUB_OFFLINE=1` 重启并加载本地缓存。
- **缺中文音素依赖**：首次加载中文 `KPipeline(lang_code="z")` 报 `ModuleNotFoundError: No module named 'ordered_set'`。已在 `ty_backend/.venv` 安装 `misaki[zh]==0.9.4` 的可选依赖：`cn2an 0.5.24`、`jieba 0.42.1`、`ordered-set 4.1.0`、`proces 0.1.7`、`pypinyin 0.56.0`、`pypinyin-dict 0.9.0`。这是环境补齐，未修改应用代码、`pyproject.toml` 或 lockfile；新环境需要把 `misaki[zh]` 和 Kokoro 模型预置一起纳入部署。
- 离线预热：`KPipeline(lang_code="z")` 加载 2.6 秒；用 `zf_xiaoxiao` 合成 3.7 秒 WAV 成功。

### 2. 浏览器手工生成：成功

在主页新建会话并发送短材料生成请求（标题“手工验证播客”，约 30 秒中文播客）。聊天 UI 显示 `Generating podcast / Audio generation started / Processing in background`，随后返回“播客生成任务已提交成功”。

- Celery 任务 `8de12ac8-4ac0-4e12-a05b-8f2013c934aa`，接收至成功约 14.8 秒，`transcript_entries=2`；
- Worker 日志：`Successfully created podcast audio`、`Successfully generated content podcast: 1`；
- 数据库新增 Podcast：`id=1`，标题“手工验证播客”，`file_location=podcasts/0c636e9b-365a-484b-94b4-059a21b65951_podcast.mp3`，创建时间 2026-12-22 19:56:16，文件 86,060 字节。

### 3. 浏览器应用内播放：初次 401，修复后的前端已播放成功

首次打开“播客”页时：总数 1、可播放 1、处理中 0，列表显示“手工验证播客 / 可播放”，但播放控件的播放/进度条/静音按钮全部 disabled，进度停在 0:00。

- 当时后端访问日志：浏览器请求 `GET /api/v1/podcasts/1/audio` 返回 **401 Unauthorized**；
- 未带凭据访问该 URL 返回 401；带有效 Bearer 凭据访问返回 200 `audio/mpeg`；
- 当时根因：旧版 `ty_web/lib/api.ts` 把 `${BACKEND_URL}/podcasts/${id}/audio` 直接赋给 `<audio src>`；原生音频标签不能携带 `getAuthHeaders()` 的 `Authorization: Bearer`，后端音频接口要求 `current_active_user`。截图证据为 `podcast-01-ui-disabled-player.webp`。
- 验证期间前端文件在 20:06 更新：`api.ts` 新增 `fetchPodcastAudioBlob()`（带鉴权请求并返回 Blob），`podcasts-panel.tsx` 改为获取音频 Blob 后用 `URL.createObjectURL()` 赋给播放器，并增加加载、错误重试、下载鉴权与处理中自动轮询；`podcasts_routes.py` 改为 `FileResponse` 以支持 Range。旧 Next 进程随后因内存分配失败退出，清除损坏的 `.next` 缓存并重启后加载到新前端；当前运行的 8000 后端进程仍是旧进程，Range 改动需重启后端才生效，但新的前端 Blob 播放方式已可正常使用。
- **重载后手动检查播放器**：播客页正常渲染，播放控件全部可用；点击播放后标签页标题出现“正在播放音频”，UIA 状态显示暂停按钮，随后进度条从起始推进到 **已播放时间：0:21**，自动结束后按钮恢复“播放”。说明当前页面内播放已成功。截图证据 `podcast-05-fixed-in-app-playback-ended.webp`。

### 4. 音频文件本身有效，可通过带鉴权的请求获取并播放

使用后端凭据获取音频并保存为证据副本 `generated-test-podcast.mp3`，其 SHA-256 与 Worker 写入磁盘的文件相同（`df3abf5ab91920474e133724f2b983787da5afae79e9599f20786a36a59411c5`）：

- `ffprobe`：MP3，24,000 Hz，单声道，21.456 秒；
- `ffmpeg volumedetect`：mean_volume -26.0 dB、max_volume -5.5 dB，不是静音文件；
- 在 Chrome 新标签直接打开证据副本，点击播放后时间从 0:00 → 0:03 → 0:16 → 0:21 并自然结束，播放控件可用。

结论：**补齐环境后，播客可在 Taiyi Notebook 中生成，更新后的前端可在页面内完整播放（0:21 播放结束）；初次的 401 问题已由并发更新后的前端 Blob 鉴权播放解决。**

### 5. 本次保留的测试痕迹

- Podcast `id=1`“手工验证播客”、音频文件和后端 `podcasts/` 文件保留供复查；证据副本为 `generated-test-podcast.mp3`；
- 对应聊天会话 `id=6` 保留；截图证据：`podcast-01-ui-disabled-player.webp`（修复前）、`podcast-03-direct-mp3-playing.webp`、`podcast-04-direct-mp3-ended.webp`（直接播放文件）、`podcast-05-fixed-in-app-playback-ended.webp`（修复后页面内播放至结束）；
- 为补齐环境而修改的只有 `ty_backend/.venv` 内安装包和用户目录 Hugging Face 缓存，本轮未改应用源码；期间其他会话/用户更新了 `ty_web/lib/api.ts`、`podcasts-panel.tsx` 和 `podcasts_routes.py` 等文件。首次 Next 开发进程内存分配失败后已清空 `.next` 并重启，当前 3000 页面正常；Celery worker 当前以 `HF_HUB_OFFLINE=1` 运行。
