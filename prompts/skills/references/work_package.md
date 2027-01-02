# 作品包与 MCP 同步 v2

各创作技能可独立安装、独立交稿，也可接收已有上游文件或直接连接猫影工作台现有作品。写作与同步分开：用户仅要求创作、修订或交付文件时，不调用写入工具。只有用户明确要求同步或写入猫影时，才调用 MCP 写入工具；不要求猫影配置模型或启动内置创作助手，MCP 同步不会自动触发模型调用或扣费。未连接 MCP 时仍交付文件，不宣称已入库。

## 两种协同模式

1. **连接工作台已有作品（推荐在线协同）**：
   - 先调用只读工具 `list_projects` 查找作品，再用 `read_project`（可传 `novel_id` 或已绑定的 `work_id`）查看作品设置、分集目录、资产形态、已入库故事记忆及生成/成片进度。
   - 若作品由网页工作台或创作助手创建、尚未登记稳定 ID（或工作台中新增了未登记的分集、资产、形态、镜头），在用户确认写入前先调用 `bind_project`（`novel_id, request_id, confirmed:true`）完成无损绑定与增量纳管。
   - 绑定后即可直接调用 `update_project`、`upsert_episode`、`upsert_asset`、`remove_asset`、`insert_shot`、`update_shot`、`remove_shot`、`reorder_shots` 进行细粒度增量协同；纯文本与元数据修改无需本地作品包目录（`directory` 可省略）。
2. **本地作品包整集交付与导入**：
   - 一集目录内：`episode.json` 清单（有本集小说原文时用可选字段 `source_text` 指向包内 UTF-8 原文文件）、可阅读的 `screenplay.md`、`assets.json`、`storyboard.json`，可选 `media/`。
   - 还未做完的阶段保留已完成文件，后续技能接着写；不要为满足整集导入而编造未完成的资产或镜头。没有镜头时可用空 `shots`；资产设计未完成时保留原始材料，确认后才填写 `assets`。

## 文件交接与字段协议

- `screenplay` 技能将导演稿写入 `screenplay.md`。随包交付本集小说原文时，另存 `source.txt`，在 `episode.json` 指定 `"source_text": "source.txt"`；只有导演稿时省略 `source_text`。`originals` 是归档附录，以 `source_text` 指定阅读页的原文。收到上游材料时保留已有标识。
- `assets` 技能接收剧本与资产连续性记录，交付 `assets.json`；形态 ID 独立于资产 ID。
- `storyboard` 技能接收剧本、资产或已有分镜，交付 `storyboard.json`；保留八栏通用稿与已完成专项稿，每镜 `drafts.general` 对应本镜 `prompt`；专项稿（如 `seedance_2`、`seedance_2_5`、`minimax_h3`、`happywan`、`wan_3`）以目标模型为键，挂回同一稳定镜头 ID。

`episode.json` 示例（兼容 `format_version: 1`）：

```json
{
  "format_version": 1,
  "work": {"id": "work-example", "name": "示例作品"},
  "episode": {"id": "ep-001", "name": "第一集"},
  "number": 1,
  "aspect_ratio": "16:9",
  "resolution": "1080p",
  "style_key": "xianxia-3d",
  "storyboard_enabled": true,
  "shot_duration_max": 15,
  "story_outline": "故事主线大纲（可选）",
  "project_type": "古风仙侠（可选）",
  "project_setting": "世界观与核心设定（可选）",
  "audiovisual_guidance": "全剧视听语言指导（可选）",
  "narrator_voice_id": null,
  "language": "zh",
  "screenplay": "screenplay.md",
  "assets": "assets.json",
  "storyboard": "storyboard.json",
  "originals": ["original.md", "general-eight-columns.md", "specialized.md"]
}
```

新作品在清单中写入用户确认的作品默认 `style_key`（含团队自定义风格 `custom:<id>`）或 `custom_style_prompt`，逐镜故事版开关写 `storyboard_enabled`，可选配置 `resolution`、`shot_duration_max`、`story_outline`、`project_setting`、`audiovisual_guidance` 与旁白音色 `narrator_voice_id`（通过 `list_voices` 查询）。可通过 `read_creation_standards` 工具或 `novelvids://standards/*` MCP 资源实时读取当前环境支持的画幅、清晰度、风格、视频模型能力与输出协议。

