import { useMemo, useState, useEffect } from 'react'
import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  getPaginationRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Download, Search, X } from 'lucide-react'
import { toast } from 'sonner'
import {
  bridge,
  automationGameNames,
  automationModeNames,
  elapsed,
  fmt,
  gameNames,
  modeNames,
  moment,
  qualityTone,
  sections,
  sum,
  totals,
  type Data,
  type Detail,
  type Page,
  type Row,
  type Section,
  type Route,
} from './model'
import { Empty, ItemIcon, Select, Tip, type Go, type Show } from './parts'

type Field = {
  k: string
  title: string
  style?: 'item' | 'time' | 'color' | 'badge' | 'value' | 'note' | 'gold'
  hide?: boolean
}
type Layout = { data: Row[]; fields: Field[]; filters: string[]; note: string }
const f = (k: string, title: string, style?: Field['style'], hide = false): Field => ({ k, title, style, hide })
const when = f('when', '时间', 'time')
const name = f('name', '物品名称', 'item')
const count = f('count', '数量', 'value')
const quality = f('quality', '品质 / 颜色', 'color')
const status = f('status', '状态', 'badge')
const map = f('map', '地图', 'note')
const duration = f('duration', '用时', 'value')
const gold = f('gold', '金币', 'gold')
const kind = f('kind', '来源', 'badge')
const trip = f('trip_label', '趟次')
const asTrip = (id: number | null) => (id != null ? '第 ' + id + ' 趟' : '待归趟')
const amounts = (value: number | null, unit: string) => fmt(value) + (value == null ? '' : unit)
const makeLayout = (view: Section, d: Data): Layout => {
  const all = totals(d.items)
  switch (view) {
    case 'items':
      return {
        data: d.items.map((i) => ({ ...i, map: i.map || '待核', quality: i.color || '待核' })),
        fields: [name, quality, count, when, map, trip, status],
        filters: ['quality', 'map', 'status'],
        note: '名称和颜色按进包画面记录。收存完成表示这趟已整理，不代表单件入库。',
      }
    case 'pickups':
      return {
        data: d.pickups.map((r) => ({ ...r, map: r.map || '待核', trip_label: asTrip(r.trip_id) })),
        fields: [when, f('detail', '本批收获', 'note'), map, trip],
        filters: ['map', 'trip_label'],
        note: '一次拾取可以包含多件装备，按进包批次计数。',
      }
    case 'totals':
      return {
        data: all.map((i) => ({ ...i })),
        fields: [
          name,
          f('known', '已读数量', 'value'),
          f('occurrences', '出现次数', 'value'),
          f('unknown', '数量待核', 'value'),
          f('when', '最近进包', 'time'),
        ],
        filters: [],
        note: '按名称汇总，同一物品的未知数量单独列出。',
      }
    case 'runs':
      return {
        data: d.runs.map((r) => ({ ...r, map: r.map || '待核' })),
        fields: [
          when,
          map,
          f('result', '结果', 'badge'),
          duration,
          f('tier', '裂隙层数', 'value', true),
          f('cumulative', '结算累计通关', 'value', true),
          ...[f('wave', '波次'), f('exp', '经验', 'value'), gold, f('loot', '掉落', 'note')].map((x) => ({
            ...x,
            hide: !d.runs.some((r) => (r as Row)[x.k] != null && (r as Row)[x.k] !== '—'),
          })),
        ],
        filters: ['map', 'result'],
        note: '每次新结算记一局。层数和结算累计通关可在详情查看。',
      }
    case 'sales':
      return {
        data: d.sales.map((r) => ({ ...r })),
        fields: [
          name,
          kind,
          quality,
          count,
          gold,
          when,
          f('slot', '原格', undefined, true),
          f('trip', '趟号', undefined, true),
        ],
        filters: ['kind'],
        note: '批量交易按整笔金额记录，未知金币不计入合计。',
      }
    case 'preview': {
      const preview = d.preview
      const old = !preview.items.some((p) => p.blocker != null) && preview.blocker_count == null
      const blocked =
        preview.blocker_count ?? preview.items.filter((i) => i.blocker || i.decision === '暂缓入库').length
      return {
        data: preview.items.map((p) => ({
          ...p,
          location: (typeof p.page === 'number' ? '仓库 ' + p.page + ' 页' : p.page) + ' · ' + p.slot,
          blockFlag: p.blocker || p.decision === '暂缓入库' ? '入库阻挡' : '其他',
        })),
        fields: [
          name,
          f('location', '位置'),
          quality,
          f('decision', '判定', 'badge'),
          f('reason', '依据', 'note'),
          ...(old ? [] : [f('blockFlag', '入库检查', undefined, true)]),
          f('price', '预计金币', 'gold', true),
        ],
        filters: old ? ['decision'] : ['decision', 'blockFlag'],
        note:
          '最近一次核验 · ' +
          moment(preview.updated_at) +
          '　' +
          (old
            ? '这是旧版历史预览，当前按白名单逐件入库。'
            : '阻挡入库 ' + blocked + ' 格。' + (preview.detail || '')),
      }
    }
    case 'trips':
      return {
        data: d.trips.map((r) => ({
          ...r,
          trip_label: r.partial ? '仓满收尾' : asTrip(r.id),
          status: r.partial ? '部分收存' : r.trial ? '提前回城' : '已完成',
        })),
        fields: [
          trip,
          when,
          map,
          duration,
          f('stored_slots', '腾出格数', 'value'),
          status,
          f('stored_items', '核实件数', 'value', true),
          f('report', '本趟报告', 'note', true),
        ],
        filters: ['status'],
        note: '每趟从刷图到回城整理，再到同一关卡重新开战。点击查看收获明细。',
      }
    case 'automation':
      return {
        data: (d.automation?.events || []).map((row) => ({
          ...row,
          gameName: automationGameNames[row.game] || row.game,
          modeName: row.mode ? automationModeNames[row.mode] || row.mode : '待核',
          name: row.name ?? row.items?.join('、'),
        })),
        fields: [
          when,
          f('gameName', '游戏'),
          f('modeName', '模式'),
          f('kind', '操作', 'badge'),
          f('detail', '状态与回执', 'note'),
          f('name', '物品', 'note'),
          count,
          f('before', '操作前', undefined, true),
          f('after', '操作后', undefined, true),
        ],
        filters: ['gameName', 'modeName', 'kind'],
        note: '各游戏的操作和回执。缺失的数量或材料变化标为待核。',
      }
    case 'tbh':
      return {
        data: d.tbh.map((r) => ({ ...r })),
        fields: [
          when,
          f('kind', '事件', 'badge'),
          f('detail', '观测内容', 'note'),
          f('session', '观察开始', 'time'),
        ],
        filters: ['kind'],
        note: '首次连接的历史行标为「初见」，不会重复计入新增通关和获得。',
      }
    default:
      return { data: [], fields: [], filters: [], note: '' }
  }
}
const value = (field: Field, r: Row, full = false) => {
  const v = r[field.k]
  if (field.k === 'count' && v == null && r.quantity_label) return String(r.quantity_label)
  if (v == null || v === '') return '—'
  if (field.style === 'time') return full ? String(v).slice(0, 19).replace('T', ' ') : moment(String(v))
  if (field.k === 'duration') return typeof v === 'number' && v < 120 ? fmt(v, 2) + ' 秒' : elapsed(v)
  if (field.style === 'value' || field.style === 'gold') return typeof v === 'number' ? fmt(v) : String(v)
  return String(v)
}
function detail(view: Section, row: Row, fields: Field[]): Detail {
  return {
    title: String(row.name || row.trip_label || row.kind || row.map || sections[view]),
    subtitle: sections[view],
    icon: row.name ? String(row.name) : undefined,
    color: String(row.quality || ''),
    fields: fields
      .filter((it) => it.style !== 'item' && it.k !== 'report')
      .map((it) => [it.title, value(it, row, true)]),
    report: row.report ? String(row.report) : undefined,
  }
}

