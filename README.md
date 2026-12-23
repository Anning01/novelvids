<p align="center">
  <img src="docs/images/logo.png" width="120" alt="猫影短剧 · NovelVids">
</p>

<h1 align="center">猫影短剧 · NovelVids</h1>

<p align="center">
  <strong>开源 AI 漫剧与短剧全流程创作工作台</strong><br>
  从小说剧本、角色设定、分镜设计，到 AI 生图生视频、爆款复刻、视频精修、多语出海与剪辑成片。
</p>

<p align="center">
  <a href="https://shortdramas.xiazq.com/"><img src="https://img.shields.io/badge/CatAPI-全场_0.7_折起-087f8c" alt="CatAPI · 全场 0.7 折起"></a>
  <a href="https://novelvids.xiazq.com/"><img src="https://img.shields.io/badge/猫影在线站-免安装即用-5b57e6" alt="猫影短剧在线站"></a>
  <a href="https://github.com/Anning01/novelvids/releases"><img src="https://img.shields.io/github/v/release/Anning01/novelvids?color=6864e8" alt="GitHub Release"></a>
  <a href="https://gitee.com/An-ning/novel-vids"><img src="https://img.shields.io/badge/Gitee-国内镜像-c71d23" alt="Gitee 国内镜像"></a>
  <a href="https://space.bilibili.com/50125441/lists/9480329"><img src="https://img.shields.io/badge/Bilibili-教程合集-fb7299" alt="B 站教程合集"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e" alt="MIT License"></a>
</p>

<p align="center">
  <strong>简体中文</strong> &nbsp;|&nbsp; <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="#官方站点与-catapi-特惠">CatAPI 与在线站</a> ·
  <a href="#加入微信交流群">微信交流群</a> ·
  <a href="#视频教程与成片示例">教程与示例</a> ·
  <a href="#核心功能">核心功能</a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#本地快速开始">本地部署</a>
</p>

---

## 官方站点与 CatAPI 特惠

