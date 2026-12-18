<p align="center">
  <img src="docs/images/logo.png" width="120" alt="猫影短剧 · NovelVids">
</p>

<h1 align="center">猫影短剧 · NovelVids</h1>

<p align="center">
  <strong>开源 AI 漫剧与短剧全流程创作工作台</strong><br>
  从小说剧本、角色设定、分镜设计，到 AI 生图、视频生成、爆款复刻与剪辑成片——不懂代码也能独立做出完整短剧。
</p>

<p align="center">
  <a href="https://github.com/Anning01/novelvids/releases"><img src="https://img.shields.io/badge/release-v3.0-6864e8" alt="Release v3.0"></a>
  <a href="https://gitee.com/An-ning/novel-vids"><img src="https://img.shields.io/badge/Gitee-国内同步镜像-c71d23" alt="Gitee 国内同步镜像"></a>
  <a href="https://shortdramas.xiazq.com"><img src="https://img.shields.io/badge/在线体验-猫影商业站-5b57e6" alt="猫影商业站"></a>
  <a href="https://www.bilibili.com/video/BV1GWyczQEFn/"><img src="https://img.shields.io/badge/Bilibili-2.0%20视频教程-fb7299" alt="B 站 2.0 视频教程"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e" alt="MIT License"></a>
</p>

<p align="center">
  <strong>简体中文</strong> &nbsp;|&nbsp; <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="#加入微信交流群">加入交流群</a> ·
  <a href="#视频教程与示例">2.0 教程与示例</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#核心功能">核心功能</a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#赞赏支持">赞赏支持</a>
</p>

## 3.0 更新亮点

- **统一画面风格**。从视觉风格库选择项目风格，按需批量重绘角色、场景、道具及其衍生形态。在生成记录里可以查到每次使用的参考图。
- **看清走位和机位**。为单个分镜生成俯视定位图，也可以一键补齐整集缺图。点击提示词中的「空间定位图」就能放大检查人物站位和拍摄方向。
- **逐镜调整剧本和画面**。在创作助手中选定当前分镜，调整镜头内容或生成参数，实时查看任务进度。
- **制作多语言版本**。在短剧出海译制中选择目标语言，生成配音和双语字幕，也可以导入已有的 SRT 译文配音。

## 加入微信交流群

<p align="center">
  <strong>扫码加入「猫影短剧 · NovelVids 微信交流群」</strong><br>
  第一时间获取使用教程与 3.0 更新动态，交流 AI 漫剧制作与爆款复刻玩法，使用遇到问题群内直接解答 👇
</p>

<p align="center">
  <a href="https://shortdramas.xiazq.com/assets/group-C1fNjbHA.jpg">
    <img src="https://shortdramas.xiazq.com/assets/group-C1fNjbHA.jpg" width="260" alt="猫影短剧 NovelVids 微信交流群二维码">
  </a>
</p>

---

## 视频教程与示例

### 🎬 2.0 完整教程

