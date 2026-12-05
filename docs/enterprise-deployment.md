# UniMind 企业版本地部署指南

> 历史参考（2026-10-25 标记）：本文保留历史企业版交付与部署方案，不作为当前销售承诺、授权规范或操作指南。文中套餐价格、教师/机构角色、旧页面地址、效果数字和计划须重新核实。当前范围见 [README](../README.md)、[管理扩展](../admin-extension/README.md) 和 [单平台边界](tech/architecture/SINGLE_PLATFORM_TRANSITION.md)；本次本地清理尚未部署。

> 企业版 = 源码交付 + 客户自行部署运维 + 可选付费技术支持。
> 核心引擎（Memorix、AI 管线、Agent 运行时）与 SaaS 版共享同一代码库。

## 硬件要求

| 环境 | CPU | 内存 | 磁盘 | 说明 |
|------|-----|------|------|------|
| 最小部署 | 2 核 | 4 GB | 20 GB | 适合小团队（<50 学员） |
| 推荐部署 | 4 核 | 8 GB | 50 GB | 适合中型机构（50-500 学员） |
| 大规模 | 8 核+ | 16 GB+ | 100 GB+ | 500+ 学员，建议扩展 Worker |

## 依赖服务

- **PostgreSQL** 14+
- **Redis** 6+
- LLM API Key（DeepSeek / OpenAI 兼容接口）

## 部署步骤

### 1. 获取源码

```bash
git clone <repo-url> /opt/unimind
cd /opt/unimind/UniMindCode
```

### 2. 环境变量

复制并编辑 `.env`：

```bash
cp .env.example .env
```

必填项：

```bash
DJANGO_ENV=production
SECRET_KEY=<生成 64 位随机字符串>
ALLOWED_HOSTS=your-domain.com,localhost
LLM_API_KEY=sk-xxx

DB_ENGINE=django.db.backends.postgresql
DB_NAME=unimind
DB_USER=unimind
DB_PASSWORD=<strong-password>
DB_HOST=localhost
DB_PORT=5432

REDIS_URL=redis://:password@localhost:6379/0
CACHE_REDIS_URL=redis://:password@localhost:6379/1
```

### 3. 应用模块

标准部署统一加载完整应用。用户、课程和知识树共用模型及迁移。答疑与自习室已停用，相关应用保留历史记录和迁移。

### 4. 数据库初始化

```bash
cd backend
python3 manage.py migrate
python3 manage.py seed_xiaoyu
```

### 5. 静态文件 & 前端构建

```bash
cd frontend
npm install
npm run build

cd ../backend
python3 manage.py collectstatic --noinput
```

需要浏览器复习提醒时，将 VAPID 公钥作为 `VITE_VAPID_PUBLIC_KEY` 提供给前端构建，将配对私钥作为 `VAPID_PRIVATE_KEY` 提供给后端 Celery worker。`VAPID_CLAIMS_EMAIL` 填写推送服务联系邮箱。配置后先用自己的账号验证订阅和接收。

### 6. 启动服务

**Docker Compose（推荐）**

在仓库根目录使用随代码提交的 `docker-compose.yml`。它同时启动 Web、Celery worker 和负责定时任务的 Celery Beat。

```bash
docker compose build --build-arg "UNIMIND_BUILD_REVISION=$(git rev-parse HEAD)"
docker compose up -d db redis web celery celery-beat
docker compose ps
```

镜像标签保存完整提交号，前端设置页显示缩写。

**Systemd（备选）：**

```ini
# /etc/systemd/system/unimind.service
[Unit]
Description=UniMind Django
After=network.target postgresql.service redis.service

[Service]
User=unimind
WorkingDirectory=/opt/unimind/UniMindCode/backend
Environment=PATH=/opt/unimind/venv/bin:/usr/bin
ExecStart=/opt/unimind/venv/bin/gunicorn school_system.wsgi:application -b 127.0.0.1:8000
Restart=always

[Install]
WantedBy=multi-user.target
```

### 7. Nginx 反向代理

```nginx
server {
    listen 443 ssl;
    server_name your-domain.com;

    ssl_certificate /etc/ssl/certs/your-domain.crt;
    ssl_certificate_key /etc/ssl/private/your-domain.key;

    location /static/ {
        alias /opt/unimind/UniMindCode/backend/staticfiles/;
    }

    # /media/ 随其他请求进入 Django，由应用校验文件权限。
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## 备份策略

```bash
# 每日自动备份（crontab）
0 3 * * * cd /opt/unimind/UniMindCode && make backup

# 手动备份
pg_dump -U unimind unimind | gzip > backup_$(date +%Y%m%d).sql.gz

# 恢复
gunzip -c backup_20260101.sql.gz | psql -U unimind unimind
```

备份保留策略：自动清理 30 天前的备份文件。

## 升级步骤

```bash
cd /opt/unimind/UniMindCode
git pull origin main
cd frontend && npm install && npm run build
cd ../backend
python3 manage.py migrate
python3 manage.py collectstatic --noinput
sudo systemctl restart unimind.service unimind-celery.service
```

## 品牌定制

登录机构管理后台 → 品牌设置：
- **Logo**: 上传机构 Logo（方形，建议 256×256）
- **主题色**: 选择品牌主色（默认 `#6366f1`）
- **机构名称**: 显示在页面标题和邮件中
- **自定义域名**（企业版专属）: 绑定 `your-domain.com`，配置 DNS CNAME 指向部署服务器

## Agent 扩展开发

新增自定义 Bot（三步法，详见 CLAUDE.md）：

1. 写 prompt 文件到 `backend/prompts/ai_assistant/bots/{name}/`（至少含 `system_prompt.txt` + `tool_guide.txt`）
2. 在 `backend/ai_assistant/bot_registry.py` 的 `BOT_REGISTRY` 注册
3. （可选）写 `ToolExecutor` 子类

## 故障排查

| 问题 | 检查项 |
|------|--------|
| 502 Bad Gateway | `systemctl status unimind`；检查 Gunicorn 是否启动 |
| 数据库连接失败 | `pg_isready -U unimind`；检查 `DB_HOST`/`DB_PASSWORD` |
| AI 调用失败 | 检查 `LLM_API_KEY`；查看 Celery worker 日志 |
| 静态文件 404 | 检查 `STATIC_ROOT` 路径；重新 `collectstatic` |

## 安全注意事项

- **禁止在生产环境使用 `DJANGO_ENV=development`**
- `SECRET_KEY` 必须随机生成，不得用默认值
- Redis 必须设置密码
- PostgreSQL 使用强密码，限制 IP 访问
- 定期更新依赖：`pip install --upgrade -r requirements.txt`
- 开启 HTTPS，禁止 HTTP 明文传输 Cookie

## 从 SaaS 迁移到企业版

SaaS 版数据可通过 Django dumpdata/loaddata 导出导入。联系技术支持获取迁移脚本。