- **[CatAPI 模型开放平台（shortdramas.xiazq.com）](https://shortdramas.xiazq.com/)**（[模型广场](https://shortdramas.xiazq.com/model-plaza) · [接口文档](https://rjvutktiur.apifox.cn/)）— 一个 Key 通调 80+ 文本、生图、视频与配音模型；支持猫影工作台一键授权同步，也可直接接入 Claude Code、Codex、Cursor、Dify 等工具，按量计费、失败自动退款。
- **[猫影短剧在线站（novelvids.xiazq.com）](https://novelvids.xiazq.com/)** — 免安装，浏览器登录直接使用完整工作台，已内置全部 CatAPI 特惠模型。

| 类别 | 模型 | CatAPI 实付价 | 官方原价 | 折扣与说明 |
| :--- | :--- | :--- | :--- | :--- |
| **AI 生图** | **`GPT Image 2.6`** | **1K ¥0.02 / 张**（2K ¥0.024 · 4K ¥0.03） | 1K/2K ¥0.24 · 4K ¥0.48 | **约 0.8 折**，前 9 张参考图免费 |
| **AI 视频** | **`MiniMax H3`** | **768p ¥0.04 / 秒** · **1080p ¥0.05 / 秒** | 768p ¥0.50 · 1080p ¥0.80 | **0.8 折**，5 秒高清镜头仅 ¥0.20 |
| **AI 视频** | **`即梦 Seedance 2.5 / 2.0`** | 2.0 Mini **¥0.12/秒** · 2.0 **¥0.15/秒起** · 2.5 **¥0.18/秒起** | ¥0.48 ~ ¥1.50+/秒 | **2.5 折起**，按秒特惠组参考素材免费 |
| **AI 视频** | **`万相 HappyWan`** | **480p ¥0.12 / 秒** · **720p ¥0.18 ~ ¥0.25 / 秒** | 480p ¥0.30 · 720p ¥0.60 | **4 折起**，支持 4~45 秒与全能多参考 |
| **文本 / 编程** | **`GPT-5.2 ~ GPT-6` & `Codex`** | `gpt-6.2-sol` 输入 **¥0.14** / 输出 **¥0.70**（百万 Token） | $2 ~ $10 / 百万 Token | **0.07x~0.1x 倍率**（¥0.07~¥0.10 抵 $1） |

<p align="center">
  <a href="https://shortdramas.xiazq.com/model-plaza">
    <img src="docs/images/screenshots/catapi-plaza.jpg" width="960" alt="CatAPI 模型广场">
  </a>
</p>

---

## 加入微信交流群

<p align="center">
  <strong>扫码加入「猫影短剧 & CatAPI 微信交流群」</strong><br>
  获取实战教程与新模型福利，遇到问题群内直接解答 👇
</p>

<p align="center">
  <a href="https://shortdramas.xiazq.com/assets/group-C1fNjbHA.jpg">
    <img src="https://shortdramas.xiazq.com/assets/group-C1fNjbHA.jpg" width="240" alt="猫影短剧微信交流群二维码">
  </a>
</p>

---

## 视频教程与成片示例

**[在 B 站观看《猫影短剧》完整教程合集 →](https://space.bilibili.com/50125441/lists/9480329)**

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>重制工坊 · 换角对比</strong><br>
      <a href="docs/videos/remake-cast.gif"><img src="docs/videos/remake-cast.gif" width="100%" alt="真人原片与换角重制画面并排播放"></a><br>
      左为原片，右为换角重制，保留原片动作节奏。
    </td>
    <td width="50%" valign="top">
      <strong>视频精修 · 去水印与去硬字幕</strong><br>
      <a href="docs/videos/video-cleanup.gif"><img src="docs/videos/video-cleanup.gif" width="100%" alt="去水印和去硬字幕前后对比"></a><br>
      分界线扫过处一键擦除台标水印与底部硬字幕。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>短剧出海 · 多语种对照</strong><br>
      <a href="docs/videos/drama-localization.gif"><img src="docs/videos/drama-localization.gif" width="100%" alt="中文、英文、日文和西语译制对照"></a><br>
      同一片段译制为英、日、西等 30 种语言并克隆原声纹。
    </td>
    <td width="50%" valign="top">
      <strong>短剧成片 · 第 1 集节选</strong><br>
      <a href="docs/videos/episode-one.gif"><img src="docs/videos/episode-one.gif" width="100%" alt="短剧成片镜头节选"></a><br>
      跨镜头保持角色长相、服饰与光影一致。
    </td>
  </tr>
</table>

**完整有声成片**：[商业短片复刻](https://www.bilibili.com/video/BV1U74P6hEpx/) · [3D 仙侠漫剧](https://www.bilibili.com/video/BV1U74P6hEzD/)

---

## 核心功能

- **📖 小说转剧本 & 视觉风格库**：导入 `TXT / Word / PDF / Markdown` 自动分集，跨集**故事记忆**保持剧情连贯；支持选定项目视觉风格批量重绘全部资产。
- **🎭 角色三视图、换装与音色绑定**：统一管理角色三视图、衍生形态、场景与道具图，绑定专属 AI 配音音色，跨集保持长相与声线一致。
- **🎬 故事板 × 空间定位图 × 无限画布 × AI 助手**：支持生成俯视**空间定位图**核对人物站位与机位；**故事板**与**无限画布**自由切换，右侧 **AI 创作助手**支持选定单镜自然语言改稿并一键撤销。
- **🔄 重制工坊（爆款复刻）**：单视频、整文件夹或历史剧集一键拆出分镜与台词，替换成原创角色与新场景即可重拍同款故事。
- **🪄 视频精修四件套**：内置 **AI 去水印**、**AI 去硬字幕**、**1080p/2K/4K 视频超分**与 **SeedAudio 音效增强**。
- **🌍 短剧出海（30 语种译制）**：多集批量翻译配音，支持原角色声纹克隆、背景音保留、跨集统一译名表及外部 SRT 导入配音。
- **✂️ 多轨剪辑 & 24 款双色字幕**：工作台内直接编排分镜、BGM、贴纸与 **24 款剪映风格双色高清字幕**，一键合成导出成片。
- **🔌 开放接入与独立 Skills**：支持一键授权连接 [CatAPI](https://shortdramas.xiazq.com/) 或自定义模型，支持阿里云 OSS / Cloudflare R2 前端直传，内置创作 Skills 可导出至 Claude Code / Cursor 使用。

```mermaid
flowchart LR
    A["小说 / 参考视频"] --> B["剧本 · 故事记忆"]
    B --> C["角色 · 换装 · 场景 · 音色"]
    C --> D["故事板 · 空间定位图 · 画布 · AI 助手"]
    D --> E["AI 生图与生视频"]
    E --> F["精修 · 多轨剪辑 · 30语种出海"]
```

---

## 界面预览

<p align="center">
  <a href="docs/images/screenshots/home.jpg">
    <img src="docs/images/screenshots/home.jpg" width="960" alt="猫影短剧创作首页">
  </a>
</p>

| 剧本分集与项目设定 | 角色三视图、换装与场景资产 |
| :---: | :---: |
| [![剧本分集与项目设定](docs/images/screenshots/novel.jpg)](docs/images/screenshots/novel.jpg) | [![角色三视图与资产管理](docs/images/screenshots/asset.jpg)](docs/images/screenshots/asset.jpg) |

| 故事板 × 空间定位图 × AI 创作助手 | 无限画布多模态工作流 |
| :---: | :---: |
| [![故事板与 AI 创作助手](docs/images/screenshots/creation-agent.jpg)](docs/images/screenshots/creation-agent.jpg) | [![无限画布工作流](docs/images/screenshots/workbench.jpg)](docs/images/screenshots/workbench.jpg) |

| 重制工坊（单集 / 文件夹拆解复刻） | 视频精修四件套（去水印 / 去字幕 / 超分 / 音效） |
| :---: | :---: |
| [![重制工坊](docs/images/screenshots/remake-workshop.jpg)](docs/images/screenshots/remake-workshop.jpg) | [![视频精修四件套](docs/images/screenshots/video-finishing.jpg)](docs/images/screenshots/video-finishing.jpg) |

| 短剧出海（30 语种翻译与声纹克隆） | 多轨时间线剪辑器与 24 款双色字幕 |
| :---: | :---: |
| [![短剧出海](docs/images/screenshots/drama-translation.jpg)](docs/images/screenshots/drama-translation.jpg) | [![多轨时间线剪辑器](docs/images/screenshots/video-editor.jpg)](docs/images/screenshots/video-editor.jpg) |

| 模型配置与 CatAPI 一键授权矩阵 | 团队共享资源库（音色 / BGM / 角色） |
| :---: | :---: |
| [![模型配置](docs/images/screenshots/models.jpg)](docs/images/screenshots/models.jpg) | [![资源库](docs/images/screenshots/resource-library.jpg)](docs/images/screenshots/resource-library.jpg) |

| Skill 技能包管理与导入导出 | 登录与团队权限入口 |
| :---: | :---: |
| [![Skill 管理](docs/images/screenshots/skills.jpg)](docs/images/screenshots/skills.jpg) | [![登录入口](docs/images/screenshots/login.jpg)](docs/images/screenshots/login.jpg) |

> 支持 **浅色 / 深色** 主题切换与 **中文 / English** 界面。问题反馈：[GitHub Issues](https://github.com/Anning01/novelvids/issues/new)。

---

## 本地快速开始

> 免安装在线体验请直接打开 **[novelvids.xiazq.com](https://novelvids.xiazq.com/)**；国内下载源码推荐使用 **[Gitee 同步镜像](https://gitee.com/An-ning/novel-vids)**。

### 1. 本地一键启动（无需 Docker）

```bash
# 国内推荐 Gitee，或使用 https://github.com/Anning01/novelvids.git
git clone https://gitee.com/An-ning/novel-vids.git
```

- **Windows**：双击项目目录下的 **`start.bat`**（不会用 Git 可直接在仓库页下载 ZIP 解压后双击）。
- **macOS / Linux**：终端运行 `./start.sh`。

首次启动会自动准备依赖并打开 `http://localhost:3000`（默认账号 `admin` / `123456`），进入 **「模型配置 → 一键授权连接」** 绑定 [CatAPI](https://shortdramas.xiazq.com/) 即可开始创作。需提前安装 [uv](https://docs.astral.sh/uv/)、[Node.js 20+](https://nodejs.org/) 与 [FFmpeg](https://ffmpeg.org/)。

### 2. 交给 AI 助手或 Docker 部署（可选）

**让 AI 助手本地启动**

```text
请从 https://gitee.com/An-ning/novel-vids （或 https://github.com/Anning01/novelvids）下载猫影工作台，安装好 uv、Node.js 和 FFmpeg 后运行 start.bat（macOS/Linux 运行 ./start.sh），并告诉我在哪里连接 CatAPI 和导入小说。
```

**Docker 部署**

```text
请从 https://gitee.com/An-ning/novel-vids （或 https://github.com/Anning01/novelvids）下载猫影工作台，用 Docker 启动并用 scripts/update/install-docker.sh 启用在线升级，然后告诉我在哪里连接 CatAPI 和导入小说。
```

**单独导出创作 Skills**

```text
请用 https://gitee.com/An-ning/novel-vids （或 https://github.com/Anning01/novelvids）里的 scripts/export_skill.py，把剧本改编、资产设定和分镜设计三个 Skills 安装到当前项目。
```

---

## Star 历史

<!-- star-growth-card:start -->
<p align="center">
  <a href="https://github.com/Anning01/novelvids/stargazers">
    <img src="https://novelvids-star-history.864399407.workers.dev/card.svg" width="920" alt="猫影短剧 GitHub Star 增长曲线">
  </a>
</p>
<!-- star-growth-card:end -->

## 许可证

**[MIT License](LICENSE)** · 第三方声明见 **[NOTICE.md](NOTICE.md)**。
