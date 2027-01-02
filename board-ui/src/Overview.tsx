import { useState } from 'react'
import {
  Box,
  CalendarClock,
  ChevronRight,
  Crosshair,
  Ellipsis,
  Eye,
  FileText,
  Info,
  MapPin,
  Package,
  Pause,
  Play,
  Power,
  Radio,
  ChartNoAxesCombined,
  Timer,
  Trophy,
  Wallet,
  type LucideIcon,
} from 'lucide-react'
import {
  activity,
  throneActivity,
  throneBag,
  throneDue,
  type ThroneState,
  modeNames,
  elapsed,
  fmt,
  mean,
  moment,
  saleChart,
  sum,
  type Data,
  type Item,
  type Command,
  type Game,
  type Route,
} from './model'
import {
  Empty,
  ItemIcon,
  Jump,
  Menu,
  More,
  NumberText,
  Select,
  Tip,
  useWidth,
  type Go,
  type Show,
} from './parts'
import { Countdown, GameBanner, LocalGameControls, OverviewControls, type AskControl } from './Automation'
import LootRecent from './LootRecent'
import { includedLoot, lootName, lootStats, orangeLoot } from './lootModel'

export function itemDetails(row: Item) {
  return {
    title: row.name || '名称待核',
    icon: row.name || '',
    color: row.color || '',
    subtitle: '桌面破坏神 · 物品账本',
    fields: [
      ['进包时间', row.when.replace('T', ' ').slice(0, 19)],
      ['画面颜色', row.color || '待核'],
      ['数量', row.quantity_label],
      ['地图', row.map || '待核'],
      ['所属趟次', row.trip_label],
      ['处置状态', row.status],
      ['进包批次', row.batch.slice(0, 8) + ' · ' + row.batch.split('-').slice(1).join('-')],
    ] as [string, string][],
  }
}

