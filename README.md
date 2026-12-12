# skill-lark

[![skills.sh](https://skills.sh/b/Zhao-T-X/skill-lark)](https://skills.sh/Zhao-T-X/skill-lark)

面向真实工作流的 Agent Skill 集合。每个 Skill 解决一类具体问题，装上后在对话里提出对应需求即可自动触发。

| Skill | 解决什么问题 | 典型请求 |
|---|---|---|
| [`feishu-card-design`](#feishu-card-design) | 设计、评审或生成飞书 Card 2.0 监控告警卡片 | 「帮我设计一张 Redis 巡检卡片」 |
| [`multi-worktree`](#multi-worktree) | 一个需求跨多个仓库时，统一建分支、建 worktree、归档与恢复 | 「这个需求涉及 api 和 web，帮我建工作区」 |
| [`skill-overlap-audit`](#skill-overlap-audit) | 装的 skills 多了以后，找出功能重复、触发打架、指令冲突 | 「检查一下我装的 skills 有没有互相冲突」 |

## 快速开始

### 通过 skills CLI 安装（推荐）

```bash
# 安装全部 Skill
npx skills add Zhao-T-X/skill-lark

# 只安装其中一个
npx skills add Zhao-T-X/skill-lark --skill multi-worktree
```

CLI 会自动识别当前使用的 Agent（Claude Code、Cursor、Windsurf、Codex 等）并安装到对应目录；也可以用 `-a` 显式指定：

```bash
npx skills add Zhao-T-X/skill-lark -a claude-code
```

### 手动安装

```bash
git clone https://github.com/Zhao-T-X/skill-lark.git

# 把需要的 skill 目录复制到你的 Agent Skill 目录
cp -r skill-lark/skills/multi-worktree .claude/skills/
```

常见 Skill 目录：Claude Code 为 `.claude/skills/`，Cursor 为 `.cursor/skills/`，Codex 为 `.agents/skills/`。

### 确认安装

安装后直接提出对应需求即可触发。若想确认，可以查看目标目录下是否出现对应 skill 文件夹，或让 Agent 列出当前可用的 skills。

## Skill 详解

### feishu-card-design

面向运维/监控场景的飞书告警卡片设计规范，覆盖五类卡片（巡检、告警、恢复、汇总、执行错误）的设计决策、首屏信息密度、Card 2.0 JSON 构建与验收评分。

适用请求：

- 「帮我设计一张 Redis 巡检卡片」
- 「评审这张告警卡片的首屏结构」
- 「根据这份数据生成 Card 2.0 JSON」

核心设计原则：

- **先定格式**：卡片只是众多格式之一，先判断是否值得用卡片（需要一眼读阈值、需要分钟级决策等），否则用纯文本或摘要。
- **对象 · 结论标题**：如「订单缓存 · 连接使用率超阈」，而非笼统的「Redis 性能告警」。
- **风险分级排序**：不可用 > 数据可靠性 > 资源耗尽 > 性能 > 关注项，同级内按与阈值的偏差幅度排序。
- **首屏稀疏**：第一屏最多 7 个信息单元（标题、当前值、阈值、趋势、三个可比指标），其余放入折叠面板或详情。
- **移动端为验收标准**：以约 302px 窄屏预览为准，禁止横向滚动与截断关键值。
- **数据真实**：状态颜色严格由阈值规则推导，区分真 0、无数据、采集失败，不虚构原因与影响。

### multi-worktree

跨仓库需求工作区管理。首次运行会询问工作区根目录、代码根目录和分支命名模板，登记本机服务仓库；之后每个需求通过对话确认涉及的服务，自动为所有项目创建统一命名的分支与 worktree，并把关系记录进 sqlite。需求完成后可归档，之后随时恢复现场。

适用请求：

- 「这个需求涉及 api 和 web 两个服务，帮我建工作区」
- 「把这个需求的现场归档」
- 「恢复上个月的 XX 需求工作区」

说明：

- 运行时只需要 `git`、`sqlite3` 和 POSIX shell，不需要 Python。
- 没有 `sqlite3` 时只能按 SKILL.md 的手工步骤创建/移除 worktree；状态不会入库，`status`、`archive`、`restore` 不可用。
- 工作区根目录记录在 `git config --global multi-worktree.root`，其余状态存在工作区下的 `.multi-worktree.db`。
- 归档只清理登记过的 worktree，保留需求目录和用户文件；分支保留。

### skill-overlap-audit

当已安装的 Agent Skills 增多、职责相似或可能互相干扰时，盘点当前 Agent 可发现的个人级与项目级 skills，评估功能重复度、触发重叠、指令冲突、影响严重度和总体干扰风险，并检查同名副本漂移、资源冲突和同类技能拥挤。

特点：

- **纯规则、只读**：不执行 skill 代码，不修改、禁用或删除任何 skill。
- **可解释**：每项发现都引用来源路径和原文；风险分是启发式评估，不是运行概率。
- **按需核实**：默认只做静态分析；需要核对真实运行时，会先说明范围并申请授权，且只保留最小化的脱敏证据。

适用请求：

- 「检查一下我装的 skills 有没有重复或互相冲突」
- 「这两个 skill 会不会在同一类需求里打架？」
- 「只看静态文件分析；不要读取 Agent 日志」

## 我该用哪个？

| 你的情况 | 用这个 |
|---|---|
| 要设计或评审一张飞书告警/巡检卡片 | `feishu-card-design` |
| 一个需求要同时改多个仓库 | `multi-worktree` |
| 不确定该装哪个 skill、怀疑技能重复 | `skill-overlap-audit` |

## 目录结构

```
skill-lark/
├── skills/
│   ├── feishu-card-design/
│   │   ├── SKILL.md              # 设计原则与工作流程
│   │   ├── references/           # 格式、密度、组件、转置、验收等细则
│   │   └── agents/openai.yaml    # Codex UI 元数据
│   ├── multi-worktree/
│   │   ├── SKILL.md              # 初始化、建需求、归档/恢复流程
│   │   ├── scripts/
│   │   │   ├── mwt.sh            # 状态与 git 操作 CLI（sqlite 唯一事实来源）
│   │   │   └── test_mwt.py       # 集成测试（stdlib unittest）
│   │   └── agents/openai.yaml
│   └── skill-overlap-audit/
│       ├── SKILL.md              # 审计步骤：发现、读取、评分、报告、日志授权
│       └── agents/openai.yaml
└── docs/superpowers/             # 设计与实现计划（维护者参考）
```

## 开发与测试

运行 multi-worktree 的测试（测试脚本使用 Python，仅开发时需要）：

```bash
python3 -m unittest discover -s skills/multi-worktree/scripts -p "test_*.py" -v
```

新增 Skill 时：

- 每个 Skill 一个目录，主文档为 `SKILL.md`，frontmatter 至少包含 `name` 和 `description`；`description` 以 `Use when...` 开头，只写触发条件，不概括流程。
- 需要 Codex UI 元数据时，添加 `agents/openai.yaml`。
- 有脚本的 Skill 优先使用系统自带工具（`git`、`sqlite3`、POSIX shell），避免引入运行时依赖；测试可以使用 Python。
- 较大的设计决策写在 `docs/superpowers/specs/`，实现计划写在 `docs/superpowers/plans/`。
