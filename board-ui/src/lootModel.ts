import { fmt, gameNames, type LootRow } from './model'

const MARKET_THRESHOLD_FEN = 21
export const marketThresholdLabel = '¥' + (MARKET_THRESHOLD_FEN / 100).toFixed(2)
export const includedLoot = (row: LootRow) => !row.excluded_from_stats
export const lootNeedsReview = (row: LootRow) => !row.verified || row.count == null
export const marketEligible = (row: LootRow) =>
  includedLoot(row) && row.market?.eligible === true && row.market.state !== 'excluded'
export const aboveMarketThreshold = (row: LootRow) =>
  marketEligible(row) &&
  row.market.state === 'priced' &&
  row.market.above_threshold === true &&
  typeof row.market.price_fen === 'number' &&
  Number.isInteger(row.market.price_fen) &&
  row.market.price_fen > MARKET_THRESHOLD_FEN

export function lootStats(rows: LootRow[]) {
  let quantity = 0
  let stacked = 0
  let pending = 0
  let aboveThreshold = 0
  for (const row of rows) {
    if (!includedLoot(row)) continue
    const count = row.count ?? 0
    quantity += count
    if (row.stacked) stacked += count
    if (lootNeedsReview(row)) pending++
    if (aboveMarketThreshold(row)) aboveThreshold += count
  }
  return { quantity, stacked, pending, aboveThreshold }
}

export const lootName = (row: LootRow) => row.name || '名称待核'
export const lootQuality = (row: LootRow) => row.quality || '品级待核'
export const lootCount = (row: LootRow) => (row.count == null ? '待核' : '+' + fmt(row.count))
export const orangeLoot = (row: LootRow) => row.color === '橙色' || /^(远古|传[奇说])/.test(row.quality)
export const normalizeLootSearch = (text: string) => text.normalize('NFKC').trim().toLowerCase()
export const lootMatches = (row: LootRow, search: string) => {
  const query = normalizeLootSearch(search)
  return (
    !query ||
    [row.name, row.quality, row.kind, row.map, row.note, gameNames[row.game]].some(
      (value) => value && normalizeLootSearch(value).includes(query),
    )
  )
}

export function lootGroups(rows: LootRow[]) {
  const groups = new Map<string, LootRow[]>()
  for (const row of rows) {
    const key = row.name ? JSON.stringify([row.game, row.name, lootQuality(row), row.kind]) : row.id
    const group = groups.get(key)
    if (group) group.push(row)
    else groups.set(key, [row])
  }
  return [...groups.entries()].map(([key, group]) => ({
    key,
    latest: group[0],
    records: group.length,
    quantityKnown: group.some((row) => row.count != null),
    ...lootStats(group),
  }))
}
