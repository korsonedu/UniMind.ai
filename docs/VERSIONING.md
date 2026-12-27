# UniMind.ai 版本管理规范

从 1.4.0「小宇随课问答」开始，产品和桌面客户端共用一个版本序列。`frontend/package.json` 的 `version` 是唯一手动维护的版本来源。历史标签及发布记录保留，安装包按下文的三版规则轮换。


## 一、版本号规则（SemVer 变体）

```
vMAJOR.MINOR.PATCH[-suffix]
```

| 字段 | 何时 bump | 举例 |
|------|----------|------|
| MAJOR | 产品大版本：产品定位或核心使用方式发生整体变化 | v3.0.0 |
| MINOR | 功能里程碑：新 Agent、新完整模块（支付、课程、面试等）、大型 UI 改版 | v2.10.0 |
| PATCH | 日常迭代：bugfix、局部体验优化、安全补丁、prompt 调优 | v2.9.3 |

提交数量与间隔只作为发版提醒，不自动决定版本类型。面向外部调用者的 API 兼容性仍需单独说明。

### suffix 后缀

| 后缀 | 含义 | 场景 |
|------|------|------|
| -dev | 开发中 | 功能未全部完成，开发期标记（当前默认） |
| -rc.N | 候选版 | 功能完成，待测试/验收 |
| 无后缀 | 正式版 | 测试通过，发布到生产 |

示例生命周期：
```
v2.10.0-dev  →  v2.10.0-rc.1  →  v2.10.0-rc.2  →  v2.10.0
```

---

## 二、何时推送（Push）

### 必须立即 push 的情况
1. **修复线上 bug**（hotfix）— 修完即推
2. **安全漏洞修复** — 修完即推
3. **BLOCKER 问题**（影响登录/支付/核心流程）

### 功能开发期间
- 每个**逻辑完整的功能点**完成后 push（不要攒到巨量再推）
- 一个 PR / 一个功能点 = 一个 push
- 开发期间 commit 到 feature 分支，功能完成合并到 main 再 push

### 版本发布时
- 版本号 bump 后 push
- 同步更新 CHANGELOG.md

---

## 三、Commit Message 规范（Conventional Commits）

```
<type>(<scope>): <subject>

<body>   ← feat/fix/hotfix/refactor 必须写（what + why）；chore/docs/test 可选
```

### type 类型

| type | 含义 | 触发 MINOR/PATCH |
|------|------|-----------------|
| feat | 新功能 | 结合用户能力变化确定，不自动升级 |
| fix | bug 修复 | PATCH |
| fix(security) | 安全修复 | PATCH |
| refactor | 重构（无功能变更） | — |
| perf | 性能优化 | — |
| style | 代码风格/UI 样式 | — |
| docs | 文档 | — |
| test | 测试 | — |
| chore | 构建/依赖/配置 | — |
| chore(migration) | 数据库迁移 | — |
| revert | 回滚 | — |

### scope 范围（可选，推荐）

```
ai_engine, ai_assistant, quizzes, users, courses, frontend,
payments, core, prompts, docs, deploy, deps
```

### 示例

```bash
# 好的 commit message
feat(ai_assistant): 新增 render_visual 工具，支持 4 类可视化卡片
fix(quizzes): 修复模拟考试提交时 race condition
fix(security): 文件上传 magic bytes 校验扩展到视频/文档
refactor(courses): OSS 分片直传重构，删除 5 个旧 View
chore(migration): 移除废弃的 assistant bot_type
docs: 更新 CHANGELOG 至 v1.1.0

# 差的 commit message（不要这样写）
update code
fix bug
wip
```

### 多文件改动怎么办

一个逻辑改动涉及多文件，**一个 commit**：
```bash
git add backend/ai_assistant/ frontend/src/components/
git commit -m "feat(ai_assistant): render_visual 工具 + 前端 VisualCanvas 组件"
```

如果一次做了多个不相关的改动，**拆成多个 commit**：
```bash
# commit 1: 安全修复
git commit -m "fix(security): 修复 SVG XSS 漏洞，从白名单移除 .svg"

# commit 2: 新功能
git commit -m "feat(quizzes): 新增错题本导出 PDF 功能"
```

---

## 四、版本发布流程

```
1. 功能全部完成
   ↓
2. 更新 CHANGELOG.md（合并本轮所有 commit 为人类可读的变更记录）
   ↓
3. 更新 frontend/package.json，执行 npm --prefix frontend/electron run version:sync
   ↓
4. 完成构建与冒烟，提交源码后创建 vX.Y.Z 标签（有桌面包时另建 desktop-vX.Y.Z）
   ↓
5. git push + git push --tags
   ↓
6. 按发布范围部署并验收；桌面包按 DESKTOP_RELEASE.md 构建、验收与分发
   ↓
7. 用已推送的同一个 vX.Y.Z 标签发布 GitHub 正式 Release，核对 Latest
   ↓
8. 再次迭代时，在 CHANGELOG 顶部开新的 -dev 版本头
```

