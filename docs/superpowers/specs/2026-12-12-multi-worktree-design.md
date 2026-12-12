# multi-worktree Skill 设计文档

- 日期：2026-12-12
- 状态：已与需求方（Zhao-T-X）逐点确认
- 仓库：skill-lark（新 skill 位于 `skills/multi-worktree/`）

## 背景与意图

一个需求常常横跨多个服务仓库。现状是开发者手动逐仓库拉分支、逐目录 checkout，工作现场分散。本 skill 让 Agent 在对话中确定需求涉及的服务后，一次性为所有涉及项目建立统一的工作现场：专属工作区目录、统一命名分支、每个仓库一个 git worktree，并把「需求 ↔ 服务 ↔ 分支 ↔ worktree 路径」的对应关系持久化到 sqlite，支持归档与恢复。

## 目标

1. **一次初始化，长期复用**：首次运行登记本机服务仓库清单与用户偏好，之后每个新需求零配置直接开工。
2. **多仓库统一现场**：一个需求的所有 worktree 聚在同一目录，分支名跨仓库一致，可对照回溯。
3. **关系可查、可恢复**：sqlite 是唯一事实来源；归档后可从库中复活需求现场。
4. **绝对不碰用户文件**：归档只清理数据库登记过的 worktree，绝不删除需求目录及其他任何文件。

## 非目标（不做的事）

- 不推送分支到远端（push 由用户自己做）。
- 不克隆仓库：只登记已存在于本机的仓库；缺失时引导用户补充路径。
- 不管理 PR / MR / Code Review 流程。
- 不支持 Windows（macOS / Linux 即可）。
- 不做「代码根目录」的自动增删监控（补扫由用户显式触发）。

## 反目标（出现即为失败）

- 归档或任何操作误删需求目录内用户创建的开发文件。
- 数据库记录与磁盘实际状态不一致且无检查手段。
- 未初始化就允许执行建需求操作。

## 约束

- 仅依赖系统自带能力：`git`、Python 3 标准库（sqlite3、argparse、os、subprocess 等）。不引入第三方依赖。
- sqlite 数据库文件固定为 `<工作区根>/.multi-worktree.db`。
- 全局持久化只用一条 git 配置：`multi-worktree.root`（工作区根目录）。其余配置全部存 sqlite。
- 本 skill 与仓库内现有 `feishu-card-design` 同构：英文 `SKILL.md` + 脚本 + 必要的 references。

## 方案选择

三种实现方式，最终选 **方案 C**：

- **A. 纯 SKILL.md 指令（无脚本）**：流程全靠 Agent 即兴执行 git/sqlite 命令。行为不稳定，扫描与 SQL 写法每次可能不同，易产生脏数据。否决。
- **B. SKILL.md + 多个 bash 脚本**：动作固化但 bash 操作 sqlite 拙劣（转义、事务都难受），脚本数量多。否决。
- **C. SKILL.md + 单文件 Python CLI（选定）**：`mwt.py` 子命令式封装所有状态操作（sqlite 读写、扫描、批量 worktree），SKILL.md 负责对话确定服务与流程编排。状态逻辑可测试、可复查，Agent 出错面最小。核心价值「状态被可靠记录和复用」决定了选 C。

## 已确定的决策（与需求方逐条确认）

### 初始化（`mwt.py init`）

1. 检查 `git config --global multi-worktree.root`：已配置且数据库存在 → 已初始化，直接进入需求流程；否则进入初始化。
2. 询问**工作区根目录**（不存在则创建），写入 `git config --global multi-worktree.root`。
3. 询问 1~N 个**代码根目录**，递归扫描其下的 git 仓库（发现 `.git` 即登记，不再下钻该目录），服务名 = 仓库目录名。全盘扫描被明确否决（慢且噪音多）。
4. 询问**分支命名模板**（支持 `{req}` 占位符，如 `feat/{req}`、`feature/{req}`、`{req}`），存入 sqlite 配置表。分支规则是个人/团队习惯，不硬编码进 skill。
5. 数据库建表并落盘。

### 数据模型（sqlite）

- `services(id, name UNIQUE, path, default_branch, registered_at)`
- `requests(id, name UNIQUE, status active|archived, created_at, archived_at)`
- `relations(request_id, service_id, branch, worktree_path, created_at, removed_at NULL)` —— 记录实际分支名与实际路径，历史不受模板后续变更影响
- `config(key, value)` —— 分支模板等