function Metric({
  label,
  Icon,
  value,
  digits = 0,
  unit,
}: {
  label: string
  Icon: LucideIcon
  value: number | null
  digits?: number
  unit: string
}) {
  return (
    <div>
      <span className="metric-label">
        <Icon size={15} />
        {label}
      </span>
      <div className="metric-value">
        <NumberText value={value} digits={digits} />
        <small>{unit}</small>
      </div>
    </div>
  )
}
function GameCard({
  data,
  gameKey,
  go,
  ask,
  show,
}: {
  data: Data
  gameKey: Game
  go: Go
  ask: AskControl
  show: Show
}) {
  const tbh = gameKey === 'tbh'
  const loot = data.loot?.filter((row) => row.game === gameKey && includedLoot(row))
  const gains = loot ? lootStats(loot).quantity : undefined
  const controlPage = tbh ? 'taskbarhero' : 'deskrawl'
  const automation = data.automation?.[gameKey]
  const state = tbh ? data.observer : data.status
  const game = data.observer.tbh
  const name = tbh ? 'Task Bar Hero' : '桌面破坏神'
  const target = activity(data, tbh ? 'tbh' : 'gray')
  const fallback = tbh ? game?.level || '等待关卡记录' : state.map || '等待地图记录'
  const level = automation?.level
    ? String(automation.level)
    : automation?.mode
      ? modeNames[automation.mode]
      : fallback
  const gray = data.runs.filter((r) => r.result === '通关')
  const clears = tbh ? data.tbh.filter((r) => r.kind === '通关') : gray
  const accepting = tbh ? state.active : (state.worker_running ?? state.active)
  const fresh = !!(state.active && accepting && (!tbh || !game?.stale))
  const visualBag = data.observer.active && !data.observer.deskrawl?.stale ? data.observer.deskrawl?.bag : null
  const bag = tbh
    ? game?.bag
    : visualBag || (state.bag_used == null ? null : state.bag_used + ' / ' + (state.capacity ?? 60))
  const message = tbh ? game?.detail : state.detail
  const last = tbh ? game?.updated_at : state.updated_at
  const info = () => {
    const obs = data.observer
    const entries: [string, string][] = [
      ['工作状态', target.title],
      ['最近关卡', level],
      [!tbh && visualBag ? '实测背包' : '最近背包', bag || '未识别'],
      ['状态更新时间', moment(last)],
    ]
    const fore: Record<string, string> = { Deskrawl: '桌面破坏神', TaskBarHero: 'TBH', 其他: '其他窗口' }
    if (obs.foreground) entries.push([obs.active ? '当前前台' : '最近前台', fore[obs.foreground] || '未知'])
    if (tbh)
      entries.push(
        ['最近收获', (loot ? loot[0] && lootName(loot[0]) : game?.loot) || '—'],
        ['宝箱提示', game?.chests?.join('、') || '—'],
        ['观测时长', elapsed(obs.seconds)],
        ['采集帧数', fmt(game?.frames)],
        ['前台变化', fmt(obs.focus_switches)],
      )
    else
      entries.push(
        ['最近阶段', state.phase || '—'],
        [
          '助手运行时长',
          elapsed((Date.parse(state.updated_at || '') - Date.parse(state.started_at || '')) / 1000),
        ],
        ['已完成趟次', fmt(state.trips)],
        ['焦点策略', data.flags.auto_return ? '定时开箱后，空闲 50 秒交还一次' : '仅手动切回'],
        ['状态说明', state.stale ? '状态超过 30 秒未更新，显示上次记录' : state.detail || '—'],
      )
    show({
      title: name,
      subtitle: automation?.enabled ? '挂机状态' : fresh ? '本机状态' : '最近记录',
      fields: automation
        ? [
            ['工作状态', target.title],
            ['当前阶段', automation.phase || '待识别'],
            ['最近关卡', level],
            ['状态更新时间', moment(automation.updated_at)],
            ['说明', automation.detail || '—'],
          ]
        : entries,
    })
  }
  const commands: [Command, LucideIcon, string][] = tbh
    ? accepting
      ? [['stop-observer', Power, '停止双窗口观察']]
      : [['start-observer', Eye, '开启双窗口观察']]
    : accepting
      ? [
          ...(data.flags.paused
            ? [['resume-gray', Play, '继续灰 4'] as [Command, LucideIcon, string]]
            : [['pause-gray', Pause, '暂停灰 4'] as [Command, LucideIcon, string]]),
          ['stop-gray', Power, '停止灰 4 助手'],
        ]
      : [['start-gray', Play, '启动灰 4 助手']]
  const liveCommands: [Command, LucideIcon, string][] = automation
    ? automation.enabled
      ? [
          [
            ((automation.paused ? 'resume-' : 'pause-') + gameKey) as Command,
            automation.paused ? Play : Pause,
            (automation.paused ? '继续 ' : '暂停 ') + name,
          ],
          [('stop-' + gameKey) as Command, Power, '停止 ' + name],
        ]
      : [[('start-' + gameKey) as Command, Play, '启动 ' + name]]
    : commands
  return (
    <article className={'game panel ' + (tbh ? 'teal' : 'ember')}>
      <GameBanner game={gameKey} />
      <button
        type="button"
        className="game-hit"
        aria-label={'打开' + name + '主页'}
        onClick={() => go({ page: controlPage })}
      />
      <div className="game-description">
        <div className="level">
          <MapPin size={14} />
          <span>
            {!automation?.enabled && !fresh && last ? '上次 · ' : ''}
            {level}
          </span>
        </div>
        <span className={'status ' + target.tone}>
          {target.tone === 'paused' ? (
            <Pause size={12} fill="currentColor" />
          ) : target.tone === 'ok' ? (
            <Radio size={13} />
          ) : (
            <span className="dot" />
          )}
          {target.title}
        </span>
        {automation && (
          <div className="game-countdown">
            <Timer size={14} aria-hidden="true" />
            <span>{tbh ? '下次开箱' : '下次拾取'}</span>
            <strong>
              <Countdown state={automation} />
            </strong>
          </div>
        )}
        <Menu
          label={name + '操作'}
          button={
            <button className="game-more">
              <Ellipsis size={18} />
            </button>
          }
        >
          <More.Item onSelect={info}>
            <Info size={16} />
            运行详情
          </More.Item>
          <More.Item onSelect={() => go({ page: tbh ? 'tbh' : 'runs' })}>
            <FileText size={16} />
            {tbh ? '查看观测日志' : '查看实战记录'}
          </More.Item>
          <More.Separator />
          {[...liveCommands, ...(automation && (tbh || accepting) ? commands : [])].map(([cmd, I, text]) => (
            <More.Item
              key={cmd}
              disabled={data.readonly}
              className={cmd.startsWith('stop-') ? 'destructive' : ''}
              onSelect={() => ask(cmd)}
            >
              <I size={15} />
              {text}
            </More.Item>
          ))}
        </Menu>
      </div>
      <div className="game-metrics">
        <Metric Icon={Trophy} label="通关次数" value={clears.length} unit="次" />
        <Metric Icon={Timer} label="平均用时" value={mean(clears)} unit="秒" digits={1} />
        <Metric
          Icon={Package}
          label={gains === undefined && tbh ? '获得提示' : '已记录收获'}
          value={
            gains ??
            (tbh ? data.tbh.filter((t) => t.kind === '获得').length : sum(data.items.map((i) => i.count)))
          }
          unit={gains === undefined && tbh ? '条' : '件'}
        />
      </div>
      {!automation && fresh && (
        <div className="live-state">
          <strong>{tbh ? game?.phase : state.phase}</strong>
          <span>{message}</span>
          {bag && (
            <b>
              {!tbh && visualBag ? '实测背包' : '背包'} {bag}
            </b>
          )}
        </div>
      )}
    </article>
  )
}

