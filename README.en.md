<p align="center">
  <img src="docs/images/logo.png" width="120" alt="NovelVids · 猫影短剧">
</p>

<h1 align="center">NovelVids · 猫影短剧</h1>

<p align="center">
  <strong>Open-Source AI Studio for Short Dramas & Illustrated Stories</strong><br>
  From novels, screenplays, character sheets and storyboards to AI images, video generation, reference video remakes and timeline editing — no coding required.
</p>

<p align="center">
  <a href="https://github.com/Anning01/novelvids/releases"><img src="https://img.shields.io/badge/release-v3.0-6864e8" alt="Release v3.0"></a>
  <a href="https://gitee.com/An-ning/novel-vids"><img src="https://img.shields.io/badge/Gitee-China%20Mirror-c71d23" alt="Gitee Mirror"></a>
  <a href="https://shortdramas.xiazq.com"><img src="https://img.shields.io/badge/online-Cat%20Shadow%20Studio-5b57e6" alt="Hosted Studio"></a>
  <a href="https://www.bilibili.com/video/BV1GWyczQEFn/"><img src="https://img.shields.io/badge/Bilibili-2.0%20Tutorial-fb7299" alt="2.0 Video Tutorial"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e" alt="MIT License"></a>
</p>

<p align="center">
  <a href="README.md">简体中文</a> &nbsp;|&nbsp; <strong>English</strong>
</p>

<p align="center">
  <a href="#join-the-wechat-community">WeChat Group</a> ·
  <a href="#tutorial--showcase">2.0 Tutorial & Showcase</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#key-features">Key Features</a> ·
  <a href="#interface-preview">Interface Preview</a> ·
  <a href="#support-the-project">Support</a>
</p>

## What's new in 3.0

- **Keep a consistent look.** Pick a visual style for the project, regenerate selected characters, locations, props and variants in batches, and review the reference images used for each generation.
- **Check blocking and camera positions.** Generate an overhead map for one shot or fill in missing maps across an episode. Click the map in the prompt to inspect actor and camera positions at full size.
- **Refine individual shots.** Select a shot in the Creation Assistant, adjust its content or generation settings, and follow progress as the task runs.
- **Localize episodes.** Choose target languages for dubbing and bilingual subtitles, or import an existing SRT translation to use for dubbing.

## Join the WeChat Community

<p align="center">
  <strong>Scan to join the NovelVids · 猫影短剧 WeChat Group</strong><br>
  Get tutorials and 3.0 updates, share AI drama & remake tips, and get direct help with your creations 👇
</p>

<p align="center">
  <a href="https://shortdramas.xiazq.com/assets/group-C1fNjbHA.jpg">
    <img src="https://shortdramas.xiazq.com/assets/group-C1fNjbHA.jpg" width="260" alt="NovelVids WeChat Community QR Code">
  </a>
</p>

---

## Tutorial & Showcase

### 🎬 NovelVids 2.0 Full Tutorial

