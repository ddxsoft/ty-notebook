# Web 界面重构（基于现有后端 API）

## 目标
- 以前端重构为主线，界面风格与交互升级
- 明确“搜索空间/资料/笔记/对话”的真实后端能力边界
- 让 UI、信息架构与 API 一一对应，减少“设计存在但接口缺失”的落差

## 后端 API 速览（/api/v1）
- 认证与用户: `/auth/jwt/*`、`/auth/*`、`/auth/google/*`、`/users/*`、`/verify-token`
- 搜索空间: `GET/POST /searchspaces`、`GET/PUT/DELETE /searchspaces/{id}`
- 文档/资料: `POST /documents/fileupload`、`GET /documents`、`GET /documents/search`、`GET /documents/type-counts`、`GET /documents/{id}`、`GET /documents/{id}/raw`、`PUT /documents/{id}`、`DELETE /documents/{id}`、`GET /documents/by-chunk/{chunk_id}`
- 笔记与编辑器: `POST /search-spaces/{id}/notes`、`GET /search-spaces/{id}/notes`、`DELETE /search-spaces/{id}/notes/{note_id}`、`GET /search-spaces/{id}/documents/{document_id}/editor-content`、`POST /search-spaces/{id}/documents/{document_id}/save`
- 对话线程与消息: `GET /threads`、`GET /threads/search`、`POST /threads`、`GET /threads/{thread_id}`、`GET /threads/{thread_id}/full`、`PUT /threads/{thread_id}`、`DELETE /threads/{thread_id}`、`POST /threads/{thread_id}/messages`、`GET /threads/{thread_id}/messages`
- 流式聊天与附件: `POST /new_chat`（SSE） 、`POST /attachments/process`
- Podcast: `GET /podcasts`、`GET /podcasts/{id}`、`DELETE /podcasts/{id}`、`GET /podcasts/{id}/stream|audio`、`GET /podcasts/task/{task_id}/status`
- 日志与任务: `POST/GET/PUT/DELETE /logs`、`GET /logs/search-space/{id}/summary`
- RBAC 与团队: `GET /permissions`、`/searchspaces/{id}/roles`、`/searchspaces/{id}/members`、`/searchspaces/{id}/invites`、`GET /invites/{invite_code}/info`、`POST /invites/accept`、`GET /searchspaces/{id}/my-access`

## 注意事项（必须在前端体现）
- 路径命名存在两套风格: `searchspaces` 与 `search-spaces` 混用
- 资料导入仅有 `fileupload`，暂不存在“URL 导入/粘贴文本”的正式接口
- 笔记编辑使用 BlockNote JSON 保存，不是纯文本字段
- 聊天消息持久化依赖 `threads` 与 `messages` 端点

## 信息架构（新版）
- 顶部: 品牌 + 搜索空间切换 + 全局搜索 + 导航（首页/播客/团队）
- 左侧资料库: 文档列表、筛选、检索、上传
- 中间对话区: 线程选择、建议提示、聊天流、输入区
- 右侧笔记区: 笔记列表、标题与正文编辑、保存
- 独立路由页: 播客管理、团队权限（共享主壳，独立路由页面）

## 路由与入口
- `/` 首页：三栏主界面（资料库/对话/笔记）
- `/podcasts` 播客管理：列表 + 详情播放/下载/删除
- `/team` 团队权限：成员/角色/邀请列表 + 生成邀请码

## 关键页面状态
- 空搜索空间: 显示创建引导
- 空资料库: 显示上传引导
- 已有资料无对话: 显示建议提示 chips
- 资料上传中: 在资料项显示“处理中”与最近日志摘要
- 笔记编辑中: 显示保存状态与上次保存时间
- 线程切换: 拉取历史消息并替换聊天视图
- 播客处理中: 列表显示“处理中”，详情不可播放
- 团队无邀请: 右侧邀请卡片展示空态说明

## UI 到 API 的映射
- 搜索空间列表/切换: `GET /searchspaces`
- 创建搜索空间: `POST /searchspaces`
- 资料列表与筛选: `GET /documents` + `document_types`
- 资料检索: `GET /documents/search?title=...`
- 资料上传: `POST /documents/fileupload`
- 资料详情: `GET /documents/{id}/raw`
- 资料删除: `DELETE /documents/{id}`
- 笔记列表: `GET /search-spaces/{id}/notes`
- 新建笔记: `POST /search-spaces/{id}/notes`
- 打开笔记: `GET /search-spaces/{id}/documents/{document_id}/editor-content`
- 保存笔记: `POST /search-spaces/{id}/documents/{document_id}/save`
- 对话线程列表: `GET /threads?search_space_id=...`
- 创建线程: `POST /threads`
- 加载线程: `GET /threads/{thread_id}`
- 流式对话: `POST /new_chat`
- 播客列表: `GET /podcasts?search_space_id=...`
- 播客详情: `GET /podcasts/{id}`
- 播客音频: `GET /podcasts/{id}/stream|audio`
- 播客删除: `DELETE /podcasts/{id}`
- 团队权限概览: `GET /searchspaces/{id}/my-access`
- 成员列表: `GET /searchspaces/{id}/members`
- 角色列表: `GET /searchspaces/{id}/roles`
- 邀请列表: `GET /searchspaces/{id}/invites`
- 创建邀请: `POST /searchspaces/{id}/invites`

## 视觉风格与设计 Token
- 主题基调: 纸质暖白 + 墨绿主色 + 琥珀点缀
- 主要色值: `#0e6b65`、`#f5efe6`、`#fff9f2`、`#f0d3a6`
- 字体: `Fraunces`（展示）+ `Atkinson Hyperlegible`（正文）
- 圆角: 14px - 16px
- 阴影: 轻柔大面积阴影用于层级
- 动效: 轻量上移淡入与按钮状态过渡

## 前端实现原则
- 保持三栏结构但移动端折叠为抽屉
- 资料库与笔记区均支持空态/加载态
- 对话区需兼容 SSE 流式输出
- 线程切换优先读取后端历史记录

## 待后续扩展
- 资料 URL 导入与粘贴文本接口（后端新增）
- Podcast 生成入口与进度面板（对接 `task/status`）
- 团队权限与邀请管理完整页面（角色/成员编辑）