## 视频重制

普通剧本省略 `workflow_kind`（默认 `script`）。已完成视频拆解的重制作品使用同一套文件与 MCP 工具，在 `episode.json` 增加：

```json
{
  "workflow_kind": "remake",
  "remake_source": {"path": "media/source.mp4"}
}
```

将实际来源视频复制到上述包内相对路径，只支持可读取的 MP4/MOV。原视频的时长、尺寸和校验和由服务端读取，不能填写猜测值。沿用作品包单文件 256 MiB、总计 1 GiB 的限制，来源视频不超过 20 分钟。每集一份来源视频；多集按同一 `work.id`、不同 `episode.id` 和 `number` 逐集导入，不能在同一作品中混用 `script` 与 `remake`。

重制包必须已有拆解镜头。每镜额外提供 `"source_range":{"start":0,"end":2.5}`，单位为秒、相对本集原视频，且结束时间不超出原视频时长。它记录原片出处，独立于改编后镜头 `duration`。重制导入保存原视频和已完成的资产、分镜，将本集标记为分镜就绪，不调用模型、不创建拆解任务、不触发扣费。单镜修改或插镜可设置 `source_range`；来源视频不可通过单镜修改替换。

## 稳定 ID、资产形态与音色绑定

`work`、`episode`、场、镜头、资产、形态均用持久 ID（字母数字、点、短横线、下划线，最长 120 字符）。首次创建可用 UUID；显示名、数组位置、镜头编号和猫影数据库主键不能当 ID。插镜、改名、改序保留 ID；复制为新作品才新建 ID。同作品跨集复用相同资产/形态 ID；续集 `import_episode` 允许在未改动原基础资产与既有形态的前提下为已有资产追加新衍生形态，若需修改已有资产或形态设定请使用 `upsert_asset`。

`assets.json`：顶层 `assets` 数组；每项字段为 `id, name, kind, description, prompt, aliases, variants, media, image_references, voice_reference_id, reference_layout`。`kind` 只用 `person/group/scene/item`；`prompt` 必须符合当前资产协议，完整提示词原样保存。`variants` 每项为 `id, name, description, prompt, media, image_references, voice_reference_id`，形态 ID 在作品内唯一。人物和群像可通过 `voice_reference_id` 绑定 `list_voices` 中的参考音色；场景与道具不支持绑定音色。`media` 为 `[{"path":"media/person.png","role":"main"}]`，资产图片用途 `main/angle_1/angle_2/reference`，其他文件用途 `video/audio/blocking/storyboard`。群像用 `group`，动物用 `person`。不要添加商品或真人数字人。

资产和形态均可提供 `image_references`，每项为 `{"asset_id":"资产稳定ID","variant_id":null}` 或指向该资产已登记形态的稳定 ID。衍生形态默认引用所属资产主形象；字段可增加其他参考来源。引用必须在同一作品登记，不能引用自己、错配资产与形态或形成依赖循环。

## 分镜、人声时间轴与制作图

`storyboard.json`：

```json
{
  "scenes": [{"id":"sc-a","name":"牛棚·内·薄暮"}],
  "shots": [{
    "id":"shot-a", "name":"第四镜", "scene_id":"sc-a",
    "description":"少年听见门外喊声，扬声回应。", "duration":14,
    "prompt":"已确认的完整视频提示词原文",
    "structure":{},
    "drafts":{"general":"八栏通用稿原文", "seedance_2_5":"已有专项稿原文"},
    "visual":[{"asset_id":"boy","variant_id":null}],
    "voices":[
      {"asset_id":"woman","mode":"offscreen","text":"开饭了！","start":10,"end":12},
      {"asset_id":"boy","mode":"dialogue","text":"来了！","start":12.5,"end":13.5}
    ],
    "media":[]
  }]
}
```