### 客户端安装包保留规则

桌面端和 Android 各保留最近三个已验证的正式版本。按版本号排序，要求产品正式 Release `vX.Y.Z` 与对应的 `desktop-vX.Y.Z` 或 `android-vX.Y.Z` 分发记录均已发布。平台记录可标为预发布。仅发布网页不会占用客户端名额。

生产机的 `unimind-client-retention.timer` 每十分钟检查一次。有多余安装包时，核对正式版本、当前分发接口、健康状态、三版文件的 SHA-256 和下载响应。核验未通过时保留现状，下次重试。只轮换安装包和配套 blockmap，保留构建资料、源码、标签和 Android OTA。运行 `python3 scripts/client_retention.py` 可只读预演。

清理后，`/static/client-retention.json` 记录保留的版本。GitHub Actions 每两小时核对一次，版本吻合才会移除旧平台 Release 的直接下载链接和安装附件。需要立即同步时可手动触发 `client-retention.yml`。

### 发布 GitHub 正式 Release

产品正式版部署并验收后，从该标签上的 `CHANGELOG.md` 整理发布说明，并对照上一正式产品标签到本次标签之间的实际差异，写清用户可见变化、修复及交付范围。将正文保存为 Markdown，附上两个标签间的完整变更链接。

确认本次是最新正式产品版本后，用已推送的同一个正式标签发布。将示例中的版本、标题和正文文件替换为本次发布的内容。

```bash
tag=vX.Y.Z
repo=korsonedu/UniMind.ai
gh release create "$tag" --repo "$repo" --verify-tag --latest \
  --title "UniMind.ai ${tag#v} · 本次发布标题" --notes-file release-notes.md &&
latest=$(gh api "repos/$repo/releases/latest" --jq .tag_name) &&
printf 'GitHub Latest · %s\n' "$latest" &&
test "$latest" = "$tag"
```

以 GitHub 的 Latest 返回本次标签作为正式发版的完成条件。如果同一标签已经有 Release，先核对其正式状态和正文，确认该版本应为最新后可用 `gh release edit "$tag" --repo "$repo" --latest` 更新标记，再核对 Latest。

---

## 五、分支策略

**强制分支隔离**：任何代码改动必须建分支。main 不接受直接提交。

```
main                          ← 唯一长期分支，永远可部署
  ├─ feat/render-visual       ← 功能分支
  ├─ fix/upload-race          ← bugfix 分支
  └─ hotfix/security-svg      ← 紧急修复
```

详细规则见 Git 铁律（project_git_governance memory）。

---

## 六、CHANGELOG.md 模板

```markdown
## vX.Y.Z — 标题 (YYYY-MM-DD)

### Added
- 新功能描述

### Fixed
- 修复描述

### Changed
- 变更描述

### Docs
- 文档更新描述
```

---

## 七、统一版本的维护与交付

### 更新版本

在仓库根目录执行（以下版本仅作示例）：

```bash
npm --prefix frontend version 1.4.1 --no-git-tag-version
npm --prefix frontend/electron run version:sync
```

第二条命令将产品版本同步到桌面 `package.json` 和两处锁文件；桌面编译前也会自动执行。不要独立修改桌面版本。更新 `CHANGELOG.md`，写清本次变化与待发布／已发布状态，再按发布范围构建和冒烟。

### 发布与显示

- 产品发布使用 `vX.Y.Z` 标签；包含桌面安装包的发行使用 `desktop-vX.Y.Z`，保留此前下载接口使用的前缀。它们共用版本序列，但分别记录实际交付。仅有源码标签不代表已部署或安装包已分发。
- 产品功能发布时，需要制作的新客户端跟随产品版本；无需强制用户重新安装只加载线上新功能的客户端。
- 仅修复桌面壳时，使用序列中的下一个修订版本制作安装包；网页不必为对齐数字重新部署，也不必创建对应产品标签。
- 旧客户端加载新网页后，产品版本可以是 1.4.0，客户端仍是实际安装的 0.1.9。设置页分别显示，安装包版本不随网页更新改变。
- 设置中的“技术详情”显示产品构建提交与未提交修改标记。桌面源码 SHA、构建时间及平台等继续记入安装包的 `BUILD-INFO.json`。
- 已分发版本不得复用；新发布不得低于已发布的产品或客户端版本。桌面构建与分发遵循 [DESKTOP_RELEASE.md](DESKTOP_RELEASE.md)。
