# UniMind.ai 权限架构

> 历史参考（2026-10-25 标记）：本文保留历史四层权限模型，不作为当前销售承诺、授权规范或操作指南。文中套餐价格、教师/机构角色、旧页面地址、效果数字和计划须重新核实。当前范围见 [README](../../../README.md)、[管理扩展](../../../admin-extension/README.md) 和 [单平台边界](SINGLE_PLATFORM_TRANSITION.md)。

> 最后更新：2026-06-21（四层模型重构）
> 审计范围：全系统（后端 11 个 Django app + 前端 21+ 页面 + 路由/侧边栏 + Agent 工具权限沙箱）

旧机构所有者、机构启用状态和机构成员权限类已移除。现行权限按登录账号、学习空间和管理入口校验。

---

## 一、历史四层权限模型

权限由 **角色** + **方案** 两个维度叠加决定。角色决定你能管理谁，方案决定你能看到什么功能。

### 1.1 四层角色

```
Layer 1  系统管理员    is_superuser=True, institution_id=NULL
Layer 2  机构管理员    institution_role='owner'
Layer 3  老师         institution_role='teacher'
Layer 4  学生         institution_role='student'（或无机构）
```

每层是上一层的**真子集**：学生能用的老师都能用，老师能用的机构管理员都能用，机构管理员能用的超管都能用。

### 1.2 方案层级

方案由机构决定（`Institution.plan`），通过 `get_effective_plan()` 支持父子机构继承。无机构用户使用 `User.personal_plan`。

| 方案 | 说明 |
|------|------|
| `free` | 免费基础功能 |
| `starter` | 入门版 |
| `growth` | 成长版 |
| `enterprise` | 企业版（超管等同此方案） |

历史缓存函数 `get_effective_plan_for_user(user)` 已移除。

---

## 二、历史用户模型

### 2.1 User 核心字段（`backend/users/models.py`）

```
is_superuser      : boolean                        （Layer 1：平台超管）
role              : 'student' | 'admin'           （平台角色，默认 student）
is_member         : boolean                        （是否已激活会员）
personal_plan     : 'free' | 'starter' | 'growth' | 'enterprise' （无机构用户的个人方案）
membership_tier   : 同上（已弃用，过渡期保留）
institution       : FK → Institution               （所属机构，超管强制为 null）
institution_role  : 'owner' | 'teacher' | 'student'  （机构内角色，默认 student）
```

### 2.2 四层角色检测

| 属性 | 后端 helper | 前端 |
|------|-----------|------|
| Layer 1 超管 | `is_platform_admin(user)` | `user.is_admin === true` |
| Layer 2 机构所有者 | `is_institution_owner(user)` | `user.is_institution_owner === true` |
| Layer 3 教师 | `is_institution_teacher(user)` | `user.is_institution_teacher === true` |
| Layer 4 学生 | `institution_role == 'student'` | `user.institution_role === 'student'` |

### 2.3 save() 自动规则

```
is_superuser → role='admin', institution=None, institution_role='', is_staff=True, is_member=True
```

---

## 三、历史机构模型

### 3.1 Institution（`backend/users/models.py:150-211`）

```
plan              : 'free' | 'solo' | 'plus' | 'pro'  （机构方案，默认 free）
plan_expires_at   : datetime                            （过期时间）
is_active         : boolean
max_students      : 属性，free=30, solo=50, plus=200, pro=999999
student_count     : 属性，institution_role='student' 的人数
invite_slug       : 历史机构邀请标识，创建 Workspace 时不再生成
```

### 3.2 学习功能

现行学习功能由 `backend/users/feature_access.py` 根据账号身份、当前空间和功能开关计算。答疑和自习室已下线，历史记录仍由后台保留。

---

## 四、现行后端权限

| 入口 | 权限 |
|------|------|
| 学习端课程、题目和小宇 | 有效登录、当前空间和学员功能授权，见 [功能判断](../../../backend/users/feature_access.py) |
| 课程详情、字幕和大纲 | `CanReadCourse` 校验课程可见性；读接口供学习端使用，字幕转录和大纲生成走教研后台 |
| 教研和运营后台 | 通过 [管理扩展](../../../admin-extension/README.md) 进入，平台管理员身份及操作权限由后端校验 |
| 历史自习、答疑和教研记录 | 后台按权限管理；历史答疑附件由独立权限检查保护 |
| 账号注销及本人通知 | 有效登录；注销另需身份确认，通知按收件人隔离 |

## 五、现行课程与题库入口

