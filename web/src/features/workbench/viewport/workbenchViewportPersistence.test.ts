import { expect, it } from 'vitest'
import { WORKBENCH_MAX_ZOOM, WORKBENCH_MIN_ZOOM, focusToViewport, viewportToFocus, zoomViewportByWheel } from './workbenchViewportPersistence'

it('preserves the flow-space center when the canvas resizes', () => {
  const focus = viewportToFocus(
    { x: -200, y: -100, zoom: 0.5 },
    { width: 1200, height: 800 },
  )
  const resized = focusToViewport(focus, { width: 1600, height: 900 })

  expect(viewportToFocus(resized, { width: 1600, height: 900 })).toEqual(focus)
})

it('applies gentle cursor-anchored Ctrl+wheel zoom steps and respects zoom bounds', () => {
  const start = { x: 100, y: 50, zoom: 1 }
  const cursor = { x: 400, y: 300 }
  const zoomedIn = zoomViewportByWheel(start, cursor, -120, 0)

  // A single standard mouse wheel notch (~120px) zooms ~15% instead of 500%+
  expect(zoomedIn.zoom).toBeGreaterThan(1.1)
  expect(zoomedIn.zoom).toBeLessThan(1.2)
  // Flow point under the cursor stays anchored
  const flowBeforeX = (cursor.x - start.x) / start.zoom
  const flowAfterX = (cursor.x - zoomedIn.x) / zoomedIn.zoom
  expect(flowAfterX).toBeCloseTo(flowBeforeX, 5)

  // Clamps to min/max zoom bounds
  const atMin = zoomViewportByWheel({ x: 0, y: 0, zoom: WORKBENCH_MIN_ZOOM }, cursor, 500, 0)
  expect(atMin.zoom).toBe(WORKBENCH_MIN_ZOOM)
  const atMax = zoomViewportByWheel({ x: 0, y: 0, zoom: WORKBENCH_MAX_ZOOM }, cursor, -500, 0)
  expect(atMax.zoom).toBe(WORKBENCH_MAX_ZOOM)
})