function ThroneCard({ data, state, go, ask }: { data: Data; state: ThroneState; go: Go; ask: AskControl }) {
  const stats = data.automation?.throne?.book
  const book = state.book
  const target = throneActivity(state)
  const action = state?.enabled ? (state.paused ? 'resume' : 'pause') : 'start'
  const ActionIcon = action === 'pause' ? Pause : Play
  const actionLabel = action === 'pause' ? '暂停' : action === 'resume' ? '继续' : '启动'
  const bag = throneBag(state)
  const last = book?.runs[0]
  const due = throneDue(state)
  const open = () => go({ page: 'throne' })
  return (
    <article className="game panel throne-card">
      <GameBanner game="throne" />
      <button type="button" className="game-hit" aria-label="打开挂机王座主页" onClick={open} />
      <div className="game-description">
        <div className="level">
          <MapPin size={14} />
          <span>{state?.level || '等待关卡识别'}</span>
        </div>
        <span className={'status ' + target.tone}>
          <span className="dot" />
          {target.title}
        </span>
        <Menu
          label="挂机王座操作"
          button={
            <button className="game-more">
              <Ellipsis size={18} />
            </button>
          }
        >
          <More.Item onSelect={open}>
            <FileText size={16} />
            查看战况与收获
          </More.Item>
          <More.Separator />
          <More.Item disabled={data.readonly} onSelect={() => ask(`${action}-throne`)}>
            <ActionIcon size={15} />
            {actionLabel}挂机王座
          </More.Item>
          {state?.enabled && (
            <More.Item disabled={data.readonly} className="destructive" onSelect={() => ask('stop-throne')}>
              <Power size={15} />
              停止挂机王座
            </More.Item>
          )}
        </Menu>
      </div>
      <div className="game-metrics">
        <Metric Icon={Trophy} label="通关次数" value={stats && !stats.error ? stats.wins : null} unit="次" />
        <Metric Icon={Timer} label="平均用时" value={stats?.average_seconds ?? null} digits={1} unit="秒" />
        <Metric Icon={Package} label="背包剩余" value={bag?.free ?? null} unit="格" />
      </div>
      <dl className="throne-card-readings">
        <div>
          <dt>最高通关</dt>
          <dd>{book?.best_clear || '待识别'}</dd>
        </div>
        <div>
          <dt>最近一场</dt>
          <dd>{last ? `${last.level} · ${last.kind}${last.baseline ? ' · 历史' : ''}` : '待识别'}</dd>
        </div>
        <div>
          <dt>待办</dt>
          <dd>
            {due ? (
              <>
                {state.next_kind} · <Countdown state={state} />
              </>
            ) : book?.pending ? (
              `待核对 · ${book.pending.operation}`
            ) : (
              '暂无'
            )}
          </dd>
        </div>
        <div>
          <dt>最后观测</dt>
          <dd>
            {state.last_frame_at ? (
              <time dateTime={state.last_frame_at}>{moment(state.last_frame_at)}</time>
            ) : (
              '待识别'
            )}
          </dd>
        </div>
      </dl>
    </article>
  )
}
function prettyTick(v: number) {
  return v >= 1000 ? Number((v / 1000).toFixed(1)) + 'k' : String(v)
}
const shortTime = (ms: number, day = false) =>
  new Date(ms).toLocaleString(
    'zh-CN',
    day ? { month: '2-digit', day: '2-digit' } : { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
  )
function GoldChart({ bins }: { bins: ReturnType<typeof saleChart> }) {
  const [cursor, set] = useState<number | null>(null)
  const { width, ref } = useWidth()
  const h = 158,
    pad = 42,
    edge = 23,
    base = h - 24,
    w = Math.max(width, 210) - edge - pad
  const n = bins.length
  const x = (i: number) => pad + (w * i) / Math.max(1, n - 1)
  const top = Math.max(...bins.map((v) => v.value), 1)
  const scale = Math.pow(10, Math.floor(Math.log10(top)))
  const step = (Math.ceil(top / 3 / (scale / 10)) * scale) / 10
  const y = (v: number) => base - (v / (step * 3)) * (base - 13)
  const index = cursor === null || cursor >= n ? n - 1 : cursor
  const interactive = cursor === null || cursor >= n ? null : bins[cursor]
  const path = bins
    .map((v, i) => {
      if (!i) return 'M' + x(0) + ',' + y(v.value)
      const t = (x(i - 1) + x(i)) / 2
      return 'C' + t + ',' + y(bins[i - 1].value) + ' ' + t + ',' + y(v.value) + ' ' + x(i) + ',' + y(v.value)
    })
    .join(' ')
  const ticks = Math.max(2, Math.min(n, Math.floor(w / 69) + 1))
  const multiday = n > 1 && bins[n - 1].time - bins[0].time >= 86400000
  const pos = interactive ? x(cursor!) : 0
  return (
    <div ref={ref} className="chart" aria-label="分时出售金币折线图">
      {!n ? (
        <Empty>所选日期没有已确认的金币收入</Empty>
      ) : (
        <>
          <svg
            width="100%"
            height="100%"
            viewBox={'0 0 ' + width + ' ' + h}
            preserveAspectRatio="none"
            role="img"
            aria-label="各时段已核实的出售金币"
            focusable="false"
          >
            <defs>
              <linearGradient id="revenue-fill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--accent)" stopOpacity=".23" />
                <stop offset="100%" stopColor="var(--accent)" stopOpacity=".005" />
              </linearGradient>
            </defs>
            {[0, 1, 2, 3].map((i) => (
              <g key={i}>
                <line
                  x1={pad}
                  x2={pad + w}
                  y1={y(i * step)}
                  y2={y(i * step)}
                  stroke="currentColor"
                  strokeDasharray={i === 0 ? '0' : '2 5'}
                />
                <text x={pad - 13} y={y(i * step) + 4} textAnchor="end">
                  {prettyTick(i * step)}
                </text>
              </g>
            ))}
            {Array.from({ length: ticks }, (_, i) => {
              const j = Math.round(((n - 1) * i) / (ticks - 1))
              return (
                <text key={i} x={x(j)} y={h - 2} textAnchor="middle">
                  {shortTime(bins[j].time, multiday)}
                </text>
              )
            })}
            <path
              d={path + ' L' + x(n - 1) + ',' + base + ' L' + pad + ',' + base + ' Z'}
              fill="url(#revenue-fill)"
            />
            <path
              d={path}
              stroke="var(--accent)"
              fill="none"
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth="2.4"
              vectorEffect="non-scaling-stroke"
            />
            {interactive ? (
              <line x1={pos} x2={pos} y1={8} y2={base} stroke="var(--dim)" strokeDasharray="3 3" />
            ) : null}
            {bins.map((bin, i) =>
              i === cursor || i === n - 1 ? (
                <circle
                  key={i}
                  cx={x(i)}
                  cy={y(bin.value)}
                  r={4.5}
                  fill="var(--accent)"
                  stroke="var(--panel)"
                  strokeWidth={2}
                />
              ) : null,
            )}
          </svg>
          <div
            tabIndex={0}
            role="slider"
            aria-label="查看时段收益"
            aria-valuenow={index}
            aria-valuetext={shortTime(bins[index]?.time || 0) + ' ' + fmt(bins[index]?.value) + ' 金币'}
            aria-valuemin={0}
            aria-valuemax={n - 1}
            className="chart-event"
            onPointerMove={(e) =>
              set(
                Math.min(
                  n - 1,
                  Math.max(
                    0,
                    Math.round(
                      ((e.clientX - e.currentTarget.getBoundingClientRect().left - pad) / w) * (n - 1),
                    ),
                  ),
                ),
              )
            }
            onPointerLeave={() => set(null)}
            onBlur={() => set(null)}
            onKeyDown={(e) => {
              if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) {
                e.preventDefault()
                set(
                  e.key === 'Home'
                    ? 0
                    : e.key === 'End'
                      ? n - 1
                      : Math.max(0, Math.min(n - 1, index + (e.key === 'ArrowRight' ? 1 : -1))),
                )
              } else if (e.key === 'Escape') set(null)
            }}
          />
          {interactive && (
            <div className="chart-info" style={{ left: Math.min(width - 164, Math.max(0, pos - 77)) }}>
              <small>
                {moment(
                  new Date(interactive.time).toLocaleDateString('sv-SE') + 'T' + shortTime(interactive.time),
                ).slice(0, 12)}{' '}
                — {shortTime(interactive.until)}
              </small>
              <b>{fmt(interactive.value)} 金币</b>
              <span>
                原生 {fmt(interactive.native)} · 商店 {fmt(interactive.shop)}
              </span>
            </div>
          )}
        </>
      )}
    </div>
  )
}

