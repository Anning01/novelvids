# 导演站位、跨画风美学与多类型镜头调度

## 1. 分镜级六维全局画面条件

每条分镜在展开逐镜列表前，先确立统一的六维导演基准，锁定本段的成像介质、光影方向与空间关系：

1. **`visual_style_anchor` + `shots[].visual_aesthetic`（`[画面美学风格]` 的“全剧固定前缀 + 随场光影后缀”两段式结构）**：
   - 视频模型对美学栏开头的定调词极为敏感。为保证同一部剧从第 1 集首场到末场（及跨集）视觉画风绝对统一，平台将 `[画面美学风格]` 拆分为**全剧恒定前半句**与**随场变化后半句**两部分拼装：
     1. **第一部分：顶层 `visual_style_anchor`（全剧恒定前缀，整集只定一次）**：
        - 若任务上下文已给出 `project.visual_style_anchor`，直接原样沿用；否则严格依据 `project.style_label` 与 `project.style` 提炼 **2–3 个纯技术的「成像介质 + 镜头光学/作画渲染基准」英文词组**，整个项目所有场次共用同一开头，绝不随场次更替：
          - 真人实拍示例：`Live-action digital cinema, natural spherical prime lens` 或 `35mm motion-picture film, anamorphic prime optics`；
          - 3D 动画示例（**禁写 ARRI/RED/Sony 等实拍器材**）：`Feature-grade realistic 3D CG animation, virtual cinema prime lens, stylized PBR rendering`；
          - 2D 动画示例（**禁写实拍器材与三维 PBR**）：`2D cel-animated feature, uniform crisp hand-drawn keyline, multi-plane compositing`。
     2. **第二部分：每条分镜的 `visual_aesthetic`（随场光影与材质后半句）**：
        - **无需重复前缀**，仅针对当前场次填写 **「本场主光质感与方向 + 色调与反差层级 + 环境表面材质与颗粒/光效质感」**（例如：`low warm morning backlight, cool shaded stone textures, translucent steam, subtle film grain`）。
        - 同一 `source_scene_number` 跨多条拆段时保持 `visual_aesthetic` 一致；切换新场号后随新场景的光源与空间材质更新。
   - **三条红线禁令（前后两部分均须严格遵守）**：
     - **严禁写入戏剧题材或类型标签词**（如 `horror`、`woodland horror`、`comedy`、`romance`、`intimate drama`、`contemplative cinema`、`school anime`、`fantasy city anime`），避免同一部剧在各场之间发生类型画风漂移；
     - **严禁写入人物动作、姿态或具体剧情词**（如 `cycling poses`、`comedic pose changes`、`sword fight`、`running`），动作一律写在子镜头的 `visual_action` 中；
     - **严禁写入 `16:9`、`9:16` 画幅比例、分辨率或帧率参数**。

2. **`environment_lighting`（`[环境光影]`）**：
   - 具体写明 **主光源性质、入射方向与色温**、**辅光来源与光比强弱**，以及 **人物受光面与空间阴影落点**。不写“光线唯美”“光影自然”等无方向空话。

3. **`character_blocking`（`[人物站位]`）**：
   - 用 1–2 句锁定本分镜**第 1 个子镜头开场瞬间**所有**画面可见人物**的空间方位、姿态、朝向、彼此间距及手中可见器物（不写藏在暗处尚未露面或收纳在袋中不可见的物品）。
   - **同场拆段终态接力**：同一场号拆为多段时，后一段的 `character_blocking` 必须准确承接前一段末尾子镜头结束时的人物位置、朝向与器物归属。

4. **`content_summary`（`[内容概述]`）**：
   - 用 1–2 句精炼叙事句概括本分镜内的核心事件推进、动作因果与人物状态变化。

5. **`emotional_tone`（`[情绪氛围]`）**：
   - 提炼 **3–4 个贴合当前题材与本段戏剧心理演进的情绪词**（中文用顿号 `、` 分隔，英文用逗号分隔），例如 `克制、试探、紧绷`、`忙乱、停顿、尴尬、释然`、`肃穆、暗涌、决断`、`松弛、好奇、警觉`。

6. **`continuity_requirements`（`[要求]`）**：
   - 保持简明精炼的一句话：`保持轴线和视线方向一致，画面干净。`（英文：`Maintain a consistent axis and eyeline direction. Keep the frame clean.`）。不在此处重复堆砌站位或禁字幕长句。

---

## 2. 多类型场景的镜头调度语法

### 2.1 标准景别、机位与运镜词表
- `shot_size`（景别）：`远景`、`全景`、`中全景`、`中景`、`中近景`、`近景`、`特写`、`极特写`（英文：`Extreme long shot`、`Full shot`、`Medium full shot`、`Medium shot`、`Medium close-up`、`Close shot`、`Close-up`、`Extreme close-up`）。
- `camera_angle`（机位）：`平视`、`仰视`、`俯视`、`侧视`、`过肩镜头`、`主观视角`（英文：`Eye level`、`Low angle`、`High angle`、`Side angle`、`Over-the-shoulder`、`POV`）。
- `camera_movement`（运镜）：`固定`、`推进`、`后退`、`平摇`、`上下摇`、`跟随`、`上升`、`下降`、`环绕`（英文：`Static`、`Push in`、`Pull back`、`Pan`、`Tilt`、`Tracking`、`Ascending`、`Descending`、`Orbit`）。

