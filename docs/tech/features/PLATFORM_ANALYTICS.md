# 平台数据分析

现行运营后台在 Directus 管理扩展查看日活，平台管理员可导出趋势和事件 CSV。事件记录和每日平台统计继续更新。

## 数据与入口

| 职责 | 实现 |
| --- | --- |
| 业务事件 | `backend/core/models.py` 的 `AnalyticsEvent` |
| 记录事件 | `backend/core/analytics.py` 的 `record_event` |
| 每日统计 | `backend/core/models.py` 的 `DailyPlatformStats` |
| 聚合任务 | `backend/core/tasks.py` 的 `aggregate_daily_platform_stats` |
| 日活查询 | 管理扩展使用 `analytics.daily_active` |
| CSV 导出 | `backend/users/views.py` 的 `AnalyticsExportView` |

聚合任务按上海时区生成昨日快照。用户数按登录账号计，机构空间内部学习身份不计为新账号。小宇会话数按当日有用户消息的不同会话计，AI 调用量按当日成功完成的请求计。历史事件和月度用量记录留存。活跃用户覆盖登录、问答、练习和实际课程播放等活动，按登录账号去重。机构数量和机构活跃度使用 Workspace。留存继续按登录事件统计。`school_system/settings.py` 保留每日任务调度。不要把这些字段直接解释成真实教学效果、付费转化或因果证明，指标口径仍须结合实际数据核对。

## API

CSV 导出要求登录及 `IsPlatformAdmin`，身份由当前平台管理员配置校验。

| 请求 | 内容 |
| --- | --- |
| `GET /api/users/admin/analytics/export/?type=trends&days=90` | 每日统计 CSV |
| `GET /api/users/admin/analytics/export/?type=events&days=90` | 事件 CSV |

## 相关边界

Agent 消息赞踩仍在 `/api/ai/feedback/`，用于对话反馈；不属于已退出的产品反馈或 NPS 问卷。趋势与事件导出继续使用现有权限与数据范围，不开放新的前台入口。

部署时同时更新 Django、Celery worker 与 Beat，保留备份并按实际发布计划执行迁移。本地构建、迁移状态检查和生产核验应分别记录。