### 新需求（`mwt.py start <需求名> --services <服务名...>`）

1. SKILL.md 引导 Agent 通过对话确定需求涉及的服务（从 `mwt.py list` 输出的已登记服务中选）。
2. 需求目录命名（全英文/数字）：**用户提供了编号 → 直接用编号**；否则 `日期-需求英文简介`（如 `20261212-order-refund`）。
3. 创建 `<工作区根>/<需求名>/` 目录。
4. 对每个涉及服务：从该仓库的**默认分支**创建分支（按模板生成，所有仓库分支名一致），`git worktree add` 到 `<工作区根>/<需求名>/<服务名>/`。
5. 全部登记进 sqlite（requests / relations）。
6. 服务不在库中 → 提示用户提供路径，登记后继续（增量注册）。

### 归档（`mwt.py archive <需求名>`）

- 只对数据库登记过、且当前存在的 worktree 执行 `git worktree remove`，随后删除该服务留下的空目录。
- **需求目录本身及其中的开发过程文件（笔记、文档、脚本等）一律保留**。
- 需求标记 `archived`，分支全部保留。
- 安全约束：worktree 有未提交改动时拒绝归档，需显式 `--force` 才继续。
- **`--force` 遇到未跟踪文件：隔离保存**——归档前把 worktree 内的未跟踪文件搬到 `<需求目录>/untracked-<服务名>/` 留底，之后再移除 worktree。不静默销毁任何用户文件。

### 恢复（`mwt.py restore <需求名>`）

- 从库中读取 relations，在原路径重新 `worktree add` 并 checkout 记录的分支，需求状态回到 `active`。

### 状态查询（`mwt.py status [需求名]`）

- 列出需求及其各服务的分支、worktree 路径、目录是否存在、工作区是否干净、active/archived 状态；不带参数则列出全部需求概览。

### SKILL.md 工作流（Agent 层）

1. 触发场景：用户提出「新需求开工 / 建工作区 / 多仓库开发」类请求。
2. 未初始化 → 引导走 init。
3. 对话确定：需求名（按命名规则）、涉及服务（对照 `mwt.py list`）。
4. 调用 `mwt.py start`，把生成的 worktree 路径清单回报给用户（方便在编辑器打开）。
5. 归档/恢复/查状态同样通过子命令完成，Agent 不手工拼 git/sqlite 命令。

## 实现者审查（builder check）后的补充决策

以下问题由实现视角审查提出，已按下列方式定案：

1. **`start` 幂等与冲突**：`start` 可重跑续上——目标分支或 worktree 若属于本需求（数据库有记录）则复用；若与本需求无关（如分支名与用户手工分支冲突、目录被无关内容占用）则报错停止，不静默覆盖。
2. **多服务部分失败**：成功的服务照常入库，失败的服务留下明确报错；重跑 `start` 只补齐缺失部分。
3. **`restore` 路径/分支被占**：绝不覆盖已存在内容，报错由用户处理；恢复成功时将原 relation 的 `removed_at` 复位为 NULL，不插入新行（relation 以 `(request_id, service_id)` 唯一）。
4. **服务重名**：初始化扫描发现同名仓库（不同路径）时，当场让用户为其中一个起唯一名；之后 list / start / 工作区子目录均使用该唯一名。
5. **换根目录后重复 init**：检测到旧数据库存在时警告，由用户选择新建空库或放弃（不静默丢弃历史数据）。
6. **对 archived 需求执行 `start`**：报错并提示使用 `restore`。
7. **默认分支探测时机**：每次 `start` 时实时探测（origin/HEAD → 当前 HEAD → 回退 main），`services.default_branch` 仅作缓存与展示。

## 留给实现者的部分

- 扫描代码根目录时的具体遍历与异常处理细节（权限不足、符号链接等）。
- 默认分支探测的具体策略（origin/HEAD → 当前 HEAD → 回退 main）。
- `mwt.py` 的参数校验、错误信息与退出码约定。
- SKILL.md 的最终文案、frontmatter description 与触发词打磨。
- README 与 `skills.sh` 安装说明的更新（新 skill 加入 Skill 一览）。
- 单元/集成测试的取舍与范围（建议对 mwt.py 核心路径用临时目录做集成测试）。