- 学习端课程、模块和专辑接口提供读取。课程和模块在管理扩展维护，专辑通过 Django 后台维护。视频进度仍由学习端写入。
- 学员通过题目列表读取练习内容，按现行权限提交、复习和查看错题分析；题库管理走管理扩展。
- 管理扩展提供教研任务查询。历史提示词版本通过有权限的 Django 后台读取。知识目录可通过管理扩展维护，离线 Markdown 可以用 `import_knowledge_tree` 按范围导入；该命令会替换指定范围的知识点。

---

## 六、前端权限

### 6.1 路由守卫（`App.tsx`）

| 守卫 | 条件 | 不满足→重定向 |
|------|------|-------------|
| `RequireAuth` | `token` 存在 | → `/login` |
| `RequirePlatformAdmin` | `user.is_admin`（= is_superuser AND 无机构） | → `/settings` |
| `RequireAdmin` | `user.is_admin` OR `user.is_institution_admin` | → `/settings` |
| `RequireInstitution` | 平台管理员 OR（有机构 AND 非学员角色） | → `/` |
| `FeatureGuard(feature)` | `hasFeature(feature)` | → `/` |

### 6.2 当前导航

学习端根据当前空间和功能权限显示入口。答疑、自习室的旧网址跳转到首页，套餐升级弹窗和激活会员菜单已移除。教研与运营入口见 [管理扩展](../../../admin-extension/README.md)。

---

## 七、数据隔离

### 7.1 后端 queryset 过滤模式

共享内容通过 `core/utils.py` 的 `apply_institution_filter` 按当前学习空间过滤，平台管理员同样遵循该范围。

**调用方式**：
```python
def get_queryset(self):
    return apply_institution_filter(Model.objects.all(), self.request.user, self.request)
```

- 机构空间使用当前有效成员关系对应的机构范围，课程还受课程授权限制。
- 个人空间使用部署配置的内容范围。
- 旧客户端传入的 `preview_institution` 若与实际范围不符，服务端会拒绝请求。

**已覆盖的数据模型**：Course、Album、StartupMaterial、CourseTag、Article。新增带 `institution` 字段的模型必须接入此函数。

### 7.1.1 服务层同样需要隔离

视图层的 queryset 过滤只覆盖 API 入口。**服务层代码**（QuestionGenerator、AdversarialPipeline、DiagnosticService、MemorixScheduler 等）如果直接查询 Question / KnowledgePoint，也必须加机构过滤：机构用户只查本机构（`institution=inst`），无机构用户只查全局（`institution__isnull=True`）。否则会出现：视图层正确隔离但服务层全局抽题的不一致。

**规则**：任何在服务层查询 Question 或 KnowledgePoint 的地方，如果调用方能拿到 `institution`，查询时必须加机构过滤。

### 7.2 前端 FeatureGuard

```typescript
// FeatureGuard.tsx
if (loading) return <Spinner />
if (hasFeature(feature)) return children
return <Navigate to="/" replace />
```

---

## 7.5 历史 Agent 工具权限沙箱

Agent 的可用工具集按机构方案（plan）过滤，低方案用户无法调用高级工具。

**文件**：`ai_engine/tool_permissions.py`

**调用链**：`chat_service.py` → `filter_tools(bot_type, institution, tools)` → 过滤后的工具列表

| Plan | assistant | planner | exam_generator |
|------|-----------|---------|----------------|
| free | search_knowledge_tree, get_user_weak_points | get_learning_stats, get_knowledge_mastery_map, get_due_reviews, search_knowledge_tree | 不可用 |
| starter | + get_user_wrong_questions, search_courses | get_learning_stats, get_knowledge_mastery_map, get_due_reviews | search_knowledge_points, generate_questions |
| growth | 全部 | 全部 | 全部 |
| enterprise | 全部 | 全部 | 全部 |

**数据隔离补充**：Agent 记忆（mem0 语义记忆）在 pgvector 层面按机构隔离（`inst_{id}` collection），用户层通过 mem0 的 `user_id` 参数过滤。

---

## 八、学员功能授权

`get_user_capabilities(user)` 根据有效登录、课程学员身份、当前 Workspace 成员状态和现有权益计算能力，再应用 `UserAccessProfile.blocked_permissions`。权限组和 `extra_permissions` 用于历史记录保留。

## 九、Workspace 课程邀请码

学员通过当前课程空间的邀请码预览并确认加入。接口位于 `/api/users/workspace/` 下，预览与加入要求登录。由服务端校验邀请码归属及可用性，课程可见范围依据当前选中的 Workspace 及课程授权。旧机构 slug 不承担课程邀请码的用途。

---

## 十、审计发现 & 修复记录（2026-05-21，历史）

### 10.1 已修复

