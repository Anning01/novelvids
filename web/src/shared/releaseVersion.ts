export function parseReleaseVersion(raw?: string | null): [number, number, number] | null {
  if (!raw) return null
  const cleaned = String(raw).trim().replace(/^[vV]/, '').split(/[-+]/)[0] ?? ''
  const parts = cleaned.split('.')
  if (parts.length !== 3) return null
  const nums = parts.map(part => (/^\d+$/.test(part) ? Number(part) : Number.NaN))
  if (nums.some(num => !Number.isFinite(num))) return null
  return [nums[0]!, nums[1]!, nums[2]!]
}

export function compareReleaseVersions(leftRaw?: string | null, rightRaw?: string | null): number {
  const left = parseReleaseVersion(leftRaw)
  const right = parseReleaseVersion(rightRaw)
  if (!left || !right) return 0
  for (let idx = 0; idx < 3; idx += 1) {
    if (left[idx]! !== right[idx]!) return left[idx]! > right[idx]! ? 1 : -1
  }
  return 0
}

export function isNewerReleaseVersion(latestVer?: string | null, installedVer?: string | null): boolean {
  return compareReleaseVersions(latestVer, installedVer) > 0
}
