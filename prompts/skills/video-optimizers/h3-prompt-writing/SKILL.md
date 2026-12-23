---
name: h3-prompt-writing
description: 编写 MiniMax H3 视频生成提示词（支持文生音视频 T2VA、首帧生视频 I2VA、首尾帧 FL2VA、尾帧 L2VA 与全模态参考 Ref2VA）。用于将分镜与多模态参考素材编译为 H3 官方提示词结构，编排时间轴画面动作、环境声场与非叙事配乐，并绑定图片、视频与音频参考编号。
compatibility: 纯本地文本规范技能，不依赖外部接口或命令行工具。
---

# MiniMax H3 视频提示词写作规范

## 工作流程

1. 识别当前生成模式：基础文生视频 `T2VA`、首帧驱动 `I2VA`、首尾帧驱动 `FL2VA`、尾帧收敛 `L2VA`，或多素材全参考模式 `Ref2VA`。
2. 基础文本与关键帧模式（`T2VA / I2VA / FL2VA / L2VA`）：阅读 `references/base-en.txt`，严格按三段式核心字段输出。
3. 多素材全参考模式（`Ref2VA`，含角色/场景/道具设定图或参考音视频）：阅读 `references/ref-en.txt`，严格按六段式全参考结构输出。
4. 保留所选模式规定的**固定字段名、段落顺序、引用标签（`<Subject N>` / `<Picture N>` / `<Video N>` / `<Audio N>` / `[Shot N]`）与时间轴格式**。

## 基础与关键帧模式（T2VA / I2VA / FL2VA / L2VA）

- **T2VA**：从纯文本构建完整的视听时间轴。
- **I2VA**：以首帧图像为 `0.00` 秒起点向前连续展开动作。
- **FL2VA**：规划从首帧连续过渡并收敛至尾帧的完整动作与运镜路径。
- **L2VA**：推断合理前序开场并在结尾平滑落入指定尾帧。

按 `references/base-en.txt` 规定的顺序依次输出 `integrated_multimodal_description`、`overall_soundscape` 与 `non_diegetic_music`。

## 全参考模式（Ref2VA）

全参考改写依次输出六个固定字段：`subject_definitions`、`summary`、`retention_analysis`、`detailed_description`、`overall_soundscape`、`non_diegetic_music`。引用标签在所有段落中保持唯一且前后一致。详见 `references/ref-en.txt`。

## 输出与语言规范

- **语言跟随任务语言**：正文描写遵循当前项目的任务语言（中文短剧项目全程使用**简体中文**撰写画面、动作、运镜与声效描述；英文项目使用英文）；仅保留 H3 官方协议字段名与尖括号/方括号标签（如 `integrated_multimodal_description:`、`[Shot 1]`、`<Subject 1>`、`<Picture 1>`、`<d>...</d>`）。
- **台词与画面文字保真**：角色对白、旁白、歌词及画面内可见文字严格保留原语种原文，包裹在 `<d>台词原文</d>` 中。
- **具象视听表达**：每个镜头必须写清构图景别、主体外貌与空间站位、环境光影、连续动作过程、机位运动（运动方式 + 幅度 + 速度）、同步现场声效，以及参考素材生效的确切时刻。
- **严禁笼统概括**：禁止写成剧情摘要，禁止出现未定义的悬空引用标签，总动作与台词时长必须与目标视频时长（4–15 秒）严丝合缝。