### 2.2 按戏剧类型选用调度策略
- **双人对话与心理博弈**：坚守 180° 轴线，结合 `过肩镜头`、`平视/仰俯视` 心理势能对比与**景深移焦**（前景人物或器物与后景反应者之间的焦点切换）表现立场变化，避免机械呆板的正反打。
- **三人以上群戏与公共空间**：先以 `全景/中全景` 或带前景人物肩背的纵深镜头确立主空间轴线与各方方位层级（如主位、两侧、队列或围拢关系），随后切入单人或双人局部近景时严格维持视线左右朝向自洽，并穿插在场旁观者的 `1.5s–2s` 微反应镜头增强空间在场感。
- **动作打斗、追逐与能量爆发**：拒绝笼统写“双方激烈交战”，按 **「起势蓄力（特写/中景重心与器械准备）→ 接触撞击点（1s–1.5s 近景/侧视受击形变或格挡迸射）→ 动量释放与位移（全景平摇/高速跟随展现滑退、翻滚或追击路线）」** 三拍拆解，标清攻防运动方向与空间参照物；若涉及超自然异象或精神空间交锋，同样具象化为明确的色彩形体碰撞、尺度对比与光影震荡。
- **悬疑潜行与信息延后揭示**：善用门框/立柱/器物前景局部遮挡、未知主体先露局部阴影或轮廓再入光区、`主观视角（POV）` 配视线落点反常细节特写，用克制的 `固定` 或缓慢 `推进` 积蓄张力。
- **轻喜剧与生活流反差**：以自然明快的构图铺垫角色一本正经的动作或夸口，紧接 `1.5s–2s` 的**节拍停顿、器物小意外或对手戏角色习以为常的平淡反应**形成错位反差，再用当事人顺手掩饰或松一口气的肢体动作收住笑点。

### 2.3 子镜头动作铁律：`opening_state` + `visual_action`
- **`opening_state`（开镜初始状态）**：写明本镜第 0 帧画面主体、位置与静态起始姿态（不含外层圆括号）。
- **`visual_action`（连续可见动作）**：紧接起始态写出摄影机可直接拍到的物理动作、重心变化、眼神流转、口型开合或焦点转移。**严禁写不可拍摄的抽象心理总结词**（如“心中十分震惊”、“气氛尴尬”、“暗自思索”），一律转化为可观察的面部肌肉、呼吸起伏与手脚动作。

---

## 3. 全套人声模式、角色引用完整性、屏显转化与音效规范

- **五种 `dialogue_mode` 与说话人完整性约束**：
  1. **`"none"`（无对白）**：`dialogue_speaker` 填 `null`，`offscreen_source` 填 `null`，`dialogue_tone` 与 `dialogue_text` 填 `""`。
  2. **`"onscreen"`（画内对白）**：说话人在画面内开口说话。**`dialogue_speaker` 必须从上下文已登记的 `人物` 标准名中选择**（`offscreen_source` 填 `null`），严禁填写真名以外的别名、错字或未建卡名称；`visual_action` **必须写出说话人匹配情绪的面部表情与嘴唇开合动作**，同框听者保持自然闭口；`dialogue_text` 忠实保留原台词。
  3. **`"os"`（角色内心独白）**：角色心声。**`dialogue_speaker` 同样必须从已登记的 `人物` 标准名中选择**（`offscreen_source` 填 `null`）；无论该角色此时是否在画面内，**画面中角色嘴唇必须保持闭合，严禁做说话口型**，以眼神凝定、呼吸变化或手部动作承载心声；`note` 填写 `内心独白（OS）`（英文：`Inner monologue (OS)`）。
  4. **`"offscreen"`（画外对白）**：声源人物不在当前画面内开口。若发声者属于已登记角色（如在门外、走廊另一端或电话那头的已建卡角色），在 `dialogue_speaker` 选其标准名且 `offscreen_source` 填 `null`；**仅当发声者是未建卡的画外声源**（如剧本 `仅声音` 标注的电话客服、电台播音，或未单独建卡的路人零星背景议论）时，`dialogue_speaker` 填 `null`，并在 `offscreen_source` 填写该画外声源名称，画面聚焦在场已登记角色的反应或局部环境，不编造未建卡的画内说话人。
  5. **`"narration"`（叙事旁白）**：第三人称叙事旁白，`dialogue_speaker` 填 `"旁白"`（英文 `"Narrator"`），`offscreen_source` 填 `null`，画面同步呈现与旁白信息呼应的环境推进或人物行动，画内人物不替旁白对口型。
- **实物文字载体与 `【屏显】` 的视觉化**：
  - 成片全程禁止叠加后期悬浮字幕或花字；当文本涉及文字媒介（如墙面挂钟刻度、老式电报单字迹、仪表盘指针读数、木牌刻字）时，将其拍成**画面内实物载体的特写镜头**，或结合角色视线反应与对白传达信息。
- **音效（`sound_effects`）克制点睛**：
  - 仅在有明确物理交互、环境特征或戏剧转折声响时写出具体音效（如茶杯落碟清响、老旧门轴吱呀声、皮鞋踏过积水声、远处汽笛声）；常规对白无特殊声响时直接填 `无`（英文：`None`）。
