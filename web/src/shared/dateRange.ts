export interface DateRangeValue {
  startDate: string
  endDate: string
}

export type DateRangePreset = 'all' | 'today' | '7d' | '30d' | '90d' | 'custom'

export function formatLocalYmd(date: Date): string {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

export function resolvePresetDateRange(preset: Exclude<DateRangePreset, 'custom'>, now = new Date()): DateRangeValue {
  if (preset === 'all') {
    return { startDate: '', endDate: '' }
  }
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const start = new Date(end)
  if (preset === '7d') start.setDate(end.getDate() - 6)
  else if (preset === '30d') start.setDate(end.getDate() - 29)
  else if (preset === '90d') start.setDate(end.getDate() - 89)
  return {
    startDate: formatLocalYmd(start),
    endDate: formatLocalYmd(end),
  }
}

export function detectDateRangePreset(range: DateRangeValue, now = new Date()): DateRangePreset {
  if (!range.startDate && !range.endDate) return 'all'
  for (const preset of ['today', '7d', '30d', '90d'] as const) {
    const candidate = resolvePresetDateRange(preset, now)
    if (candidate.startDate === range.startDate && candidate.endDate === range.endDate) {
      return preset
    }
  }
  return 'custom'
}

export function matchesDateRange(
  rawDate: string | null | undefined,
  range: DateRangeValue,
): boolean {
  if (!range.startDate && !range.endDate) return true
  if (!rawDate) return false
  const parsed = new Date(rawDate.includes('T') ? rawDate : rawDate.replace(' ', 'T'))
  const ymd = Number.isNaN(parsed.getTime()) ? rawDate.slice(0, 10) : formatLocalYmd(parsed)
  if (range.startDate && ymd < range.startDate) return false
  if (range.endDate && ymd > range.endDate) return false
  return true
}
