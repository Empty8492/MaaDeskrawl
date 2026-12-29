import { useEffect, useState } from 'react'
import { ExternalLink, Image, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'
import { bridge, gameNames, moment, type LootRow } from './model'
import { includedLoot, lootCount, lootName, lootQuality, marketEligible } from './lootModel'
import { Modal } from './parts'

const hasMarketDetails = (row: LootRow) =>
  row.kind === '装备' || !!row.market?.hash || !!row.market?.price || row.market?.eligible !== undefined

export function LootMarketPrice({ row, compact = false }: { row: LootRow; compact?: boolean }) {
  if (!hasMarketDetails(row)) return <span className="loot-subtle">—</span>
  const quote = row.market
  const hasPrice =
    includedLoot(row) &&
    quote?.eligible !== false &&
    !!quote?.price &&
    (quote.state === 'priced' || quote.state === 'stale')
  const state = quote?.state === 'unknown' ? '待更新' : quote?.label || '待更新'
  return (
    <span className="loot-price" title={compact ? state : undefined}>
      {hasPrice ? <strong>{quote.price}</strong> : <span className="loot-subtle">{state}</span>}
      {quote?.state === 'stale' && <small>旧报价</small>}
      {!compact && quote?.updated_at && <small>更新于 {moment(quote.updated_at)}</small>}
    </span>
  )
}

export function LootDetail({
  row,
  readOnly,
  refresh,
  refreshing,
  marketUpdating,
  close,
}: {
  row: LootRow
  readOnly?: boolean
  refresh: () => void
  refreshing: boolean
  marketUpdating: boolean
  close: () => void
}) {
  const [evidence, setEvidence] = useState('')
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [opening, setOpening] = useState(false)
  const api = bridge()
  const marketURL = includedLoot(row) && row.market?.eligible !== false ? row.market?.url : null
  useEffect(() => {
    if (readOnly) setEvidence('')
  }, [readOnly])

  async function showEvidence() {
    if (!api?.loot_evidence || readOnly) return
    setBusy(true)
    setStatus('')
    try {
      const result = await api.loot_evidence(row.id)
      const image = result.image
      if (result.ok && image && /^data:image\/(?:png|jpeg|webp);base64,/.test(image)) setEvidence(image)
      else setStatus(result.message || '无法读取本地截图')
    } catch {
      setStatus('无法读取本地截图')
    } finally {
      setBusy(false)
    }
  }

  async function openListing() {
    if (!api?.open_market || readOnly || !marketURL) return
    setOpening(true)
    try {
      const result = await api.open_market(row.id)
      if (!result.ok) toast.error(result.message || '无法打开 Steam 市场')
    } catch {
      toast.error('无法打开 Steam 市场')
    } finally {
      setOpening(false)
    }
  }

  const fields = [
    ['品级', lootQuality(row)],
    ['种类', row.kind || '待核'],
    ['本次增量', lootCount(row)],
    ['记录状态', row.verified && row.count != null ? '已核实' : '待核实'],
    ['叠入原格', row.stacked ? '是' : '否'],
    ['背包格位', row.slot == null ? '待核' : String(row.slot)],
    ['拾取时间', moment(row.when)],
    ['地图', row.map || '待核'],
    ['记录来源', row.source || '待核'],
    ['批次', row.batch || '待核'],
  ]
  return (
    <Modal title={lootName(row)} subtitle={gameNames[row.game] + ' · 收获记录'} close={close} wide>
      <dl className="loot-details">
        {fields.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {row.note && <p className="loot-detail-note">{row.note}</p>}
      {!includedLoot(row) && <p className="loot-detail-note">{row.exclusion_reason || '不参与收获统计'}</p>}
      {hasMarketDetails(row) && (
        <div className="loot-market-panel">
          <div>
            <h3>Steam 社区市场</h3>
            <LootMarketPrice row={row} />
            {row.market?.hash && <small className="loot-market-name">{row.market.hash}</small>}
          </div>
          <div className="loot-toolbar-actions">
            {marketURL && (
              <button
                className="button"
                onClick={openListing}
                disabled={readOnly || !api?.open_market || opening}
              >
                <ExternalLink size={14} /> 打开 Steam 市场
              </button>
            )}
            <button
              className="button"
              onClick={refresh}
              disabled={
                readOnly || !api?.refresh_market || refreshing || marketUpdating || !marketEligible(row)
              }
            >
              <RefreshCw size={14} className={refreshing ? 'spin' : ''} /> 查询此件价格
            </button>
          </div>
        </div>
      )}
      {row.evidence && (
        <div className="loot-evidence">
          <button className="button" disabled={readOnly || !api?.loot_evidence || busy} onClick={showEvidence}>
            <Image size={15} /> {busy ? '正在读取' : '查看记录截图'}
          </button>
          {status && <p role="status">{status}</p>}
          {!readOnly && evidence && <img alt={lootName(row) + '的记录截图'} src={evidence} />}
        </div>
      )}
    </Modal>
  )
}
