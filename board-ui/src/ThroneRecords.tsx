import { useState, type ReactNode } from 'react'
import { ArrowRight, Boxes, ClipboardList, Swords } from 'lucide-react'
import {
  fmt,
  moment,
  sum,
  throneAverage,
  throneDuration,
  type ThroneAction,
  type ThroneBook,
  type ThroneDeath,
  type ThroneLoot,
  type ThroneRun,
} from './model'
import { Empty } from './parts'

const actionLabels = { pending: '进行中', confirmed: '已核验', review: '待核对', cancelled: '已取消' }
const gradeTones: Record<string, string> = {
  优秀: 'green',
  稀有: 'blue',
  史诗: 'violet',
  传奇: 'orange',
  远古: 'red',
  太古: 'pink',
  神话: 'teal',
}
const size = 10

function death(row?: ThroneDeath | null) {
  return row?.hero
    ? [row.hero, row.skill, row.damage == null ? '' : fmt(row.damage)].filter(Boolean).join(' · ')
    : '—'
}

function Table<T extends { id: number | string }>({
  columns,
  rows,
  cells,
  label,
  empty,
}: {
  columns: string[]
  rows: T[]
  cells: (row: T) => ReactNode[]
  label: string
  empty: string
}) {
  const [limit, setLimit] = useState(size)
  if (!rows.length) return <Empty>{empty}</Empty>
  return (
    <>
      <div className="throne-table-scroll" tabIndex={0} role="region" aria-label={label}>
        <table className="throne-table">
          <thead>
            <tr>
              {columns.map((column) => (
                <th scope="col" key={column}>
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, limit).map((row) => (
              <tr key={row.id}>
                {cells(row).map((cell, index) => (
                  <td key={index}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > limit && (
        <button className="link throne-more" onClick={() => setLimit((current) => current + size)}>
          显示更多 {label} <ArrowRight size={14} />
        </button>
      )}
    </>
  )
}

function RunTable({ rows }: { rows: ThroneRun[] }) {
  return (
    <Table
      columns={['战报时间', '关卡', '结果', '用时', '结算金币', '首个阵亡', '来源']}
      rows={rows}
      label="主线战报"
      empty="等待游戏统计中的战报"
      cells={(row) => [
        <time dateTime={row.when} title={'采集于 ' + moment(row.when)}>
          {row.time || moment(row.when, true)}
        </time>,
        <strong>{row.level}</strong>,
        <span className={'badge ' + (row.kind === '通关' ? 'q-green' : 'q-red')}>
          {row.kind}
          {row.baseline ? ' · 历史' : ''}
        </span>,
        throneDuration(row.seconds),
        fmt(row.gold),
        death(row.first_death),
        row.source || '待核',
      ]}
    />
  )
}

function LootTable({ rows, label = '收获账本' }: { rows: ThroneLoot[]; label?: string }) {
  return (
    <Table
      columns={['时间', '物品', '品质', '装等', '数量', '事件', '来源']}
      rows={rows}
      label={label}
      empty="等待可核实的收获记录"
      cells={(row) => [
        <time dateTime={row.when} title={'采集于 ' + moment(row.when)}>
          {row.time || moment(row.when, true)}
        </time>,
        <strong>{row.name || '名称待核'}</strong>,
        <span className={'badge q-' + (gradeTones[row.quality || ''] || 'muted')}>
          {row.quality || '待核'}
        </span>,
        row.item_level ?? '待核',
        row.count == null ? '待核' : fmt(row.count),
        [
          row.kind,
          row.baseline && '历史',
          row.verified === false && '待核',
          row.confirmed_in_bag && '已确认进包',
        ]
          .filter(Boolean)
          .join(' · '),
        row.source || '—',
      ]}
    />
  )
}

function ActionTable({ rows }: { rows: ThroneAction[] }) {
  return (
    <Table
      columns={['时间', '操作', '目标 / 说明', '结果', '消耗金币']}
      rows={rows}
      label="托管回执"
      empty="暂无托管操作回执"
      cells={(row) => [
        <time dateTime={row.when}>{moment(row.when)}</time>,
        <strong>{row.operation}</strong>,
        [row.target, row.detail].filter(Boolean).join(' · ') || '—',
        <span
          className={
            'badge q-' + (row.outcome === 'confirmed' ? 'green' : row.outcome === 'review' ? 'orange' : 'muted')
          }
        >
          {actionLabels[row.outcome]}
        </span>,
        row.outcome === 'confirmed' ? fmt(row.cost) : '—',
      ]}
    />
  )
}

export function ThroneRecords({ book }: { book?: ThroneBook }) {
  const [selectedLevel, selectLevel] = useState('')
  const runs = book?.runs || []
  const levels = [...new Set(runs.map((row) => row.level))].sort((a, b) =>
    a.localeCompare(b, 'zh-CN', { numeric: true }),
  )
  const level = levels.includes(selectedLevel) ? selectedLevel : ''
  const rows = level ? runs.filter((row) => row.level === level) : runs
  const wins = rows.filter((row) => row.kind === '通关' && !row.baseline)
  const losses = rows.filter((row) => row.kind === '战败' && !row.baseline)
  const gold = sum(wins.map((row) => row.gold))
  const status = level
    ? `${wins.length} 胜 · ${losses.length} 负`
    : book && `${book.wins} 胜 · ${book.losses} 负`
  const average = level ? throneAverage(rows) : book?.average_seconds
  const baseline = level
    ? rows.filter((row) => row.baseline).length
    : (book?.baseline_wins ?? 0) + (book?.baseline_losses ?? 0)
  const inventory = book?.inventory
  const materials = Object.entries(book?.inventory?.materials || {})
  const loot: ThroneLoot[] = []
  const forgeLoot: ThroneLoot[] = []
  for (const row of book?.loot ?? []) {
    if (row.kind === '合成消耗' || row.kind === '合成产物') forgeLoot.push(row)
    else loot.push(row)
  }
  return (
    <>
      {book?.error && (
        <p className="warning" role="status">
          {book.error}
        </p>
      )}
      <section className="panel throne-section">
        <div className="throne-section-header">
          <h2>
            <Swords size={18} />
            主线战报
          </h2>
          <span>{book?.error ? '统计待恢复' : status || '等待战报'}</span>
        </div>
        <dl className="throne-readings throne-summary">
          <div>
            <dt>平均通关时间</dt>
            <dd>{throneDuration(average)}</dd>
          </div>
          <div>
            <dt>可见胜局已知金币</dt>
            <dd>{fmt(gold)}</dd>
          </div>
        </dl>
        {!!levels.length && (
          <div className="throne-filter">
            <label>
              关卡筛选
              <select value={level} onChange={(event) => selectLevel(event.target.value)}>
                <option value="">所有关卡</option>
                {levels.map((option) => (
                  <option key={option}>{option}</option>
                ))}
              </select>
            </label>
            {baseline > 0 && <span className="throne-note">含 {baseline} 局连接前记录，单独保留。</span>}
          </div>
        )}
        <RunTable key={level} rows={rows} />
      </section>
      <section className="panel throne-section">
        <h2>
          <Boxes size={18} />
          收获账本
        </h2>
        <LootTable rows={loot} />
        {!!materials.length && (
          <details className="throne-materials">
            <summary>
              材料实存 <time>{moment(inventory?.field_times?.materials ?? inventory?.when, true)}</time>
            </summary>
            <dl className="throne-readings">
              {materials.map(([name, count]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{fmt(count)}</dd>
                </div>
              ))}
            </dl>
          </details>
        )}
      </section>
      <section className="panel throne-section">
        <h2>
          <ClipboardList size={18} />
          托管回执
        </h2>
        {book?.pending && (
          <p className="throne-note warning">
            {actionLabels[book.pending.outcome]}　{book.pending.operation}
            {book.pending.detail && ` · ${book.pending.detail}`}
          </p>
        )}
        <ActionTable rows={book?.actions || []} />
        {!!forgeLoot.length && (
          <>
            <h3 className="throne-note">装备合成明细</h3>
            <LootTable rows={forgeLoot} label="装备合成明细" />
          </>
        )}
      </section>
    </>
  )
}