function Cell({ field, row }: { field: Field; row: Row }) {
  const text = value(field, row)
  const style = field.style
  if (style === 'item')
    return (
      <span className="with-icon">
        <ItemIcon name={text} color={String(row.quality || '')} />
        <b>{text}</b>
      </span>
    )
  if (style === 'color')
    return (
      <span className={'quality q-' + qualityTone(text)}>
        <i />
        {text}
      </span>
    )
  if (style === 'badge') {
    const tone = /待核|暂缓|部分|提醒|满包|提前/.test(text)
      ? 'gold'
      : /已完成|通关|完成收存|已出售|已进包/.test(text)
        ? 'green'
        : /已开箱|获得|商店/.test(text)
          ? 'blue'
          : 'muted'
    return <span className={'badge q-' + tone}>{text}</span>
  }
  return (
    <span className={'cell ' + (style || '')} title={style === 'note' ? text : undefined}>
      {text}
    </span>
  )
}
const grouped: Partial<Record<Page, Section[]>> = {
  items: ['items', 'pickups', 'totals'],
  sales: ['sales', 'preview'],
}
const sectionLabel = (s: Section) => (s === 'items' ? '物品明细' : s === 'sales' ? '出售实绩' : sections[s])

export default function Records({ data, route, go, show }: { data: Data; route: Route; go: Go; show: Show }) {
  const view = route.section || route.page
  const [filter, setFilter] = useState<Record<string, string>>((): Record<string, string> =>
    route.automationGame
      ? { gameName: automationGameNames[route.automationGame] }
      : route.game
        ? { gameName: gameNames[route.game] }
        : route.filter
          ? { quality: route.filter }
          : {},
  )
  const [term, setTerm] = useState(route.term || '')
  const [sort, setSort] = useState<SortingState>([])
  const [pagination, setPagination] = useState({ pageIndex: 0, pageSize: 10 })
  const [saving, setSaving] = useState(false)
  const layout = useMemo(() => makeLayout(view, data), [view, data])
  const visible = layout.fields.filter((it) => !it.hide)
  const available = layout.filters.map((key) => {
    const values = [...new Set(layout.data.map((r) => String(r[key] || '待核')))]
    const all =
      key === 'blockFlag'
        ? '全部入库判定'
        : '全部' + (layout.fields.find((f) => f.k === key)?.title.split(' ')[0] || '')
    return { key, options: [all, ...values] }
  })
  const rows = useMemo(
    () =>
      layout.data.filter((r) => {
        const q = term.normalize('NFKC').trim().toLowerCase()
        return (
          Object.entries(filter).every(([k, v]) => !v || String(r[k] || '待核') === v) &&
          (!q ||
            layout.fields.some((f) => value(f, r, true).normalize('NFKC').toLowerCase().includes(q)) ||
            String(r.report || '').includes(q))
        )
      }),
    [layout, filter, term],
  )
  const subtotal = (native: boolean) =>
    amounts(
      sum(rows.filter((r) => (r.kind === '原生出售') === native).map((s) => s.gold as number | null)),
      ' 金币',
    )
  const note =
    view === 'sales'
      ? '原生出售 ' + subtotal(true) + '　 /　商店出售 ' + subtotal(false) + '　·　' + layout.note
      : layout.note
  const columns = useMemo<ColumnDef<Row>[]>(
    () =>
      layout.fields
        .filter((f) => !f.hide)
        .map((field) => ({
          id: field.k,
          header: field.title,
          accessorFn: (row: Row) => row[field.k] ?? undefined,
          cell: (context) => <Cell field={field} row={context.row.original} />,
          sortUndefined: 'last',
        })),
    [layout.fields],
  )
  const table = useReactTable({
    columns,
    data: rows,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    onSortingChange: (u) => {
      setSort(u)
      setPagination((p) => ({ ...p, pageIndex: 0 }))
    },
    state: { sorting: sort, pagination },
    onPaginationChange: setPagination,
    autoResetPageIndex: false,
  })
  const lastPage = Math.max(0, table.getPageCount() - 1)
  useEffect(() => {
    if (pagination.pageIndex > lastPage) setPagination((p) => ({ ...p, pageIndex: lastPage }))
  }, [pagination.pageIndex, lastPage])
  const first = () => setPagination((p) => ({ ...p, pageIndex: 0 }))
  const reset = () => {
    first()
    setFilter({})
    setTerm('')
  }
  async function download() {
    setSaving(true)
    try {
      const result = await bridge()?.export_csv(view, [
        layout.fields.map((f) => f.title),
        ...table.getSortedRowModel().rows.map((r) => layout.fields.map((f) => value(f, r.original, true))),
      ])
      if (!result?.ok) toast.error(result?.message || '导出失败')
      else
        toast.success(result.message, {
          action: { label: '打开目录', onClick: () => void bridge()?.open_exports() },
        })
    } catch {
      toast.error('无法写入导出文件，请检查目录权限')
    } finally {
      setSaving(false)
    }
  }
  const group = grouped[route.page]
  const invalid = !!term || Object.keys(filter).some((k) => filter[k])
  return (
    <section className="records panel">
      <div className="section-heading">
        {group ? (
          <nav className="section-tabs" aria-label="记录分类">
            {group.map((key) => (
              <button
                key={key}
                aria-current={view === key ? 'page' : undefined}
                onClick={() => go({ page: route.page, section: key })}
              >
                {sectionLabel(key)}
              </button>
            ))}
          </nav>
        ) : (
          <h2>
            {sections[view]} <span className="count">{fmt(layout.data.length)}</span>
          </h2>
        )}
        <button
          className="button"
          onClick={download}
          disabled={saving || rows.length === 0 || data.readonly}
          title={data.readonly ? '只读预览' : undefined}
        >
          <Download size={15} />
          {saving ? '正在导出' : '导出 CSV'}
        </button>
      </div>
      <div className="filters">
        <div className="search-box">
          <Search size={16} />
          <input
            aria-label="搜索当前记录"
            type="search"
            placeholder="搜索当前记录…"
            value={term}
            onChange={(e) => {
              setTerm(e.target.value)
              first()
            }}
          />
        </div>
        {available.map(({ key, options }) => (
          <Select
            key={key}
            options={options}
            value={filter[key] || options[0]}
            label={options[0]}
            action={(v) => {
              setFilter({ ...filter, [key]: v === options[0] ? '' : v })
              first()
            }}
          />
        ))}
        {invalid && (
          <button className="link" onClick={reset}>
            <X size={14} />
            清空
          </button>
        )}
      </div>
      <div className="records-note">
        <Tip text={note} />
        <span>{note}</span>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            {table.getHeaderGroups().map((g) => (
              <tr key={g.id}>
                {g.headers.map((h) => (
                  <th
                    key={h.id}
                    aria-sort={
                      h.column.getIsSorted() === 'asc'
                        ? 'ascending'
                        : h.column.getIsSorted() === 'desc'
                          ? 'descending'
                          : 'none'
                    }
                  >
                    <button onClick={h.column.getToggleSortingHandler()}>
                      {flexRender(h.column.columnDef.header, h.getContext())}
                      {h.column.getIsSorted() === 'desc' ? (
                        <ArrowDown size={14} />
                      ) : h.column.getIsSorted() === 'asc' ? (
                        <ArrowUp size={14} />
                      ) : (
                        <ArrowUpDown size={13} />
                      )}
                    </button>
                  </th>
                ))}
                <th className="arrow-cell">
                  <span className="sr-only">详情</span>
                </th>
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((r) => {
              const viewDetail = () => show(detail(view, r.original, layout.fields))
              return (
                <tr key={r.id} onClick={viewDetail}>
                  {r.getVisibleCells().map((c) => (
                    <td key={c.id}>{flexRender(c.column.columnDef.cell, c.getContext())}</td>
                  ))}
                  <td className="arrow-cell">
                    <button
                      className="icon-btn"
                      aria-label={'查看' + value(visible[0], r.original) + '详情'}
                      onClick={(e) => {
                        e.stopPropagation()
                        viewDetail()
                      }}
                    >
                      <ChevronRight size={16} />
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {!rows.length && (
        <Empty>
          {invalid ? '没有匹配的记录' : '所选日期没有记录'}
          {invalid && (
            <button className="link" onClick={reset}>
              重置筛选
            </button>
          )}
        </Empty>
      )}
      <div className="paging">
        <span>共 {fmt(rows.length)} 条</span>
        <Select
          label="每页条数"
          options={['10 条 / 页', '20 条 / 页', '50 条 / 页']}
          action={(v) => table.setPageSize(parseInt(v))}
          value={pagination.pageSize + ' 条 / 页'}
          small
        />
        <div>
          <button
            className="icon-btn"
            disabled={!table.getCanPreviousPage()}
            aria-label="上一页"
            onClick={() => table.previousPage()}
          >
            <ChevronLeft size={17} />
          </button>
          <span>
            {pagination.pageIndex + 1} / {Math.max(1, table.getPageCount())}
          </span>
          <button
            className="icon-btn"
            disabled={!table.getCanNextPage()}
            aria-label="下一页"
            onClick={() => table.nextPage()}
          >
            <ChevronRight size={17} />
          </button>
        </div>
      </div>
    </section>
  )
}