- **[Watch the NovelVids 2.0 Complete Tutorial on Bilibili →](https://www.bilibili.com/video/BV1GWyczQEFn/)**<br>
  Step-by-step walkthrough of the 2.0 interface, novel-to-drama production, Remake Workshop cast swapping, Infinite Canvas and timeline editing.

### 🎞️ Example Productions

| Commercial Short Remake (Remake Workshop) | End-to-End AI Illustrated Drama (3D Xianxia) |
| :---: | :---: |
| [![Commercial remake preview](docs/videos/demo-preview.gif)](https://youtu.be/fdiw__J19uk) | [![Illustrated drama preview](docs/videos/comic-preview.gif)](https://youtu.be/NAuIKfsSero) |
| [Watch on YouTube →](https://youtu.be/fdiw__J19uk) · [Bilibili →](https://www.bilibili.com/video/BV1U74P6hEpx/)<br>Break down reference pacing and recreate the story with your own cast and style | [Watch on YouTube →](https://youtu.be/NAuIKfsSero) · [Bilibili →](https://www.bilibili.com/video/BV1U74P6hEzD/)<br>From novel text to chapters, character sheets, storyboard shots and finished video |

---

## Quick Start

### 1. Use Online (No Installation)

Open **[Cat Shadow Studio (shortdramas.xiazq.com) →](https://shortdramas.xiazq.com)** and sign in with WeChat.

### 2. Local One-Click Launch (Recommended, No Docker Required)

> **Having trouble accessing GitHub?** Use the official **[Gitee Mirror (gitee.com/An-ning/novel-vids) →](https://gitee.com/An-ning/novel-vids)** — always kept in sync with GitHub.

**Step 1: Download the code**

- **Without Git**: Open [GitHub](https://github.com/Anning01/novelvids) or [Gitee](https://gitee.com/An-ning/novel-vids), download the ZIP archive, and extract it to any folder.
- **With Git**:

```bash
# GitHub
git clone https://github.com/Anning01/novelvids.git

# Or Gitee mirror (fast in mainland China, synced with GitHub)
git clone https://gitee.com/An-ning/novel-vids.git
```

**Step 2: Run the launcher**

- **Windows**: Double-click **`start.bat`** in the project root folder.
- **macOS / Linux**: Run `./start.sh` in the project directory.

> On first launch, the script automatically creates `.env` from `.env.example`, prepares Python 3.12 and frontend/backend dependencies, and opens `http://localhost:3000` in your browser (default admin login: `admin` / `123456`, configurable in `.env`).
>
> **Prerequisites**: Install [uv](https://docs.astral.sh/uv/) and [Node.js 20+](https://nodejs.org/). [FFmpeg](https://ffmpeg.org/) is recommended for timeline editing and video export. If any prerequisite is missing, `start.bat` prints a ready-to-copy install command.

### 3. AI Assistant Setup or Docker (Optional)

**Ask your AI assistant to run locally (no Docker)**

```text
Download NovelVids from https://github.com/Anning01/novelvids (or https://gitee.com/An-ning/novel-vids), make sure uv, Node.js and FFmpeg are installed, launch it with start.bat on Windows (or ./start.sh on macOS/Linux), and show me where to open the studio and import my novel.
```

**Deploy with Docker**

```text
Download NovelVids from https://github.com/Anning01/novelvids (or https://gitee.com/An-ning/novel-vids), start it on my computer with Docker, enable online updates with scripts/update/install-docker.sh, and show me where to open the studio and import my novel.
```

**Use the creative skills on their own**

```text
Use scripts/export_skill.py from https://github.com/Anning01/novelvids (or https://gitee.com/An-ning/novel-vids) to install the screenplay, asset design and storyboard skills in my current project, then show me how to use them on the first chapter of my novel.
```

---

## Key Features

- **📖 Novel to Screenplay**: Import `TXT / Word / PDF / Markdown` stories with automatic episode splitting and **Story Memory** that tracks character relationships and continuity across chapters.
- **🎭 Characters, Outfits & AI Voices**: Manage character turnarounds, outfit/form variants, scenes and props in one place, reusing consistent visuals and **AI-designed voices** across every episode.
- **🎬 Storyboard × Infinite Canvas × AI Assistant**: Fine-tune dialogue and shots in **Storyboard** view, arrange references visually on the **Infinite Canvas**, or tell the **Creation Assistant** what to change in plain language with one-click undo.
- **🔄 Remake Workshop 2.0**: Upload a reference video to break down shots and dialogue rapidly; characters, scenes and props stay completely separate from storytelling so you can **swap in your own cast and locations**.
- **✂️ Built-in Timeline Editor & Dual-Color Subtitles**: Add music, stickers and edits right inside the studio with **24 CapCut-style dual-color high-definition subtitle presets**, **AI watermark/subtitle removal**, and instant export of completed shots.
- **🧩 Full Studio or Standalone Skills**: Use the complete visual studio, or install NovelVids' screenplay, asset and storyboard skills directly inside your favorite AI assistant.

```mermaid
flowchart LR
    A["Novel / Reference Video"] --> B["Screenplay · Story Memory"]
    B --> C["Characters · Outfits · Scenes · Props"]
    C --> D["Storyboard / Infinite Canvas / AI Assistant"]
    D --> E["AI Image & Video Generation"]
    E --> F["Timeline Editor · Dual-Color Subtitles · Export"]
```

---

## Interface Preview

<p align="center">
  <a href="docs/images/screenshots/home.jpg">
    <img src="docs/images/screenshots/home.jpg" width="960" alt="NovelVids 2.0 Light-mode Home: video/image creation, references and studio tools">
  </a>
</p>

| Storyboard & Creation Assistant | Infinite Canvas Workflow |
| :---: | :---: |
| [![Storyboard and creation assistant](docs/images/screenshots/creation-agent.jpg)](docs/images/screenshots/creation-agent.jpg) | [![Infinite canvas workflow](docs/images/screenshots/workbench.jpg)](docs/images/screenshots/workbench.jpg) |

| Characters, Outfits & Scenes | Built-in Timeline Editor & Subtitles |
| :---: | :---: |
| [![Character turnarounds and asset library](docs/images/screenshots/asset.jpg)](docs/images/screenshots/asset.jpg) | [![Timeline video editor with 24 dual-color subtitle presets](docs/images/screenshots/video-editor.jpg)](docs/images/screenshots/video-editor.jpg) |

> Switch freely between **Light / Dark** themes and **Chinese / English** interfaces. Feedback and ideas are welcome in the WeChat group or via GitHub [Issues](https://github.com/Anning01/novelvids/issues/new) · [Discussions](https://github.com/Anning01/novelvids/issues).

---

## Support the Project

If NovelVids helps your creations, please give the repo a **Star**, or support ongoing updates through WeChat Pay or Alipay:

| WeChat Pay | Alipay |
| :---: | :---: |
| <a href="docs/images/donate-wechat.jpg"><img src="docs/images/donate-wechat.jpg" width="240" alt="WeChat Pay QR code"></a> | <a href="docs/images/donate-alipay.jpg"><img src="docs/images/donate-alipay.jpg" width="240" alt="Alipay QR code"></a> |

---

## Star History

<!-- star-growth-card:start -->
<p align="center">
  <a href="https://github.com/Anning01/novelvids/stargazers">
    <img src="https://novelvids-star-history.864399407.workers.dev/card.svg" width="920" alt="NovelVids GitHub Star History">
  </a>
</p>
<!-- star-growth-card:end -->

## License

Released under the **[MIT License](LICENSE)**. Third-party dependency and font notices are listed in **[NOTICE.md](NOTICE.md)**.
