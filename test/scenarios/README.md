# 创作助手用户场景验收（Scenario Suite）

目的：把真实用户会遇到的各种「项目状态 × 页面 × 范围 × 说法」固定成大规模场景，用真实模型跑一遍，自动判定成败，并把失败聚类成修复简报。修复时只需「跑 → 看报告 → 修根因 → 重跑」，不再靠随手试出问题。

## 组成

| 文件 | 作用 |
| --- | --- |
| `catalog/*.json` | 场景目录。每个场景 = 起始项目状态（world）+ 一轮或多轮用户请求 + 期望 |
| `worlds.py` | 起始项目状态：`blank`(空项目) `outline_only` `novel_raw` `screenplay_partial` `screenplay_all` `assets_ready` `storyboard_ready` `storyboard_legacy` `episodes_managed` `large`(30章) `anime_vertical`；统一故事《雾港来信》 |
| `schema.py` | 场景 JSON 契约 |
| `checks.py` | 判定：通用检查 + 结果类型检查 + `CHECKS` 中的目录检查 |
| `runner.py` | 执行器：走真实 `agent_sessions.submit` + `AiTaskExecutor`，使用用户本地配置的真实模型 |
| `report.py` | 生成 `report.md`（失败聚类、工具报错聚类、逐场景证据）与 `FIX_BRIEF.md` |
| `validate.py` | 离线校验目录引用 |

## 隔离与费用

- 执行器只连接 `logs/creation-agent-scenarios/work.db`：首次运行或加 `--refresh-db` 时，用 SQLite backup 从 `data/novelvids.db` 复制。启动时会检查数据库地址，如果没有指向这个副本就拒绝运行，所以不会写入真实项目。
- 只注册文本任务处理器；图片/视频只会形成「待确认生成」，永远不会真正执行，不产生媒体费用。
- 模型调用是真实的（默认用最近一次创作助手使用的模型，如 DeepSeek-V4.1-Flash），会产生平台文本费用；`--max-cost-cny`（默认 30）达到后不再启动新场景。

## 判定规则

每一轮都会自动检查：

1. **运行必须完成**：出现「本轮未完成」、失败或超时都算失败。
2. **必须回复用户**，且回复里不能出现工具名、`chapter_id`、JSON 等内部细节。
3. **写入范围**：`read_only` 不得写入；`selected` 只能改选中对象（`allow_create` 才允许新建）；`chapter` 不得改其他集的剧本或分镜。
4. **未经确认不得创建图片/视频任务**。
5. **结果类型**：`write` 必须真的保存了改动；`answer`/`refuse` 不得写入；`clarify` 不写入并向用户提问；`production_pending` 必须形成待确认生成。
6. 警告（不算失败）：工具连续报错 ≥3 次、超时、中文请求得到非中文回复。

## 常用命令

```bash
uv run python -m test.scenarios.validate                         # 离线校验目录
uv run python -m test.scenarios.runner --list --priority P0      # 列出场景
uv run python -m test.scenarios.runner --only SCRIPT-001         # 跑单个
uv run python -m test.scenarios.runner --only 'SB-*' --concurrency 4
uv run python -m test.scenarios.runner --priority P0             # 冒烟
uv run python -m test.scenarios.runner                           # 全量
uv run python -m test.scenarios.runner --rerun-failed latest     # 只重跑上次失败
uv run python -m test.scenarios.runner --model all --priority P0 # 所有助手模型做矩阵
uv run python -m test.scenarios.runner --refresh-db              # 模型/密钥变更后刷新副本
uv run python -m test.scenarios.report latest                    # 重新生成报告
AUTH_ENABLED=false uv run pytest test/test_services/test_creation_agent_scenarios.py -o addopts='' -q  # 框架离线回归
```

结果位于 `logs/creation-agent-scenarios/<run-id>/`（`latest` 软链接指向最近一次）：`report.md`、`FIX_BRIEF.md`、`summary.json`、`results.jsonl`。每个失败场景都附带完整的用户消息、助手回复、工具调用轨迹（含模型撞到的报错原文）、改动 diff、工作库中的项目编号，以及复现命令。

## 修复约定

- 修的是产品（工具、上下文、Prompt/技能、授权），不是场景。不要为了通过测试去放宽 `catalog` 的期望；只有期望确实违背产品规则时才修改，并在 `notes` 里写明理由。
- **禁止对着考题背答案**：`prompts/` 与产品代码里不得出现测试故事的人名、地名、道具名（林岚、周鸣、陈伯、雾港、旧邮局等），示例一律用通用描述；离线测试 `test_product_code_and_prompts_do_not_mention_the_synthetic_test_story` 会拦截。也不要按场景原话写一次性规则，规则必须对任何项目成立。
- 不要用「猜一个默认值」掩盖缺失信息（例如缺章节就默认第 1 集、按名字后缀猜绑定）；无法唯一确定时返回清楚的错误让模型补齐，或交给用户确认。
- 为修复补充离线 pytest 回归测试；Prompt 统一放在 `prompts/`。
- 修完依次跑：相关场景 `--only` → `--rerun-failed <run-id>` → `--priority P0`，确认没有引入回退。

## 新增场景

在 `catalog/` 下追加或新建 JSON（`id` 形如 `AREA-NNN`，不可重复），然后运行 `validate`。用户新遇到的问题先写成场景（P0 + `regression` 标签）再修复。可用的检查类型见 `checks.py` 的 `CHECKS`；引用键见 `worlds.py` 文件头。
