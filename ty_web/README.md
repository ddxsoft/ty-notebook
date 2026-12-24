# Taiyi Web (ty_web)

Taiyi 的 Next.js 前端。同一份生产构建可以通过 `BACKEND_URL` 指向不同的后端
实例；REST 经 `/api/backend/[...path]` 同源代理，聊天经 `/api/chat` SSE 转发。

## 开发

```bash
npm ci
BACKEND_URL=http://127.0.0.1:8000 npm run dev
```

默认开发地址 `http://localhost:3000`。未设置 `BACKEND_URL` 时请求会失败，不会
回退到固定端口或公开令牌。

## 构建与测试

```bash
npm run lint
npx tsc --noEmit
npm test
npm run build
```

生产启动：

```bash
# 同一份 .next 构建，按实例传入不同后端地址
BACKEND_URL=http://127.0.0.1:8101 npx next start -p 3101
BACKEND_URL=http://127.0.0.1:8102 npx next start -p 3102
```

## 双实例与 M5 约定

- 两个入口只共享构建产物，不共享后端地址、认证密钥或数据目录。
- 不要在前端写入固定后端端口或开发令牌；生产模板关闭 `DEV_AUTO_USER` 与
  前端令牌写入。
- M5 的 Local / Server 启动入口见仓库 `deploy/local/README.md` 与
  `deploy/server/README.md`；迁移与备份命令见 `ty_backend/README.md`。
