#!/usr/bin/env python3
"""根据 seeds/style_library_benchmarks.json 与 styles.json 批量生成风格库基准示例图（WebP）。

用法：
  uv run python scripts/generate_style_library_images.py
  uv run python scripts/generate_style_library_images.py --model gpt-image-2.6-sunburst --concurrency 6
  uv run python scripts/generate_style_library_images.py --styles realistic-urban,chinese-3d --force
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prompts.styles import get_style  # noqa: E402

BENCHMARK_PATH = ROOT / "seeds" / "style_library_benchmarks.json"
OUTPUT_ROOT = ROOT / "web" / "public" / "style-library"
DB_PATH = ROOT / "data" / "novelvids.db"


@dataclass(frozen=True)
class ModelEndpoint:
    model: str
    base_url: str
    api_key: str
    group_id: int | None


@dataclass(frozen=True)
class SampleJob:
    style_key: str
    style_label: str
    slot: str
    prompt: str
    provider_size: str
    webp_width: int
    webp_height: int
    output_path: Path


def resolve_model_endpoint(model_name: str, db_path: Path = DB_PATH) -> ModelEndpoint:
    if not db_path.exists():
        raise RuntimeError(f"未找到数据库文件：{db_path}")
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            """
            SELECT model, base_url, api_key, group_id
            FROM ai_model_configs
            WHERE task_type = 2 AND (model = ? OR name = ?)
            ORDER BY is_active DESC, is_default DESC, id DESC
            LIMIT 1
            """,
            (model_name, model_name),
        ).fetchone()
    finally:
        conn.close()
    if not row or not row[1] or not row[2]:
        raise RuntimeError(f"未在 ai_model_configs 中找到可用的生图模型配置：{model_name}")
    return ModelEndpoint(
        model=str(row[0]),
        base_url=str(row[1]),
        api_key=str(row[2]),
        group_id=int(row[3]) if row[3] is not None else None,
    )


def compose_benchmark_prompt(style_key: str, slot: str, subject_prompt: str) -> str:
    style = get_style(style_key)
    if style is None:
        raise KeyError(f"styles.json 中不存在风格：{style_key}")
    slot_constraint = {
        "char": "单人半身肖像构图，主体居中突出，眼神与面部光影自然清晰。",
        "scene": "纯空景环境画面，严禁出现任何人物、动物或角色剪影，突出空间透视与环境光影。",
        "prop": "单个核心道具特写构图，主体清晰完整，桌面或环境背景干净简洁，严禁出现人物。",
    }[slot]
    return (
        f"{subject_prompt}。"
        f"{slot_constraint}"
        f"画面风格严格遵循【{style.label}】：{style.image_prompt} "
        "单幅完整画面，严禁多格拼图、分镜边框、任何文字、字母、水印、印章签名或UI界面。"
    )


def build_jobs(selected_styles: set[str] | None, *, force: bool) -> list[SampleJob]:
    spec = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    slots = spec["slots"]
    jobs: list[SampleJob] = []
    for style_key, style_slots in spec["styles"].items():
        if selected_styles and style_key not in selected_styles:
            continue
        style = get_style(style_key)
        if style is None:
            raise RuntimeError(f"基准配置中的风格 {style_key} 未在 styles.json 注册")
        for slot_name, slot_cfg in slots.items():
            out_path = OUTPUT_ROOT / style_key / f"{slot_name}.webp"
            if not force and out_path.exists() and out_path.stat().st_size > 1024:
                continue
            subject = style_slots[slot_name]
            jobs.append(
                SampleJob(
                    style_key=style_key,
                    style_label=style.label,
                    slot=slot_name,
                    prompt=compose_benchmark_prompt(style_key, slot_name, subject),
                    provider_size=slot_cfg["provider_size"],
                    webp_width=int(slot_cfg["webp_width"]),
                    webp_height=int(slot_cfg["webp_height"]),
                    output_path=out_path,
                )
            )
    return jobs


def convert_to_webp(raw_bytes: bytes, output_path: Path, width: int, height: int) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmpdir:
        src = Path(tmpdir) / "raw_input"
        dst = Path(tmpdir) / "out.webp"
        src.write_bytes(raw_bytes)
        subprocess.run(
            [
                "cwebp",
                "-quiet",
                "-q",
                "84",
                "-resize",
                str(width),
                str(height),
                str(src),
                "-o",
                str(dst),
            ],
            check=True,
        )
        output_path.write_bytes(dst.read_bytes())


async def generate_one(
    client: httpx.AsyncClient,
    endpoint: ModelEndpoint,
    job: SampleJob,
    semaphore: asyncio.Semaphore,
    progress: dict[str, int],
) -> tuple[SampleJob, bool, str]:
    url = f"{endpoint.base_url.rstrip('/')}/images/generations"
    headers = {
        "Authorization": f"Bearer {endpoint.api_key}",
        "X-NovelVids-Capabilities": "pixel_tier_images",
    }
    if endpoint.group_id is not None:
        headers["X-Cat-Group-Id"] = str(endpoint.group_id)
    payload = {
        "model": endpoint.model,
        "prompt": job.prompt,
        "size": job.provider_size,
        "n": 1,
    }

    async with semaphore:
        last_err = "unknown"
        for attempt in range(1, 4):
            t0 = time.monotonic()
            try:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_err = f"HTTP {resp.status_code}"
                    await asyncio.sleep(2.5 * attempt)
                    continue
                if resp.status_code >= 400:
                    last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    break
                body = resp.json()
                items = body.get("data") or body.get("images") or []
                if not items:
                    last_err = "empty data"
                    await asyncio.sleep(2 * attempt)
                    continue
                first = items[0]
                if isinstance(first, dict) and first.get("b64_json"):
                    raw_bytes = base64.b64decode(first["b64_json"])
                elif isinstance(first, dict) and first.get("url"):
                    dl = await client.get(first["url"], follow_redirects=True)
                    dl.raise_for_status()
                    raw_bytes = dl.content
                else:
                    last_err = "unsupported item shape"
                    break

                await asyncio.to_thread(
                    convert_to_webp,
                    raw_bytes,
                    job.output_path,
                    job.webp_width,
                    job.webp_height,
                )
                progress["done"] += 1
                kb = job.output_path.stat().st_size / 1024
                print(
                    f"[{progress['done']}/{progress['total']}] OK {job.style_key}/{job.slot}.webp "
                    f"({kb:.1f} KB, {time.monotonic() - t0:.1f}s)",
                    flush=True,
                )
                return job, True, ""
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                await asyncio.sleep(2.5 * attempt)

        progress["done"] += 1
        print(
            f"[{progress['done']}/{progress['total']}] FAIL {job.style_key}/{job.slot}: {last_err}",
            flush=True,
        )
        return job, False, last_err


async def async_main(args: argparse.Namespace) -> int:
    spec = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    model_name = args.model or spec["default_model"]
    selected = {s.strip() for s in args.styles.split(",") if s.strip()} if args.styles else None
    jobs = build_jobs(selected, force=args.force)
    if not jobs:
        print("全部基准示例图均已存在，无需重新生成（传 --force 可强制重绘）。")
        return 0

    endpoint = resolve_model_endpoint(model_name)
    print(
        f"准备使用模型 {endpoint.model} (group_id={endpoint.group_id}) 生成 {len(jobs)} 张基准图，并发={args.concurrency}",
        flush=True,
    )
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    progress = {"done": 0, "total": len(jobs)}
    limits = httpx.Limits(max_connections=max(8, args.concurrency * 2), max_keepalive_connections=args.concurrency)
    async with httpx.AsyncClient(timeout=240.0, limits=limits) as client:
        results = await asyncio.gather(
            *(generate_one(client, endpoint, job, semaphore, progress) for job in jobs)
        )
    failures = [(job, err) for job, ok, err in results if not ok]
    if failures:
        print(f"生成结束：成功 {len(results) - len(failures)} 张，失败 {len(failures)} 张。", flush=True)
        for job, err in failures:
            print(f"  - {job.style_key}/{job.slot}: {err}", flush=True)
        return 1
    print(f"全部 {len(results)} 张风格基准示例图已生成并写入 {OUTPUT_ROOT}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="批量生成风格库基准示例图片")
    parser.add_argument("--model", default="", help="生图模型名称（默认读取 style_library_benchmarks.json）")
    parser.add_argument("--concurrency", type=int, default=6, help="并发请求数")
    parser.add_argument("--styles", default="", help="仅生成指定 style_key（逗号分隔）")
    parser.add_argument("--force", action="store_true", help="忽略已有文件强制重新生成")
    return asyncio.run(async_main(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
