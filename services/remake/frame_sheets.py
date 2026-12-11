"""运动自适应关键帧抽取、运镜信号测量与时间戳网格拼图（Contact Sheet）构建器。

仅依赖标准库、OpenCV、NumPy 与本地镜头检测模块，可在重制媒体工作进程中无凭据独立运行。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from services.remake.scene_detection import (
    RemakeSceneDetectionError,
    SceneDetector,
    scene_detector,
)
from utils.messages import localized_message

MAX_SHEET_SIDE = 2048
MAX_SHEET_PIXELS = 2_600_000
MAX_TAIL_SIDE = 720
THUMB_WIDTH = 160
CANDIDATE_MAX_SIDE = 720
SAMPLE_TARGET_FPS = 8.0
JPEG_QUALITY = 90

OVERVIEW_MAX_SHEETS = 3
OVERVIEW_TILES_PER_SHEET = 16
OVERVIEW_HIST_DEDUP_DISTANCE = 0.16

BORDER_PX = 4
BORDER_BGR = (24, 24, 27)
CUT_ACCENT_BGR = (36, 190, 251)
BADGE_BG_BGR = (18, 18, 20)
BADGE_TEXT_BGR = (248, 250, 252)


@dataclass(frozen=True)
class FrameSample:
    frame_index: int
    timestamp: float
    tile_bgr: np.ndarray
    gray_thumb: np.ndarray
    hsv_hist: np.ndarray
    sharpness: float
    motion_score: float
    subtitle_change: float


@dataclass(frozen=True)
class RemakeSheetsBundle:
    overview_paths: list[Path]
    shot_sheet_paths: list[Path]
    tail_frame_paths: list[Path]
    durations: list[float]
    boundaries: dict[str, dict[str, Any]]
    overview_timeline: list[dict[str, Any]]


def _hsv_histogram(bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [16, 4, 4], [0, 180, 0, 256, 0, 256])
    cv2.normalize(hist, hist, alpha=1.0, norm_type=cv2.NORM_L1)
    return hist.flatten().astype(np.float32)


def _resize_bounded(image: np.ndarray, max_side: int) -> np.ndarray:
    h, w = image.shape[:2]
    longest = max(h, w)
    if longest <= max_side:
        return image.copy()
    scale = max_side / float(longest)
    nw = max(2, int(round(w * scale)))
    nh = max(2, int(round(h * scale)))
    return cv2.resize(image, (nw, nh), interpolation=cv2.INTER_AREA)


def _block_motion(prev_gray: np.ndarray | None, curr_gray: np.ndarray) -> tuple[float, float]:
    if prev_gray is None or prev_gray.shape != curr_gray.shape:
        return 0.0, 0.0
    diff = np.abs(curr_gray.astype(np.float32) - prev_gray.astype(np.float32))
    grid = cv2.resize(diff, (12, 8), interpolation=cv2.INTER_AREA)
    motion = float(grid.max()) / 255.0
    h = curr_gray.shape[0]
    sub_top = int(h * 0.72)
    sub_bot = max(sub_top + 1, int(h * 0.96))
    sub_diff = diff[sub_top:sub_bot, :]
    subtitle_score = float(np.percentile(sub_diff, 92)) / 255.0 if sub_diff.size else 0.0
    return motion, subtitle_score


def _optimal_grid(count: int, tile_aspect: float) -> tuple[int, int]:
    """根据子画面宽高比自动选择最接近方形、空间利用率最高的网格列数与行数。"""
    if count <= 1:
        return 1, 1
    best_cols, best_rows = 1, count
    best_cost = float("inf")
    safe_aspect = max(0.25, min(4.0, tile_aspect))
    for cols in range(1, count + 1):
        rows = math.ceil(count / cols)
        empty = cols * rows - count
        if empty >= cols:
            continue
        sheet_aspect = (cols * safe_aspect) / max(1, rows)
        ratio_penalty = abs(math.log(max(0.1, sheet_aspect)))
        empty_penalty = empty / float(count) * 0.65
        cost = ratio_penalty + empty_penalty
        if cost < best_cost:
            best_cost = cost
            best_cols, best_rows = cols, rows
    return best_cols, best_rows


def _detect_fine_cuts(
    samples: list[FrameSample],
    start_s: float,
    end_s: float,
    existing_cuts: list[float],
    *,
    min_gap_s: float = 0.4,
) -> list[float]:
    """在单镜采样序列内补充检测短于 4s 的快切机位（直方图跳变 + 大面积像素变化，过滤单帧闪白）。"""
    merged = sorted(c for c in existing_cuts if start_s + 0.25 < c < end_s - 0.25)
    if len(samples) < 3:
        return merged
    for idx in range(1, len(samples)):
        prev, curr = samples[idx - 1], samples[idx]
        t = curr.timestamp
        if t <= start_s + 0.3 or t >= end_s - 0.3:
            continue
        if any(abs(t - c) < min_gap_s for c in merged):
            continue
        hist_dist = float(cv2.compareHist(prev.hsv_hist, curr.hsv_hist, cv2.HISTCMP_BHATTACHARYYA))
        diff = np.abs(curr.gray_thumb.astype(np.float32) - prev.gray_thumb.astype(np.float32))
        changed_ratio = float((diff > 14.0).mean())
        if hist_dist >= 0.34 and (changed_ratio >= 0.25 or hist_dist >= 0.52):
            # 排除 1~2 帧闪光后立即恢复原画面的伪切点
            if idx + 1 < len(samples):
                back_dist = float(
                    cv2.compareHist(prev.hsv_hist, samples[idx + 1].hsv_hist, cv2.HISTCMP_BHATTACHARYYA)
                )
                if back_dist < 0.14:
                    continue
            merged.append(round(t, 3))
            merged.sort()
    return merged


def _target_tile_count(duration: float, internal_cuts: list[float], mean_motion: float) -> int:
    sub_shots = len(internal_cuts) + 1
    if sub_shots >= 5 or duration >= 12.0:
        base = 12 if sub_shots >= 6 else 10
    elif sub_shots >= 3 or duration >= 8.0:
        base = 8
    elif sub_shots >= 2 or duration >= 5.0 or mean_motion >= 0.08:
        base = 6
    elif duration <= 2.2 and mean_motion < 0.035:
        base = 3
    else:
        base = 4
    return max(min(12, sub_shots * 2), min(12, base))


def _measure_camera_and_motion(samples: list[FrameSample], internal_cuts: list[float]) -> dict[str, Any]:
    if len(samples) < 2:
        return {"camera_hint": "static", "motion_level": "low"}

    cut_set = tuple(internal_cuts)
    dx_list: list[float] = []
    dy_list: list[float] = []
    zoom_list: list[float] = []
    motions = [s.motion_score for s in samples[1:]]

    for prev, curr in zip(samples, samples[1:]):
        if any(prev.timestamp < c <= curr.timestamp for c in cut_set):
            continue
        p_f = prev.gray_thumb.astype(np.float32)
        c_f = curr.gray_thumb.astype(np.float32)
        h, w = p_f.shape[:2]
        if h < 16 or w < 16:
            continue
        (shift_x, shift_y), response = cv2.phaseCorrelate(p_f, c_f)
        if response >= 0.25:
            # 画面向右移意味着镜头向左摇（pan_left），反之亦然
            dx_list.append(float(-shift_x / w))
            dy_list.append(float(-shift_y / h))
        # 中心与边缘梯度能量比粗估推拉趋势
        cy0, cy1 = h // 4, (3 * h) // 4
        cx0, cx1 = w // 4, (3 * w) // 4
        center_crop = cv2.resize(p_f[cy0:cy1, cx0:cx1], (w, h), interpolation=cv2.INTER_LINEAR)
        diff_raw = float(np.mean(np.abs(c_f - p_f)))
        diff_zoom_in = float(np.mean(np.abs(c_f - center_crop)))
        if diff_raw > 2.0:
            zoom_list.append((diff_raw - diff_zoom_in) / (diff_raw + 1e-4))

    peak_motion = max(motions, default=0.0)
    mean_motion = float(np.mean(motions)) if motions else 0.0
    if peak_motion >= 0.16 or mean_motion >= 0.09:
        motion_level = "high"
    elif peak_motion >= 0.06 or mean_motion >= 0.035:
        motion_level = "medium"
    else:
        motion_level = "low"

    net_dx = float(np.sum(dx_list)) if dx_list else 0.0
    net_dy = float(np.sum(dy_list)) if dy_list else 0.0
    mean_zoom = float(np.mean(zoom_list)) if zoom_list else 0.0

    camera_hint = "static"
    if abs(net_dx) >= 0.08 and abs(net_dx) >= abs(net_dy) * 1.3:
        camera_hint = "pan_right" if net_dx > 0 else "pan_left"
    elif abs(net_dy) >= 0.08 and abs(net_dy) > abs(net_dx) * 1.3:
        camera_hint = "tilt_down" if net_dy > 0 else "tilt_up"
    elif mean_zoom >= 0.12:
        camera_hint = "push_in"
    elif mean_zoom <= -0.10:
        camera_hint = "pull_out"
    elif dx_list and float(np.std(dx_list)) + float(np.std(dy_list)) >= 0.035:
        camera_hint = "handheld_or_subject_motion"

    return {
        "camera_hint": camera_hint,
        "motion_level": motion_level,
    }


def _select_shot_keyframes(
    samples: list[FrameSample],
    start_s: float,
    end_s: float,
    internal_cuts: list[float],
) -> list[tuple[FrameSample, bool]]:
    """选择单个生成分镜的代表关键帧，保证每个内部切镜子段首尾关键信息不丢失。

    返回: [(sample, is_cut_boundary), ...]
    """
    if not samples:
        return []
    duration = max(0.1, end_s - start_s)
    mean_motion = float(np.mean([s.motion_score for s in samples[1:]])) if len(samples) > 1 else 0.0
    target_n = min(len(samples), _target_tile_count(duration, internal_cuts, mean_motion))
    if len(samples) <= target_n:
        cut_points = [c for c in internal_cuts if start_s < c < end_s]
        marked = []
        used_cuts: set[int] = set()
        for s in samples:
            is_cut = False
            for idx, c in enumerate(cut_points):
                if idx not in used_cuts and s.timestamp >= c - 1e-3:
                    is_cut = True
                    used_cuts.add(idx)
                    break
            marked.append((s, is_cut))
        return marked

    boundaries = [start_s, *[c for c in internal_cuts if start_s < c < end_s], end_s]
    sub_segments: list[tuple[int, list[int]]] = []
    for seg_idx, (a, b) in enumerate(zip(boundaries, boundaries[1:])):
        indices = [
            i for i, s in enumerate(samples)
            if (a - 1e-3 <= s.timestamp < b - 1e-3) or (seg_idx == len(boundaries) - 2 and s.timestamp >= a - 1e-3)
        ]
        if indices:
            sub_segments.append((seg_idx, indices))

    chosen: dict[int, float] = {}  # sample_idx -> priority
    cut_starters: set[int] = set()

    for seg_idx, indices in sub_segments:
        first_idx = indices[0]
        chosen[first_idx] = 100.0
        if seg_idx > 0:
            cut_starters.add(first_idx)
        if len(indices) >= 2:
            last_idx = indices[-1]
            chosen.setdefault(last_idx, 80.0 if seg_idx == len(sub_segments) - 1 else 55.0)

    # 若必选切点帧已超过预算，优先保留每个子段的首帧与全镜尾帧
    if len(chosen) > target_n:
        essential = [indices[0] for _, indices in sub_segments]
        if samples and (len(samples) - 1) not in essential:
            essential.append(len(samples) - 1)
        kept = sorted(essential[:target_n])
        return [(samples[i], i in cut_starters) for i in kept]

    # 其余名额分配给动作峰值与字幕跳变帧，兼顾时间均匀度
    min_gap = max(0.18, duration / (target_n * 2.2))
    candidates = sorted(
        (
            (samples[i].motion_score * 1.0 + samples[i].subtitle_change * 0.75 + samples[i].sharpness * 1e-5, i)
            for i in range(len(samples))
            if i not in chosen
        ),
        reverse=True,
    )
    for score, idx in candidates:
        if len(chosen) >= target_n:
            break
        t = samples[idx].timestamp
        if all(abs(t - samples[existing].timestamp) >= min_gap for existing in chosen):
            chosen[idx] = max(1.0, score)

    # 若因时间间距限制仍未填满，按等距补齐
    if len(chosen) < target_n:
        for idx in np.linspace(0, len(samples) - 1, num=target_n).round().astype(int).tolist():
            if len(chosen) >= target_n:
                break
            chosen.setdefault(int(idx), 0.5)

    ordered = sorted(chosen)
    return [(samples[i], i in cut_starters) for i in ordered]


def _draw_tile_badge(tile: np.ndarray, label: str, *, is_cut: bool = False) -> np.ndarray:
    canvas = tile.copy()
    h, w = canvas.shape[:2]
    if is_cut:
        accent_w = max(3, min(6, w // 70))
        canvas[:, :accent_w] = CUT_ACCENT_BGR

    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(0.36, min(0.62, w / 680.0))
    thickness = 1 if scale < 0.52 else 2
    (tw, th), baseline = cv2.getTextSize(label, font, scale, thickness)
    pad_x = max(5, int(round(6 * scale * 2)))
    pad_y = max(4, int(round(5 * scale * 2)))
    box_w = min(w, tw + pad_x * 2)
    box_h = min(h, th + baseline + pad_y * 2)
    x0 = max(4, min(7, w // 60)) if is_cut else 0

    roi = canvas[0:box_h, x0:min(w, x0 + box_w)]
    if roi.size:
        bg = np.full_like(roi, BADGE_BG_BGR)
        cv2.addWeighted(bg, 0.74, roi, 0.26, 0.0, dst=roi)
    text_x = x0 + pad_x
    text_y = pad_y + th
    cv2.putText(canvas, label, (text_x, text_y), font, scale, BADGE_TEXT_BGR, thickness, cv2.LINE_AA)
    return canvas


def _compose_contact_sheet(
    tiles: list[tuple[np.ndarray, str, bool]],
    destination: Path,
    *,
    max_side: int = MAX_SHEET_SIDE,
    max_pixels: int = MAX_SHEET_PIXELS,
) -> Path:
    if not tiles:
        raise ValueError("Contact sheet requires at least one tile")
    sample_h, sample_w = tiles[0][0].shape[:2]
    aspect = sample_w / float(max(1, sample_h))
    cols, rows = _optimal_grid(len(tiles), aspect)

    raw_w = cols * sample_w + (cols + 1) * BORDER_PX
    raw_h = rows * sample_h + (rows + 1) * BORDER_PX
    side_scale = min(1.0, max_side / float(max(raw_w, raw_h)))
    area_scale = min(1.0, math.sqrt(max_pixels / float(max(1, raw_w * raw_h))))
    scale = min(side_scale, area_scale)

    cell_w = max(96, int(round(sample_w * scale)))
    cell_h = max(72, int(round(sample_h * scale)))
    sheet_w = cols * cell_w + (cols + 1) * BORDER_PX
    sheet_h = rows * cell_h + (rows + 1) * BORDER_PX

    sheet = np.full((sheet_h, sheet_w, 3), BORDER_BGR, dtype=np.uint8)
    for idx, (bgr, label, is_cut) in enumerate(tiles):
        r, c = divmod(idx, cols)
        resized = cv2.resize(bgr, (cell_w, cell_h), interpolation=cv2.INTER_AREA)
        badged = _draw_tile_badge(resized, label, is_cut=is_cut)
        y0 = BORDER_PX + r * (cell_h + BORDER_PX)
        x0 = BORDER_PX + c * (cell_w + BORDER_PX)
        sheet[y0:y0 + cell_h, x0:x0 + cell_w] = badged

    destination.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".jpg", sheet, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
    if not ok:
        raise RemakeSceneDetectionError(localized_message("视频关键帧拼图编码失败"))
    destination.write_bytes(encoded.tobytes())
    return destination


def _write_tail_frame(bgr: np.ndarray, destination: Path) -> Path:
    resized = _resize_bounded(bgr, MAX_TAIL_SIDE)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
    if not ok:
        raise RemakeSceneDetectionError(localized_message("视频尾帧图像编码失败"))
    destination.write_bytes(encoded.tobytes())
    return destination


def _build_overview_sheets(
    candidates: list[tuple[FrameSample, float, float]],
    output_dir: Path,
) -> tuple[list[Path], list[dict[str, Any]]]:
    """对全片各自然子镜头的清晰代表帧做直方图去重，生成 1~2 张全局资产总览拼图。"""
    clusters: list[dict[str, Any]] = []
    for sample, seg_start, seg_end in candidates:
        matched = None
        for cluster in clusters:
            dist = float(cv2.compareHist(cluster["hist"], sample.hsv_hist, cv2.HISTCMP_BHATTACHARYYA))
            if dist < OVERVIEW_HIST_DEDUP_DISTANCE:
                matched = cluster
                break
        span = {"start_seconds": round(seg_start, 3), "end_seconds": round(seg_end, 3)}
        if matched is None:
            clusters.append({
                "sample": sample,
                "hist": sample.hsv_hist,
                "intervals": [span],
            })
        else:
            matched["intervals"].append(span)
            if sample.sharpness > matched["sample"].sharpness * 1.12:
                matched["sample"] = sample
                matched["hist"] = sample.hsv_hist

    clusters.sort(key=lambda item: item["sample"].timestamp)
    max_total = OVERVIEW_MAX_SHEETS * OVERVIEW_TILES_PER_SHEET
    if len(clusters) > max_total:
        indices = np.linspace(0, len(clusters) - 1, num=max_total).round().astype(int).tolist()
        seen_idx: set[int] = set()
        picked = []
        for i in indices:
            if i not in seen_idx:
                seen_idx.add(i)
                picked.append(clusters[i])
        clusters = picked

    overview_paths: list[Path] = []
    overview_timeline: list[dict[str, Any]] = []
    for tile_no, cluster in enumerate(clusters, start=1):
        s: FrameSample = cluster["sample"]
        overview_timeline.append({
            "tile": tile_no,
            "frame_seconds": round(s.timestamp, 2),
            "observed_intervals": cluster["intervals"],
        })

    for sheet_idx in range(0, len(clusters), OVERVIEW_TILES_PER_SHEET):
        chunk = clusters[sheet_idx:sheet_idx + OVERVIEW_TILES_PER_SHEET]
        base_no = sheet_idx + 1
        tiles = [
            (
                item["sample"].tile_bgr,
                f"#{base_no + offset} {item['sample'].timestamp:.1f}s",
                False,
            )
            for offset, item in enumerate(chunk)
        ]
        path = output_dir / f"overview-{len(overview_paths) + 1:02d}.jpg"
        _compose_contact_sheet(tiles, path)
        overview_paths.append(path)

    return overview_paths, overview_timeline


def build_remake_sheets(
    video_path: Path,
    output_dir: Path,
    *,
    shot_limit: int | None = None,
    natural_cuts: bool = True,
    detector: SceneDetector | None = None,
) -> RemakeSheetsBundle:
    """单次顺序扫描视频，生成全局总览拼图、逐分镜时间码拼图、跨批衔接尾帧与边界清单。"""
    active_detector = detector or (
        SceneDetector(shot_limit, natural_cuts=natural_cuts)
        if shot_limit is not None
        else scene_detector
    )
    scenes = active_detector.detect(video_path)
    if not scenes:
        raise RemakeSceneDetectionError(localized_message("来源视频没有可分析的镜头"))

    output_dir.mkdir(parents=True, exist_ok=True)
    intervals = [active_detector.interval(start, end) for start, end in scenes]

    capture = cv2.VideoCapture(str(video_path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 1])
    try:
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        if not math.isfinite(fps) or fps <= 0:
            fps = float(scenes[0][0].get_framerate() or 25.0)
        step = max(1, int(round(fps / SAMPLE_TARGET_FPS)))

        # 精确切点前后帧必须采样，其余帧按 step 抽样，兼顾速度与切点精度
        mandatory_frames: set[int] = set()
        for span in intervals:
            for sec in (span["start_seconds"], span["end_seconds"], *span.get("internal_cuts", [])):
                center = max(0, int(round(sec * fps)))
                for delta in (-2, -1, 0, 1, 2):
                    if center + delta >= 0:
                        mandatory_frames.add(center + delta)

        shot_sheet_paths: list[Path] = []
        tail_frame_paths: list[Path] = []
        durations: list[float] = []
        boundaries: dict[str, dict[str, Any]] = {}
        overview_candidates: list[tuple[FrameSample, float, float]] = []

        shot_cursor = 0
        shot_buffer: list[FrameSample] = []
        prev_gray: np.ndarray | None = None
        last_valid_sample: FrameSample | None = None
        frame_idx = 0

        def flush_shot(index: int, samples: list[FrameSample]) -> None:
            span = dict(intervals[index])
            start_s = float(span["start_seconds"])
            end_s = float(span["end_seconds"])
            duration = max(0.04, end_s - start_s)
            active_samples = samples or ([last_valid_sample] if last_valid_sample is not None else [])
            if not active_samples:
                raise RemakeSceneDetectionError(localized_message("来源视频没有可分析的镜头"))

            internal_cuts = list(span.get("internal_cuts") or [])
            visual_cuts = _detect_fine_cuts(active_samples, start_s, end_s, internal_cuts)
            picked = _select_shot_keyframes(active_samples, start_s, end_s, visual_cuts)
            hints = _measure_camera_and_motion(active_samples, visual_cuts)

            tiles: list[tuple[np.ndarray, str, bool]] = []
            tile_seconds: list[float] = []
            for tile_no, (sample, is_cut) in enumerate(picked, start=1):
                rel = max(0.0, sample.timestamp - start_s)
                prefix = "CUT " if is_cut else ""
                label = f"{prefix}#{tile_no} {sample.timestamp:.1f}s (+{rel:.1f}s)"
                tiles.append((sample.tile_bgr, label, is_cut))
                tile_seconds.append(round(sample.timestamp, 2))

            sheet_name = f"shot-{index + 1:03d}.jpg"
            tail_name = f"tail-{index + 1:03d}.jpg"
            sheet_path = _compose_contact_sheet(tiles, output_dir / sheet_name)
            tail_path = _write_tail_frame(active_samples[-1].tile_bgr, output_dir / tail_name)

            # 每个自然子段保留最清晰的一帧参与全局资产总览去重
            sub_points = [start_s, *[c for c in visual_cuts if start_s < c < end_s], end_s]
            for seg_a, seg_b in zip(sub_points, sub_points[1:]):
                seg_samples = [
                    s for s in active_samples
                    if seg_a - 1e-3 <= s.timestamp <= seg_b + 1e-3
                ] or active_samples
                best = max(seg_samples, key=lambda s: s.sharpness)
                overview_candidates.append((best, seg_a, seg_b))

            span["visual_hints"] = {
                **hints,
                "tile_seconds": tile_seconds,
                **({"detected_cuts": visual_cuts} if visual_cuts else {}),
            }
            span["tail_file"] = tail_name
            shot_sheet_paths.append(sheet_path)
            tail_frame_paths.append(tail_path)
            durations.append(duration)
            boundaries[sheet_name] = span

        while shot_cursor < len(intervals):
            if frame_idx not in mandatory_frames and (frame_idx % step != 0):
                if not capture.grab():
                    break
                frame_idx += 1
                continue

            ok, frame_bgr = capture.read()
            if not ok or frame_bgr is None:
                break
            pts_ms = float(capture.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
            timestamp = pts_ms / 1000.0 if pts_ms > 0 and frame_idx > 0 else frame_idx / fps

            while shot_cursor < len(intervals) and timestamp >= float(intervals[shot_cursor]["end_seconds"]) - 1e-6:
                if shot_buffer or last_valid_sample is not None:
                    flush_shot(shot_cursor, shot_buffer)
                    shot_buffer = []
                    shot_cursor += 1
                else:
                    break
            if shot_cursor >= len(intervals):
                break

            tile_bgr = _resize_bounded(frame_bgr, CANDIDATE_MAX_SIDE)
            h, w = tile_bgr.shape[:2]
            thumb_h = max(16, int(round(h * THUMB_WIDTH / float(max(1, w)))))
            thumb_bgr = cv2.resize(tile_bgr, (THUMB_WIDTH, thumb_h), interpolation=cv2.INTER_AREA)
            gray_thumb = cv2.cvtColor(thumb_bgr, cv2.COLOR_BGR2GRAY)
            sharpness = float(cv2.Laplacian(gray_thumb, cv2.CV_64F).var())
            motion_score, subtitle_change = _block_motion(prev_gray, gray_thumb)
            prev_gray = gray_thumb

            sample = FrameSample(
                frame_index=frame_idx,
                timestamp=timestamp,
                tile_bgr=tile_bgr,
                gray_thumb=gray_thumb,
                hsv_hist=_hsv_histogram(thumb_bgr),
                sharpness=sharpness,
                motion_score=motion_score,
                subtitle_change=subtitle_change,
            )
            last_valid_sample = sample
            if timestamp >= float(intervals[shot_cursor]["start_seconds"]) - (1.0 / fps):
                shot_buffer.append(sample)
            frame_idx += 1

        while shot_cursor < len(intervals):
            flush_shot(shot_cursor, shot_buffer)
            shot_buffer = []
            shot_cursor += 1
    finally:
        capture.release()

    overview_paths, overview_timeline = _build_overview_sheets(overview_candidates, output_dir)
    if not overview_paths and shot_sheet_paths:
        fallback_overview = output_dir / "overview-01.jpg"
        fallback_overview.write_bytes(shot_sheet_paths[0].read_bytes())
        overview_paths = [fallback_overview]

    (output_dir / "boundaries.json").write_text(json.dumps(boundaries, ensure_ascii=False))
    (output_dir / "overview.json").write_text(
        json.dumps(
            {
                "files": [p.name for p in overview_paths],
                "timeline": overview_timeline,
            },
            ensure_ascii=False,
        )
    )
    return RemakeSheetsBundle(
        overview_paths=overview_paths,
        shot_sheet_paths=shot_sheet_paths,
        tail_frame_paths=tail_frame_paths,
        durations=durations,
        boundaries=boundaries,
        overview_timeline=overview_timeline,
    )


def encode_lowres_clip(
    video_path: Path,
    start_seconds: float,
    duration_seconds: float,
    destination: Path,
    *,
    max_width: int = 480,
    fps: float = 4.0,
    include_audio: bool = True,
) -> Path:
    """在可选轻量视频模式下编码 480p 低码率短片，避免上传 1280p 原片。"""
    import subprocess

    destination.parent.mkdir(parents=True, exist_ok=True)
    audio_args = ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "48k", "-ac", "1"] if include_audio else ["-an"]
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-y",
        "-ss", f"{max(0.0, start_seconds):.3f}",
        "-threads", "1", "-i", str(video_path),
        "-t", f"{max(0.1, duration_seconds):.3f}",
        "-map", "0:v:0",
        *audio_args,
        "-vf", f"fps={fps:g},scale=min({max_width}\\,iw):min({max_width}\\,ih):force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
        "-threads", "1", "-filter_threads", "1", "-movflags", "+faststart",
        str(destination),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise RemakeSceneDetectionError(localized_message("轻量代理视频编码失败")) from error
    if not destination.is_file() or destination.stat().st_size == 0:
        raise RemakeSceneDetectionError(localized_message("轻量代理视频编码失败"))
    return destination