- **[在 B 站观看《猫影短剧 2.0 完整使用教程》 →](https://www.bilibili.com/video/BV1GWyczQEFn/)**<br>
  手把手演示 2.0 界面、小说转短剧全流程、重制工坊换角复刻、无限画布以及剪辑导出成片。

### 🎞️ 成片示例

| 商业短片复刻（重制工坊） | AI 漫剧全流程生成（3D 仙侠） |
| :---: | :---: |
| [![商业复刻示例预览](docs/videos/demo-preview.gif)](https://www.bilibili.com/video/BV1U74P6hEpx/) | [![漫剧制作示例预览](docs/videos/comic-preview.gif)](https://www.bilibili.com/video/BV1U74P6hEzD/) |
| [在 B 站观看完整成片 →](https://www.bilibili.com/video/BV1U74P6hEpx/)<br>自动拆解原片镜头节奏，换上自己的角色与风格复刻剧情 | [在 B 站观看完整成片 →](https://www.bilibili.com/video/BV1U74P6hEzD/)<br>从小说文本自动完成分章、角色设定、分镜画面与成片合成 |

---

## 快速开始

### 1. 直接在线使用（免安装）

打开 **[猫影商业站（shortdramas.xiazq.com） →](https://shortdramas.xiazq.com)**，微信扫码即可开始创作。

### 2. 本地一键启动（推荐，无需 Docker）

> **访问不了 GitHub？** 请直接使用 **[Gitee 镜像仓库（gitee.com/An-ning/novel-vids） →](https://gitee.com/An-ning/novel-vids)**，始终与 GitHub 保持最新同步。

**第 1 步：下载代码**

- **不会用 Git**：打开 [Gitee 仓库](https://gitee.com/An-ning/novel-vids)（国内推荐）或 [GitHub 仓库](https://github.com/Anning01/novelvids)，点击 **「克隆/下载 → 下载 ZIP」** 并解压到任意文件夹。
- **使用 Git 命令行**：

```bash
# 国内推荐（Gitee，与 GitHub 同步最新）
git clone https://gitee.com/An-ning/novel-vids.git

# 或从 GitHub 克隆
git clone https://github.com/Anning01/novelvids.git
```

**第 2 步：运行启动脚本**

- **Windows 用户（推荐）**：进入解压后的文件夹，直接双击 **`start.bat`**。
- **macOS / Linux 用户**：在项目目录打开终端运行 `./start.sh`。

> 脚本已适配 Windows 路径、中文目录与国内依赖镜像源：首次运行会自动生成 `.env`、准备 Python 3.12 与前后端依赖，并自动打开浏览器访问 `http://localhost:3000`（默认管理员账号 `admin`，初始密码 `123456`，可在 `.env` 中修改）。
>
> **前置环境**：需提前安装 [uv](https://docs.astral.sh/uv/)（会自动管理 Python 3.12）和 [Node.js 20+](https://nodejs.org/)；如需视频剪辑与成片导出，建议安装 [FFmpeg](https://ffmpeg.org/)。若本机尚未安装，`start.bat` 会给出可直接复制的一行安装命令。

### 3. 交给 AI 助手或使用 Docker（可选）

**让 AI 助手帮你本地启动（无需 Docker）**

```text
请从 https://gitee.com/An-ning/novel-vids （或 https://github.com/Anning01/novelvids）下载猫影工作台，在我的电脑上安装好 uv、Node.js 和 FFmpeg 后运行 start.bat（macOS/Linux 运行 ./start.sh）启动它，然后告诉我在哪里打开工作台、导入小说。
```

**使用 Docker 部署（适合服务器或习惯容器的用户）**

```text
请从 https://gitee.com/An-ning/novel-vids （或 https://github.com/Anning01/novelvids）下载猫影工作台，用 Docker 在我的电脑上启动它，并用 scripts/update/install-docker.sh 启用在线升级，然后告诉我在哪里打开工作台、导入小说。
```

**单独使用创作 Skills**

```text
请用 https://gitee.com/An-ning/novel-vids （或 https://github.com/Anning01/novelvids）里的 scripts/export_skill.py，把剧本改编、资产设定和分镜设计三个 Skills 安装到我当前的创作项目，然后告诉我怎么用它们处理第一章小说。
```

---

## 核心功能

- **📖 小说一键转剧本**：导入小说文档（`TXT / Word / PDF / Markdown`）自动分集，内置**故事记忆**跨集记住人物关系与前情设定，自动改编成可拍摄的短剧剧本。
- **🎭 角色、换装与配音管理**：统一管理角色设定图、多套变装形态、场景与道具图，跨集复用同一套人设与 **AI 自动配音音色**，保持全剧人物长相与声音前后一致。
- **🎬 故事板 × 无限画布 × 创作助手**：**故事板**方便逐镜检查台词与画面，**无限画布**方便自由连线组合素材；哪里想改直接用自然语言告诉 **AI 创作助手**，修改随时可撤销。
- **🔄 重制工坊 2.0（爆款复刻）**：上传参考视频即可快速拆出分镜与台词；人物、场景、道具完全独立，**替换成你设定的新角色和新场景即可复刻同款故事**。
- **✂️ 内置剪辑与双色字幕**：在工作台内直接完成配乐、贴纸与多轨剪辑，内置 **24 款剪映风格双色高清字幕**及 **AI 去水印 / 去字幕**，已生成的分镜随时可合成导出。
- **🧩 整套软件与独立 Skills 任选**：既可以使用完整可视化工作台，也可以把猫影的剧本、设定、分镜 Skills 单独装进你的 AI 助手中使用。

```mermaid
flowchart LR
    A["小说文稿 / 参考视频"] --> B["剧本改编 · 故事记忆"]
    B --> C["角色 · 换装 · 场景 · 道具"]
    C --> D["故事板 / 无限画布 / 创作助手"]
    D --> E["AI 生图与生视频"]
    E --> F["时间线剪辑 · 双色字幕 · 导出成片"]
```

---

## 界面预览

<p align="center">
  <a href="docs/images/screenshots/home.jpg">
    <img src="docs/images/screenshots/home.jpg" width="960" alt="猫影短剧 2.0 浅色首页：支持视频生成、图片创作、灵感引用与工具导航">
  </a>
</p>

| 故事板与 AI 创作助手 | 无限画布工作流 |
| :---: | :---: |
| [![故事板分镜与创作助手](docs/images/screenshots/creation-agent.jpg)](docs/images/screenshots/creation-agent.jpg) | [![无限画布多模态节点工作流](docs/images/screenshots/workbench.jpg)](docs/images/screenshots/workbench.jpg) |

| 角色、变装与场景设定 | 内置时间线剪辑与双色字幕 |
| :---: | :---: |
| [![角色三视图与资产管理](docs/images/screenshots/asset.jpg)](docs/images/screenshots/asset.jpg) | [![内置多轨剪辑器与24款双色字幕预设](docs/images/screenshots/video-editor.jpg)](docs/images/screenshots/video-editor.jpg) |

> 工作台支持**浅色 / 深色**外观切换与**中文 / English** 界面。遇到问题或有新想法，欢迎在群内反馈，或在 GitHub [提交问题](https://github.com/Anning01/novelvids/issues/new) · [参与讨论](https://github.com/Anning01/novelvids/issues)。

---

## 赞赏支持

如果这个项目帮到了你的创作，欢迎点一颗 **Star**，或通过微信、支付宝赞赏支持我持续更新和维护猫影短剧：

| 微信支付 | 支付宝 |
| :---: | :---: |
| <a href="docs/images/donate-wechat.jpg"><img src="docs/images/donate-wechat.jpg" width="240" alt="微信支付赞赏码"></a> | <a href="docs/images/donate-alipay.jpg"><img src="docs/images/donate-alipay.jpg" width="240" alt="支付宝赞赏码"></a> |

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

本项目采用 **[MIT License](LICENSE)** 开源。第三方依赖与字体声明见 **[NOTICE.md](NOTICE.md)**。