| # | 问题 | 严重性 | 修复 |
|---|------|--------|------|
| 1 | **重复 IsMember 类缺少过期检查** — `users/views.py:28` 的 `IsMember` 只检查 `is_member` 布尔值，不检查 `membership_expires_at`。46+ 视图（quizzes/views_exam, views_memorix, views_question, courses, ai_assistant, faq_system, study_room, interviews, articles）使用此重复类，绕过会员过期控制 | **关键** | `IsMember.has_permission` 改为委托给 `is_member_or_admin()`，一次性修复所有 46+ 视图 |
| 2 | **articles 重复权限类** — `articles/views.py:9` 的 `IsAdminUserOrReadOnly` 写检查用 `is_staff`（仅超级管理员），导致机构管理员无法写文章。与 `permissions.py` 的 `IsAdminWriteMemberRead` 功能重复 | **中** | 删除局部类，统一使用 `IsAdminWriteMemberRead`。同时修复了机构管理员文章写入权限 |
| 3 | **学生看到侧边栏锁和升级弹窗** — 机构学生在低方案机构中看到带锁图标的功能入口，点击弹出 UpgradeModal。学生不应关心方案升级 | **中** | `isInstStudent` 修正为 `Boolean(instInfo) && role==='student'`；sidebar/mobileNav 对学生过滤未解锁项；UpgradeModal 加 `!isInstStudent` 守卫 |
| 4 | ~~**邀请链接默认学生**~~ | **已重构 (2026-05-29)** | OnboardingDialog 增加角色分流（学生/教师），学生被引导走邀请链接；`/join/:invite_slug` 支持已登录裸号直接绑定机构（`InstitutionJoinByInviteSlugView`） |
| 5 | **教师受学生数上限限制** — `InstitutionJoinBySlugView` 的学生数上限检查对教师也生效 | **低** | 学生数上限仅对 `role='student'` 生效 |
| 6 | **激活会员按钮/弹窗冗余** — 用户通过邀请链接注册后自动 `is_member=True`，不再需要激活码激活。MainLayout 中「激活会员」菜单项和弹窗成为死代码 | **低** | 删除 `showActivateDialog`/`activationCode`/`isActivating` 状态、`handleActivate` 函数、桌面+移动端菜单项、激活码 Dialog 组件及不再使用的 import（`Loader2`, `Dialog*`, `Input`, `Label`） |
| 7 | **lib/authz.ts isAdminUser 死代码** — 该函数仅在 PdfMockExam.tsx 一处使用，逻辑与 RequireAdmin 守卫重复 | **低** | 逻辑内联到 PdfMockExam.tsx（`user?.is_admin \|\| user?.is_institution_admin \|\| user?.role === 'admin'`），删除 `authz.ts` |
| 8 | **InstitutionDashboardView 内联 RBAC** — 单视图混合平台管理员/机构管理员/其他三种角色逻辑，`permission_classes=[IsAuthenticated]` 太宽 | **低** | 拆分为两个视图：`PlatformAdminInstitutionOverviewView`（`/institutions/overview/`, `IsPlatformAdmin`）和收紧后的 `InstitutionDashboardView`（`/institution/me/`, `IsInstitutionAdmin + IsInstitutionActive`）。前端 `InstitutionDashboard.tsx` 根据 `isPlatformAdmin && !institution` 选择端点 |

### 10.2 已知但未修复

| # | 问题 | 原因/优先级 |
|---|------|-----------|
| 1 | FeatureGuard 竞态 — `fetchFeatures()` 异步，FeatureGuard 可能在 features 加载前渲染导致错误的 `/` 重定向 | 低概率，RequireAuth 的 loading 状态通常覆盖此窗口 |
| 2 | Prompt 模板（IsPlatformAdmin）vs Pipeline 管理（IsAdmin）权限不一致 | 设计决策：模板全局，pipeline 可机构级 |
| 3 | courses 启动材料/专辑 GET 用 AllowAny | 可能是故意的——公开课程目录 |
| 4 | ~~`permissions.IsMemberOrAdmin` 仅在 `graph_views.py` 使用——与 `users.views.IsMember` 功能重复~~ | **已修复 (2026-05-23)**：统一为 `permissions.IsMember`，`users.views.IsMember` 改为 re-export |

---

## 十一、历史开发规范

### 11.1 后端权限

从 `users.permissions` 引用现行权限类。课程数据按当前 Workspace 和课程授权校验，平台管理操作使用平台管理员校验。旧机构角色的记录见上文历史章节。

### 11.2 新增前端路由时

1. 在 `App.tsx` 注册路由
2. 如有功能门控，包裹 `FeatureGuard(feature)`
3. 如有管理权限要求，包裹对应的 `Require*` 守卫
4. 在 `MainLayout.tsx` 中按当前空间和功能权限显示侧边栏入口
