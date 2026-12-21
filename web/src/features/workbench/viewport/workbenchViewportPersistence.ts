import type { WorkbenchViewport } from '../types/workbenchTypes';

interface WorkbenchViewportFocus {
  centerX: number;
  centerY: number;
  zoom: number;
}

interface ViewportSize {
  width: number;
  height: number;
}

const STORAGE_PREFIX = 'novel-workbench:viewport:v1:';
export const WORKBENCH_MIN_ZOOM = 0.15;
export const WORKBENCH_MAX_ZOOM = 4;
const WHEEL_ZOOM_SENSITIVITY = 0.0012;
const WHEEL_ZOOM_MAX_STEP_DELTA = 120;

export function zoomViewportByWheel(
  viewport: WorkbenchViewport,
  point: { x: number; y: number },
  deltaY: number,
  deltaMode = 0,
  minZoom = WORKBENCH_MIN_ZOOM,
  maxZoom = WORKBENCH_MAX_ZOOM,
): WorkbenchViewport {
  const unit = deltaMode === 1 ? 16 : deltaMode === 2 ? 100 : 1;
  const clamped = Math.max(-WHEEL_ZOOM_MAX_STEP_DELTA, Math.min(WHEEL_ZOOM_MAX_STEP_DELTA, deltaY * unit));
  const factor = Math.exp(-clamped * WHEEL_ZOOM_SENSITIVITY);
  const nextZoom = Math.min(maxZoom, Math.max(minZoom, viewport.zoom * factor));
  if (nextZoom === viewport.zoom)
    return viewport;
  const scale = nextZoom / viewport.zoom;
  return {
    x: point.x - (point.x - viewport.x) * scale,
    y: point.y - (point.y - viewport.y) * scale,
    zoom: nextZoom,
  };
}

function validNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

export function viewportToFocus(viewport: WorkbenchViewport, size: ViewportSize): WorkbenchViewportFocus {
  const zoom = Math.max(0.01, viewport.zoom);
  return {
    centerX: (size.width / 2 - viewport.x) / zoom,
    centerY: (size.height / 2 - viewport.y) / zoom,
    zoom,
  };
}

export function focusToViewport(focus: WorkbenchViewportFocus, size: ViewportSize): WorkbenchViewport {
  return {
    x: size.width / 2 - focus.centerX * focus.zoom,
    y: size.height / 2 - focus.centerY * focus.zoom,
    zoom: focus.zoom,
  };
}

export function saveWorkbenchViewport(workspaceKey: string, viewport: WorkbenchViewport, size: ViewportSize): void {
  if (!workspaceKey || size.width <= 0 || size.height <= 0)
    return;
  try {
    globalThis.localStorage?.setItem(`${STORAGE_PREFIX}${workspaceKey}`, JSON.stringify({ ...viewportToFocus(viewport, size), width: size.width, height: size.height }));
  }
  catch {
    // Storage can be unavailable in private or restricted browser contexts.
  }
}

function readSavedFocus(workspaceKey: string) {
  try {
    const serialized = globalThis.localStorage?.getItem(`${STORAGE_PREFIX}${workspaceKey}`);
    if (!serialized) return null;
    const focus = JSON.parse(serialized) as WorkbenchViewportFocus & Partial<ViewportSize>;
    if (!validNumber(focus.centerX) || !validNumber(focus.centerY) || !validNumber(focus.zoom) || focus.zoom < WORKBENCH_MIN_ZOOM || focus.zoom > WORKBENCH_MAX_ZOOM)
      return null;
    return focus;
  }
  catch {
    return null;
  }
}

export function loadWorkbenchViewport(workspaceKey: string, size: ViewportSize): WorkbenchViewport | null {
  if (!workspaceKey || size.width <= 0 || size.height <= 0)
    return null;
  const focus = readSavedFocus(workspaceKey);
  return focus ? focusToViewport(focus, size) : null;
}

export function loadWorkbenchViewForExport(workspaceKey: string) {
  const focus = readSavedFocus(workspaceKey);
  if (!focus || !validNumber(focus.width) || !validNumber(focus.height) || focus.width <= 0 || focus.height <= 0)
    return null;
  const canvasSize = { width: focus.width, height: focus.height };
  return { viewport: focusToViewport(focus, canvasSize), canvasSize };
}