function Revenue({ data, go }: { data: Data; go: Go }) {
  const [bin, set] = useState('每 5 分钟')
  const sales = data.sales
  const minutes = parseInt(bin.slice(2))
  const bins = saleChart(sales, minutes)
  const actual = bins.length ? (bins[0].until - bins[0].time) / 60000 : minutes
  const [native, shop] = [true, false].map((n) =>
    sum(sales.filter((s) => (s.kind === '原生出售') === n).map((s) => s.gold)),
  )
  return (
    <section className="panel revenue">
      <div className="between">
        <h2>
          <ChartNoAxesCombined size={18} aria-hidden="true" />
          出售收益{' '}
          <Tip text="按成交时间统计已核实的金币，长时间范围自动合并相邻时段。无记录时段的实际收入未知。" />
        </h2>
        <Select
          label="时间间隔"
          value={actual === minutes ? bin : `自动 · ${actual} 分钟`}
          action={set}
          options={['每 5 分钟', '每 10 分钟', '每 15 分钟']}
          small
        />
      </div>
      <div className="big-num">
        <span className="coin" aria-hidden="true" />
        <NumberText value={sum(sales.map((s) => s.gold))} />
        <small>金币</small>
      </div>
      <GoldChart bins={bins} />
      <div className="revenue-sub">
        <span>
          原生出售 <b>{fmt(native)}</b>
        </span>
        <i />
        <span>
          商店出售 <b>{fmt(shop)}</b>
        </span>
        <Jump label="看明细" onClick={() => go({ page: 'sales' })} />
      </div>
    </section>
  )
}
function Loot({ data, go, show }: { data: Data; go: Go; show: Show }) {
  const [onlyGold, set] = useState(false)
  const rows = onlyGold ? data.items.filter((r) => r.color === '橙色') : data.items
  return (
    <section className="panel loot">
      <div className="between">
        <h2>最近进包</h2>
        <Jump onClick={() => go({ page: 'items', filter: onlyGold ? '橙色' : undefined })} />
      </div>
      <div className="loot-list">
        {rows.length ? (
          rows.slice(0, 5).map((row) => (
            <button key={row.id} onClick={() => show(itemDetails(row))}>
              <ItemIcon name={row.name || ''} color={row.color} />
              <span className="loot-label">{row.name || '名称待核'}</span>
              <span className="qty">×{row.count ?? '?'}</span>
              <time>{moment(row.when, true)}</time>
            </button>
          ))
        ) : (
          <Empty />
        )}
      </div>
      <div className="loot-foot">
        <button className="check-toggle" role="switch" aria-checked={onlyGold} onClick={() => set(!onlyGold)}>
          <span />
          只看橙色
        </button>
        <span>{fmt(rows.length)} 条记录</span>
      </div>
    </section>
  )
}
function OverviewStrip({ data, go }: { data: Data; go: Go }) {
  const cards: [LucideIcon, string, number, string, Route, string][] = [
    [Box, '收存完成', data.trips.filter((t) => !t.partial).length, '趟', { page: 'trips' }, 'amber'],
    [Wallet, '成交记录', data.sales.length, '笔', { page: 'sales' }, 'mint'],
    [
      Crosshair,
      '橙色物品',
      data.loot
        ? data.loot.filter((row) => includedLoot(row) && orangeLoot(row)).length
        : data.items.filter((i) => i.color === '橙色').length,
      '条',
      { page: data.loot ? 'loot' : 'items', filter: '橙色' },
      'coral',
    ],
    [CalendarClock, 'TBH 事件', data.tbh.length, '条', { page: 'tbh' }, 'aqua'],
  ]
  return (
    <div className="strip">
      {cards.map(([I, label, n, unit, route, tone]) => (
        <button key={label} onClick={() => go(route)}>
          <span className={'strip-i ' + tone}>
            <I size={18} />
          </span>
          <span>{label}</span>
          <b>{fmt(n)}</b>
          <small>{unit}</small>
          <ChevronRight size={15} />
        </button>
      ))}
    </div>
  )
}
export default function Overview({
  data,
  liveThrone,
  go,
  ask,
  show,
}: {
  data: Data
  liveThrone?: ThroneState
  go: Go
  ask: AskControl
  show: Show
}) {
  return (
    <div className="overview">
      <OverviewControls data={data} go={go} ask={ask} />
      <LocalGameControls data={data} ask={ask} />
      <div className={'games' + (liveThrone ? ' games-three' : '')}>
        <GameCard data={data} gameKey="deskrawl" go={go} ask={ask} show={show} />
        <GameCard data={data} gameKey="tbh" go={go} ask={ask} show={show} />
        {liveThrone && <ThroneCard data={data} state={liveThrone} go={go} ask={ask} />}
      </div>
      <div className="lower">
        <Revenue data={data} go={go} />
        {data.loot ? <LootRecent rows={data.loot} go={go} /> : <Loot data={data} go={go} show={show} />}
      </div>
      <OverviewStrip data={data} go={go} />
    </div>
  )
}