`visual` 与通用提示词的角色、道具、场景参考栏使用同一份出镜名单。同一镜头可为同一 `asset_id` 列出不同 `variant_id` 的多条 `visual` 引用，基础形象用 `variant_id=null`。仅声音角色写入 `voices`；`text` 只存说出的原话，`mode` 区分 `dialogue`（开口对白）、`offscreen`（画外声音）、`os`（心声、嘴唇不动）、`narration`（旁白）；时间相对本镜，声音资产须在 `assets` 登记。逐镜已有的线稿故事版与空间定位图分别登记在该镜 `media`，`role` 使用 `storyboard` 和 `blocking`。若镜头在工作台挂载了用户参考视频/图片/音频，`read_episode` 单镜或 `include_all_shots:true` 会一并返回 `reference_media`（含标准 `@{参考视频:...}` 引用语法及当前视频模型时长上限提示）。

所有本地包文件须是授权目录内的相对路径，不得越界、链接到包外或引用隐藏文件。媒体归档自动适配当前部署的存储后端（本地 `/media/` 或云端 OSS/CDN 对象存储）。

## MCP 工具清单与并发协议

- **发现与规范（只读）**：
  - `list_projects`：搜索与列出当前可访问作品及绑定状态。
  - `read_project`：读取作品全局设置、分集摘要、资产与形态、已入库故事记忆（`story_memory`）及视频/成片生产状态（`production`）。
  - `read_episode`：读取分集与镜头版本；传 `shot_id` 或 `include_all_shots:true` 读取镜头完整内容与参考素材，传 `include_script:true` 读取导演剧本与原文，传 `include_assets:true` 读取资产，传 `include_production:true` 读取各镜头生成视频与本集成片导出记录。
  - `list_voices`：查询可用参考音色列表。
  - `read_creation_standards`（及 MCP `resources/list`、`resources/read`）：读取实时风格、画幅、视频模型能力与创作输出契约。
- **作品与分集写入（均需 `request_id` 与 `confirmed:true`）**：
  - `bind_project`：为工作台已有作品及新增对象绑定稳定 ID（幂等，可重复调用以纳管工作台新建对象）。
  - `update_project`：按 `base_version` 更新作品全局设置、故事大纲、项目设定、视听指导与旁白音色（修改大纲或设定会自动标记故事记忆待复核）。
  - `import_episode`：从本地包目录首次导入整集剧本或重制作品包，并写出 `sync-receipt.json`。
  - `upsert_episode`：新建普通剧本分集，或按 `base_version` 更新已有分集的标题、导演剧本（`screenplay`）、小说原文（`source_text`）与场次目录。
- **资产与分镜细粒度编辑（均需 `request_id` 与 `confirmed:true`）**：
  - `upsert_asset` / `remove_asset`：新建、按 `base_version` 更新（重命名时自动同步分镜 `@{角色名}` 引用）或软归档未被引用的资产与形态。
  - `insert_shot`：在分集开头（`at_start:true`）、结尾或指定 `after_shot_id` 后插入单条新镜头，绝不删除或覆盖既有镜头。
  - `update_shot`：按 `base_version` 局部更新单条镜头（纯文本/引用更新可省略 `directory`；更新本地 `media` 时传 `directory`）。
  - `remove_shot` / `reorder_shots`：软归档空闲镜头或重排整集镜头顺序；插镜、删镜与改序均不改变其余镜头的内容 `version`。

遇 `version_conflict`，必须展示本地与猫影当前内容差异，停下写入并让用户确认合并；禁止自动取最新版本强制覆盖重试。`request_id_reused` 表示同一 `request_id` 提交了不同内容，应新建请求 ID；相同请求原样重试则返回原回执。

## 本地及 PostgreSQL / 云存储部署

运行 MCP 的机器必须能访问授权作品目录、猫影数据库及该部署配置的媒体存储（本地 `MEDIA_PATH` 或系统设置中启用的云端 OSS）；支持 SQLite 和 PostgreSQL。先启动猫影应用完成初始化，再在同一部署环境运行：

```sh
uv run python -m services.local_mcp.server --allow-root /path/to/approved-packages --app-url https://your-studio.example
```

登录模式下，首次调用返回猫影连接页；让用户在浏览器中用已有登录选择目标团队并确认，再在同一 MCP 进程重试。只读工具支持团队 `viewer` 角色调用，写入工具要求 `creator` 或 `admin` 角色；每次操作实时校验登录会话与团队成员权限。
