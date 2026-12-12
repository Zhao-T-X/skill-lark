# skill-lark

[![skills.sh](https://skills.sh/b/Zhao-T-X/skill-lark)](https://skills.sh/Zhao-T-X/skill-lark)

Agent Skill 集合。当前包含三个 Skill：

- `feishu-card-design`：设计、改进、评审或实现飞书交互式 Card 2.0 监控告警卡片，以移动端优先为核心，让读者在首屏即可看清**受影响对象、异常问题、影响范围**。
- `multi-worktree`：跨仓库需求工作区——对话确认需求涉及的服务后，一次性为所有项目建分支、建 worktree，并支持归档与恢复。
- `skill-overlap-audit`：盘点当前 Agent 可发现的 skills，识别功能重复、触发重叠和指令冲突，并提供有证据的风险评估与整理建议。

## 安装

### 通过 skills CLI（推荐）

```bash
npx skills add Zhao-T-X/skill-lark
```

只安装 `feishu-card-design` 这一个 Skill：

```bash
npx skills add Zhao-T-X/skill-lark --skill feishu-card-design
```

只安装 `multi-worktree` 这一个 Skill：

```bash
npx skills add Zhao-T-X/skill-lark --skill multi-worktree
```

只安装 `skill-overlap-audit` 这一个 Skill：

```bash
npx skills add Zhao-T-X/skill-lark --skill skill-overlap-audit
```

CLI 会自动识别当前使用的 Agent（Claude Code、Cursor、Windsurf 等）并安装到对应目录，也可用 `-a` 指定目标：

```bash
npx skills add Zhao-T-X/skill-lark -a claude-code
```

### 手动安装

克隆仓库后，将 `skills/feishu-card-design/` 复制到你的 Agent Skill 目录：

```bash
git clone https://github.com/Zhao-T-X/skill-lark.git
cp -r skill-lark/skills/feishu-card-design .claude/skills/   # Claude Code 示例
```

其他 Agent 的 Skill 目录：Cursor 为 `.cursor/skills/`，Codex 为 `.agents/skills/`。

安装后在对话中提出卡片设计需求即可自动触发。

## Skill 一览

### feishu-card-design

面向运维/监控场景的飞书告警卡片设计规范，覆盖五类卡片（巡检、告警、恢复、汇总、执行错误）的设计决策、首屏信息密度、Card 2.0 JSON 构建与验收评分。适用请求示例：

- 「帮我设计一张 Redis 巡检卡片」
- 「评审这张告警卡片的首屏结构」
- 「根据这份数据生成 Card 2.0 JSON」

### multi-worktree

跨仓库需求工作区管理。首次运行登记本机服务仓库清单与分支命名习惯（存 sqlite），之后每个需求通过对话确认涉及的服务，自动为所有项目创建统一命名的分支与 worktree，归档后可随时恢复现场。适用请求示例：

- 「这个需求涉及 api 和 web 两个服务，帮我建工作区」
- 「把这个需求的现场归档」
- 「恢复上个月的 XX 需求工作区」

### skill-overlap-audit

当已安装的 Agent Skills 增多、职责相似或可能互相干扰时，盘点当前 Agent 可发现的个人级与项目级 skills，分别评估功能重复度、触发重叠、指令冲突和总体干扰风险。默认只读 skill 文件，给出引用证据与建议；风险分是启发式评估，不是运行概率。需要核实真实运行情况时，会先申请授权再查看指定记录。适用请求示例：

- 「检查一下我装的 skills 有没有重复或互相冲突」
- 「这两个 skill 会不会在同一类需求里打架？」
- 「只看静态文件分析；不要读取 Agent 日志」

## 目录结构

```
skill-lark/
├── skills/
│   ├── feishu-card-design/
│   │   ├── SKILL.md              # Skill 主文档：设计原则与工作流程
│   │   ├── references/
│   │   │   ├── format.md         # 格式选择决策表（卡片 vs 列表 vs 文档）
│   │   │   ├── density.md        # 首屏信息密度预算与突出层级
│   │   │   ├── components.md     # Card 2.0 组件标签选择指南
│   │   │   ├── transpose.md      # 宽表格转置为分组块的方法
│   │   │   ├── acceptance.md     # 卡片评分与验收检查清单
│   │   │   └── refinements.md    # 已知差距与源设计规范的调和说明
│   │   └── agents/
│   │       └── openai.yaml       # Codex UI 元数据
│   ├── multi-worktree/
│   │   ├── SKILL.md              # 初始化、建需求、归档/恢复流程
│   │   ├── scripts/
│   │   │   ├── mwt.py            # 状态与 git 操作 CLI（sqlite 唯一事实来源）
│   │   │   └── test_mwt.py       # 集成测试（stdlib unittest）
│   │   └── agents/
│   │       └── openai.yaml       # Codex UI 元数据
│   └── skill-overlap-audit/
│       ├── SKILL.md              # 审计工作流与运行记录授权边界
│       ├── references/
│       │   ├── report-format.md  # 报告结构与证据要求
│       │   └── scoring-rubric.md # 评分维度、等级与置信度
│       ├── scripts/
│       │   ├── inventory.py      # 只读盘点与候选筛选（stdlib Python）
│       │   └── test_inventory.py # 发现与文件收集集成测试
│       └── agents/
│           └── openai.yaml       # Codex UI 元数据
```

## 核心设计原则

- **先定格式**：卡片只是众多格式之一，先判断是否值得用卡片（需要一眼读阈值、需要分钟级决策等），否则用纯文本或摘要。
- **对象 · 结论标题**：如「订单缓存 · 连接使用率超阈」，而非笼统的「Redis 性能告警」。
- **风险分级排序**：不可用 > 数据可靠性 > 资源耗尽 > 性能 > 关注项，同级内按与阈值的偏差幅度排序。
- **首屏稀疏**：第一屏最多 7 个信息单元（标题、当前值、阈值、趋势、三个可比指标），其余放入折叠面板或详情。
- **移动端为验收标准**：以约 302px 窄屏预览为准，禁止横向滚动与截断关键值。
- **数据真实**：状态颜色严格由阈值规则推导，区分真 0、无数据、采集失败，不虚构原因与影响。
