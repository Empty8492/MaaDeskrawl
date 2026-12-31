import { useMemo, useState } from 'react'
import {
  ChevronLeft,
  ScanSearch,
  ChevronRight,
  Download,
  Layers,
  Package,
  RefreshCw,
  Search,
  TrendingUp,
} from 'lucide-react'
import { toast } from 'sonner'
import { bridge, fmt, gameNames, moment, type Data, type Game, type LootRow, type Route } from './model'
import {
  aboveMarketThreshold,
  includedLoot,
  lootGroups,
  lootMatches,
  lootName,
  lootNeedsReview,
  lootQuality,
  lootStats,
  marketEligible,
  marketThresholdLabel,
  orangeLoot,
} from './lootModel'
import { LootDetail } from './LootDetail'
import LootTable from './LootTable'

const PAGE_SIZE = 12
const headers = [
  '时间',
  '游戏',
  '地图',
  '物品',
  '种类',
  '品级',
  '画面颜色',
  '入包增量',
  '叠入原格',
  '核实状态',
  'Steam 价格',
  '市场状态',
  '报价时间',
  '来源',
  '备注',
]
type MarketFilter = 'eligible' | 'above' | ''

export default function LootLedger({
  data,
  route,
  refreshSnapshot,
}: {
  data: Data
  route: Route
  refreshSnapshot: () => Promise<void>
}) {
  const [term, setTerm] = useState(route.term || '')
  const [game, setGame] = useState<Game | ''>(route.game || '')
  const [quality, setQuality] = useState('')
  const [kind, setKind] = useState('')
  const [review, setReview] = useState('')
  const [orange, setOrange] = useState(route.filter === '橙色')
  const [marketFilter, setMarketFilter] = useState<MarketFilter>('')
  const [showExcluded, setShowExcluded] = useState(false)
  const [groupByItem, setGroupByItem] = useState(false)
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState('')
  const [marketAction, setMarketAction] = useState<'all' | 'one' | null>(null)
  const [saving, setSaving] = useState(false)
  const api = bridge()
  const rows = useMemo(() => data.loot ?? [], [data.loot])
  const scopedRows = useMemo(
    () => rows.filter((row) => includedLoot(row) !== showExcluded),
    [rows, showExcluded],
  )
  const { qualities, kinds } = useMemo(() => {
    const inGame = game ? scopedRows.filter((row) => row.game === game) : scopedRows
    return {
      qualities: [...new Set(inGame.map(lootQuality))].sort((a, b) => a.localeCompare(b, 'zh-CN')),
      kinds: [...new Set(inGame.map((row) => row.kind).filter(Boolean))].sort((a, b) =>
        a.localeCompare(b, 'zh-CN'),
      ),
    }
  }, [scopedRows, game])
  const filteredRows = useMemo(
    () =>
      scopedRows.filter(
        (row) =>
          (!game || row.game === game) &&
          (!quality || lootQuality(row) === quality) &&
          (!kind || row.kind === kind) &&
          (!orange || orangeLoot(row)) &&
          (review !== 'stacked' || row.stacked) &&
          (review !== 'pending' || lootNeedsReview(row)) &&
          lootMatches(row, term),
      ),
    [scopedRows, game, quality, kind, orange, review, term],
  )
  const matched = useMemo(() => {
    if (showExcluded || !marketFilter) return filteredRows
    return filteredRows.filter(marketFilter === 'above' ? aboveMarketThreshold : marketEligible)
  }, [showExcluded, marketFilter, filteredRows])
  const grouped = groupByItem && !showExcluded
  const groups = useMemo(() => (grouped ? lootGroups(matched) : []), [grouped, matched])
  const baseStats = useMemo(() => lootStats(filteredRows), [filteredRows])
  const stats = useMemo(
    () => (matched === filteredRows ? baseStats : lootStats(matched)),
    [matched, filteredRows, baseStats],
  )
  const shown = grouped ? groups.length : matched.length
  const pages = Math.max(1, Math.ceil(shown / PAGE_SIZE))
  const current = Math.min(page, pages - 1)
  const start = current * PAGE_SIZE
  const visible = grouped
    ? groups.slice(start, start + PAGE_SIZE).map((group) => ({ row: group.latest, group }))
    : matched.slice(start, start + PAGE_SIZE).map((row) => ({ row, group: undefined }))
  const detail = rows.find((row) => row.id === selected)
  const filtered = !!(term || game || quality || kind || orange || review || (!showExcluded && marketFilter))
  const readonly = data.readonly
  const marketUpdate = data.market_update
  const updatingMarket = marketAction === 'all' || !!marketUpdate?.running
  const updateProgress =
    marketUpdate?.running && marketUpdate.total > 0
      ? ` · ${fmt(marketUpdate.done)} / ${fmt(marketUpdate.total)}`
      : ''
  const updateStatus =
    marketUpdate &&
    [
      marketUpdate.updated_at && `最近更新 ${moment(marketUpdate.updated_at)}`,
      marketUpdate.failed > 0 && `${fmt(marketUpdate.failed)} 项未更新`,
      marketUpdate.limited && 'Steam 请求受限',
    ]
      .filter(Boolean)
      .join(' · ')

  function reset() {
    setTerm('')
    setGame('')
    setQuality('')
    setKind('')
    setOrange(false)
    setReview('')
    setMarketFilter('')
    setPage(0)
  }

  function toggleMarket(filter: MarketFilter) {
    setMarketFilter((current) => (current === filter ? '' : filter))
    setPage(0)
  }

  function toggleExcluded() {
    setShowExcluded(!showExcluded)
    setQuality('')
    setKind('')
    setOrange(false)
    setPage(0)
  }

  async function updateAllPrices() {
    if (readonly || !api?.refresh_market_all || marketAction || updatingMarket) return
    setMarketAction('all')
    try {
      const result = await api.refresh_market_all()
      if (result.ok) toast.success(result.message || '已开始更新全账本价格')
      else toast.error(result.message || '无法更新价格')
      await refreshSnapshot()
    } catch {
      toast.error('无法更新价格')
    } finally {
      setMarketAction(null)
    }
  }

  async function updateOnePrice(row: LootRow) {
    if (readonly || !api?.refresh_market || marketAction || updatingMarket || !marketEligible(row)) return
    setMarketAction('one')
    try {
      const result = await api.refresh_market([row.id])
      if (result.ok) toast.success(result.message || '已提交 Steam 查价')
      else toast.error(result.message || 'Steam 查价失败')
    } catch {
      toast.error('Steam 查价失败')
    } finally {
      setMarketAction(null)
    }
  }

  async function download() {
    if (showExcluded || readonly || !api || saving || matched.length === 0) return
    setSaving(true)
    try {
      const result = await api.export_csv('loot', [
        headers,
        ...matched.map((row) => [
          row.when,
          gameNames[row.game],
          row.map,
          lootName(row),
          row.kind,
          lootQuality(row),
          row.color ?? '',
          row.count == null ? '待核' : String(row.count),
          row.stacked ? '是' : '否',
          lootNeedsReview(row) ? '待核实' : '已核实',
          row.market?.price ?? '',
          row.market?.label ?? '',
          row.market?.updated_at ?? '',
          row.source,
          row.note,
        ]),
      ])
      if (result.ok) toast.success(result.message || '收获记录已导出')
      else toast.error(result.message || '导出失败')
    } catch {
      toast.error('导出失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="loot-ledger">
      {!showExcluded && (
        <dl className="loot-summary" aria-label="收获汇总">
          <div>
            <dt>
              <Package size={18} aria-hidden="true" />
              已记录的入包数量
            </dt>
            <dd>
              {fmt(stats.quantity)} <small>件</small>
            </dd>
          </div>
          <div>
            <dt>
              <Layers size={18} aria-hidden="true" />
              叠入已有格位
            </dt>
            <dd>
              {fmt(stats.stacked)} <small>件</small>
            </dd>
          </div>
          <div>
            <dt>
              <ScanSearch size={18} aria-hidden="true" />
              待核实记录
            </dt>
            <dd>
              {fmt(stats.pending)} <small>条</small>
            </dd>
          </div>
        </dl>
      )}
      <section className="records panel" aria-label="收获明细">
        <div className="section-heading loot-ledger-heading">
          {showExcluded ? (
            <h2>已排除的收获</h2>
          ) : (
            <div className="section-tabs" aria-label="收获查看方式">
              <button
                aria-pressed={!grouped}
                onClick={() => {
                  setGroupByItem(false)
                  setPage(0)
                }}
              >
                <Package size={15} /> 按记录
              </button>
              <button
                aria-pressed={grouped}
                onClick={() => {
                  setGroupByItem(true)
                  setPage(0)
                }}
              >
                <Layers size={15} /> 按物品
              </button>
            </div>
          )}
          <div className="loot-toolbar-actions">
            <button
              className="button"
              aria-label="更新价格"
              title="更新整个账本中有市场版本的物品"
              onClick={updateAllPrices}
              disabled={readonly || !!marketAction || updatingMarket || !api?.refresh_market_all}
            >
              <RefreshCw size={15} className={updatingMarket ? 'spin' : ''} aria-hidden="true" />
              {updatingMarket ? `正在更新价格${updateProgress}` : '更新价格'}
            </button>
            {!showExcluded && (
              <button
                className="button"
                onClick={download}
                disabled={readonly || !api || saving || matched.length === 0}
              >
                <Download size={15} /> {saving ? '正在导出' : '导出 CSV'}
              </button>
            )}
          </div>
        </div>
        <div className="loot-quick-filters" role="group" aria-label="收获快捷筛选">
          {!showExcluded && (
            <>
              <button
                className="button loot-high-filter"
                aria-pressed={marketFilter === 'above'}
                aria-describedby="loot-market-basis"
                onClick={() => toggleMarket('above')}
              >
                <TrendingUp size={15} aria-hidden="true" />
                高于 {marketThresholdLabel}
                <span className="loot-high-count">{fmt(baseStats.aboveThreshold)} 件</span>
              </button>
              <button
                className="button"
                title="对应品种收录于 Steam 市场目录"
                aria-pressed={marketFilter === 'eligible'}
                onClick={() => toggleMarket('eligible')}
              >
                有市场版本
              </button>
            </>
          )}
          <button className="button loot-excluded-filter" aria-pressed={showExcluded} onClick={toggleExcluded}>
            排除项
          </button>
        </div>
        <div className="filters loot-filters">
          <div className="search-box">
            <Search size={16} />
            <input
              aria-label="搜索收获"
              type="search"
              placeholder="搜物品名、品质或地图"
              value={term}
              onChange={(event) => {
                setTerm(event.target.value)
                setPage(0)
              }}
            />
          </div>
          <select
            aria-label="筛选游戏"
            value={game}
            onChange={(event) => {
              setGame(event.target.value as Game | '')
              setQuality('')
              setKind('')
              setPage(0)
            }}
          >
            <option value="">全部游戏</option>
            <option value="deskrawl">{gameNames.deskrawl}</option>
            <option value="tbh">{gameNames.tbh}</option>
          </select>
          <select
            aria-label="筛选品级"
            value={quality}
            onChange={(event) => {
              setQuality(event.target.value)
              setPage(0)
            }}
          >
            <option value="">全部品级</option>
            {qualities.map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
          <select
            aria-label="筛选种类"
            value={kind}
            onChange={(event) => {
              setKind(event.target.value)
              setPage(0)
            }}
          >
            <option value="">全部种类</option>
            {kinds.map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
          <select
            aria-label="筛选记录状态"
            value={review}
            onChange={(event) => {
              setReview(event.target.value)
              setPage(0)
            }}
          >
            <option value="">全部记录</option>
            <option value="stacked">只看堆叠</option>
            <option value="pending">只看待核</option>
          </select>
          {orange && <span className="loot-tag">橙色物品</span>}
          {filtered && (
            <button className="link" onClick={reset}>
              清除筛选
            </button>
          )}
        </div>
        <div className="loot-legend">
          <span>{grouped ? '按游戏、名字、品级和种类汇总' : '按入包时间排列'}</span>
          <span id="loot-market-basis">
            {showExcluded ? '这些记录未计入收获统计' : 'Steam 单件最低挂牌价 · 每次启动更新一次，也可手动更新'}
          </span>
          <span className={updatingMarket || !updateStatus ? 'sr-only' : 'loot-market-status'} role="status">
            {updatingMarket ? `正在更新全账本价格${updateProgress}` : updateStatus}
          </span>
        </div>
        <LootTable
          visible={visible}
          grouped={grouped}
          showExcluded={showExcluded}
          filtered={filtered}
          select={setSelected}
        />
        {(!showExcluded || pages > 1) && (
          <div className="loot-page">
            {!showExcluded && (
              <span>
                {fmt(shown)} {grouped ? '种物品' : '条记录'}
              </span>
            )}
            {pages > 1 && (
              <div>
                <button
                  className="button"
                  disabled={current === 0}
                  aria-label="上一页收获"
                  onClick={() => setPage(current - 1)}
                >
                  <ChevronLeft size={16} />
                </button>
                <span>
                  {current + 1} / {pages}
                </span>
                <button
                  className="button"
                  disabled={current + 1 === pages}
                  aria-label="下一页收获"
                  onClick={() => setPage(current + 1)}
                >
                  <ChevronRight size={16} />
                </button>
              </div>
            )}
          </div>
        )}
      </section>
      {detail && (
        <LootDetail
          key={detail.id}
          row={detail}
          readOnly={readonly}
          refresh={() => updateOnePrice(detail)}
          refreshing={marketAction === 'one'}
          marketUpdating={updatingMarket}
          close={() => setSelected('')}
        />
      )}
    </div>
  )
}
