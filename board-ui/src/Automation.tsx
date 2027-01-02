import { useEffect, useState, type CSSProperties, type ReactNode } from 'react'
import {
  Activity,
  Archive,
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  Box,
  ChevronRight,
  Clock3,
  FlaskConical,
  Gamepad2,
  Layers,
  MapPin,
  Package,
  Pause,
  Play,
  Power,
  Settings2,
  Swords,
  TimerReset,
  Trophy,
  Wallet,
} from 'lucide-react'
import {
  activity,
  automationDefaults,
  bridge,
  automationGameNames,
  deskrawlAutoChestDetail,
  elapsed,
  fmt,
  gameNames,
  mean,
  modeNames,
  moment,
  sum,
  tbhStorageDetail,
  type AutomationSettings,
  type AutomationGame,
  type AutomationState,
  type CloudState,
  type Command,
  type Data,
  type Game,
  type Mode,
} from './model'
import { Empty, NumberText, type Go } from './parts'
import LootRecent from './LootRecent'
import { lootStats } from './lootModel'
import deskrawlBanner from './deskrawl-official.png'
import tbhBanner from './tbh-official.png'
import throneBanner from './throne-banner.svg'
import './automation.css'

const banners = { deskrawl: deskrawlBanner, tbh: tbhBanner, throne: throneBanner }
export function GameBanner({ game }: { game: AutomationGame }) {
  return (
    <div
      className={'landscape official-banner ' + game}
      style={{ '--banner-art': `url("${banners[game]}")` } as CSSProperties}
    >
      <img src={banners[game]} alt={automationGameNames[game]} />
      {game === 'throne' && <span aria-hidden="true" className="throne-banner-label">挂机王座</span>}
    </div>
  )
}

type Timetable = Pick<AutomationState, 'enabled' | 'paused' | 'passive' | 'next_at' | 'stale' | 'chest_job'>
export function Countdown({ state }: { state?: Timetable }) {
  const next = state?.next_at
  const [now, setNow] = useState(Date.now)
  const clearing = state?.enabled && !state.stale && state.chest_job?.active
  const tracking = !!(
    state?.enabled &&
    !state.paused &&
    !state.passive &&
    !clearing &&
    typeof next === 'number'
  )
  useEffect(() => {
    if (!tracking) return
    const tick = () => setNow(Date.now())
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  }, [tracking, next])
  if (state?.paused) return <>已暂停</>
  if (clearing) return <>清箱进行中</>
  if (state?.passive) return <>已停收</>
  if (!tracking || !next || !Number.isFinite(next)) return <>—</>
  const seconds = Math.max(0, Math.ceil(next - now / 1000))
  if (!seconds) return <>已到期</>
  const hours = Math.floor(seconds / 3600)
  const minutes = String(Math.floor(seconds / 60) % 60).padStart(2, '0')
  return (
    <>
      {hours ? hours + ':' : ''}
      {minutes}:{String(seconds % 60).padStart(2, '0')}
    </>
  )
}

export type AskControl = (command: Command, settings?: Partial<AutomationSettings>) => void

const cloudStateNames: Record<CloudState, string> = {
  running: '游戏运行中',
  pending: '等待同步',
  synced: '已核实同步',
  error: '同步失败',
  unsupported: '未启用云存档',
  unknown: '未核实',
}
const localGameNames = { deskrawl: '桌面破坏神', tbh: 'TBH', throne: '挂机王座' }
const localGameIds = ['deskrawl', 'tbh', 'throne'] as const

export function LocalGameControls({ data, ask }: { data: Data; ask: AskControl }) {
  const state = data.local_games
  if (!state) return null
  const { steam, busy, receipt, operation } = state
  const canControl = state.enabled && !data.readonly && !busy && steam?.known === true
  const running = localGameIds.filter((game) => steam?.games[game]).length
  const status = !state.enabled || data.readonly
    ? '只读预览'
    : steam?.known
      ? `${running} / 3 运行中${steam.logged_in ? '' : ' · Steam 登录待核'}`
      : 'Steam 状态待核实'
  return (
    <section className="panel local-games" aria-labelledby="local-games-heading">
      <div className="local-games-bar">
        <div className="overview-control-summary">
          <Gamepad2 size={17} aria-hidden="true" />
          <strong id="local-games-heading">本机游戏</strong>
          <span>{status}</span>
        </div>
        <div className="control-actions">
          <button
            className="button"
            disabled={!canControl || !steam?.logged_in || (running === localGameIds.length && !state.pending_restore)}
            onClick={() => ask('games-start')}
          >
            <Play size={15} aria-hidden="true" />
            {running === localGameIds.length && state.pending_restore ? '核实画面并恢复助手' : '一键开启游戏'}
          </button>
          <button className="button" disabled={!canControl || !running} onClick={() => ask('games-exit')}>
            <Power size={15} aria-hidden="true" />
            一键关闭游戏
          </button>
        </div>
      </div>
      {steam?.known && (
        <div className="local-games-cloud">
          <span>Steam 云存档</span>
          <ul aria-label="Steam 云存档状态">
            {localGameIds.map((game) => (
              <li key={game}>
                {localGameNames[game]} <b>{cloudStateNames[steam.cloud[game]] ?? cloudStateNames.unknown}</b>
              </li>
            ))}
          </ul>
        </div>
      )}
      {(busy || receipt) && (
        <p className="local-games-receipt" role="status">
          {busy ? (operation === 'games-exit' ? '正在核对关闭及云同步' : '正在核对游戏启动') : receipt?.message}
        </p>
      )}
    </section>
  )
}

export function OverviewControls({ data, ask, go }: { data: Data; ask: AskControl; go: Go }) {
  if (!data.automation) return null
  const { deskrawl, tbh, throne } = data.automation
  const games = [deskrawl, tbh]
  if (!throne) return <GroupControl data={data} ask={ask} go={go} games={games} group="both" />
  return (
    <div className="overview-control-groups">
      <GroupControl data={data} ask={ask} games={games} group="both" />
      <GroupControl data={data} ask={ask} go={go} games={[...games, throne]} group="all" />
    </div>
  )
}

function GroupControl({
  data, ask, go, games, group,
}: {
  data: Data
  ask: AskControl
  go?: Go
  games: Timetable[]
  group: 'both' | 'all'
}) {
  const live = games.filter((game) => game?.enabled)
  const ready = live.length === games.length
  const paused = ready && live.some((game) => game.paused)
  const next = `${ready ? (paused ? 'resume' : 'pause') : 'start'}-${group}` as const
  const label = group === 'all' ? '三挂' : '双挂'
  return (
    <div className="overview-control">
      <div className="overview-control-summary">
        <Gamepad2 size={17} />
        <strong>{label}控制</strong>
        <span>
          {live.length} / {games.length} 已启用{data.readonly ? ' · 只读' : ''}
        </span>
      </div>
      <div className="control-actions">
        {go && (
          <button className="button" onClick={() => go({ page: 'automation-settings' })}>
            <Settings2 size={15} />
            挂机设置
          </button>
        )}
        {!!live.length && (
          <button className="button" disabled={data.readonly} onClick={() => ask(`stop-${group}`)}>
            <Power size={15} />
            停止{label}
          </button>
        )}
        <button className="primary" disabled={data.readonly} onClick={() => ask(next)}>
          {ready && !paused ? <Pause size={15} /> : <Play size={15} />}
          {ready ? (paused ? '继续' : '暂停') : '启动'}{label}
        </button>
      </div>
    </div>
  )
}

function Stat({ label, icon, children }: { label: string; icon?: ReactNode; children: ReactNode }) {
  return (
    <div className="hub-stat">
      <dt>
        {icon}
        {label}
      </dt>
      <dd>{children}</dd>
    </div>
  )
}

function WarehouseChests({
  state,
  canControl,
  grayMode,
  ask,
}: {
  state?: AutomationState
  canControl: boolean
  grayMode: boolean
  ask: AskControl
}) {
  const job = state?.chest_job
  const ready =
    canControl &&
    grayMode &&
    state?.enabled &&
    !state.stale &&
    !state.paused &&
    !state.passive &&
    state.mode === 'gray4' &&
    state.phase === '灰 4 · 战斗'
  const counts = [
    { label: '已取出', value: job?.taken },
    { label: '已开箱', value: job?.opened },
    { label: '已出售', value: job?.sold },
    { label: '已分解', value: job?.salvaged },
    { label: '已入库', value: job?.stored },
    { label: '已跳过', value: job?.skipped },
  ].filter(({ value }) => typeof value === 'number' && Number.isFinite(value))
  const detail = !canControl
    ? '仅运行中的桌破助手可启动清箱。'
    : !job?.active && !ready
      ? '请等灰 4 正常刷图后再启动清箱。'
      : '整批开箱后读日志，商店一键出售、分解普通传奇、存入剩余物品，完成后回灰 4。'
  const phase = job && (state?.stale ? '上次进度' : state?.paused && job.active ? '已暂停' : job.phase)
  const position = [job?.batch ? `第 ${job.batch} 批` : '', job?.page ? `仓库第 ${job.page} 页` : '']
    .filter(Boolean)
    .join(' · ')
  return (
    <section className="panel hub-chests" aria-labelledby="warehouse-chests-title">
      <div className="hub-section-title">
        <h2 id="warehouse-chests-title">
          <Archive size={17} />
          仓库宝箱
        </h2>
        <button
          className="button"
          disabled={!ready || job?.active}
          aria-describedby="warehouse-chests-note"
          onClick={() => ask('warehouse-chests-deskrawl')}
        >
          清理仓库宝箱
        </button>
      </div>
      <p id="warehouse-chests-note">{job?.detail || detail}</p>
      {(phase || position) && (
        <div className="hub-chest-progress" role="status">
          {phase && <strong>{phase}</strong>}
          {position && <span>{position}</span>}
        </div>
      )}
      {!!counts.length && (
        <dl className="hub-chest-counts">
          {counts.map(({ label, value }) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{fmt(value)}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  )
}

function EventsSummary({ data, game, go }: { data: Data; game: Game; go: Go }) {
  const events = (data.automation?.events || []).filter((event) => event.game === game)
  return (
    <section className="panel hub-events">
      <div className="hub-section-title">
        <h2><Activity size={18} aria-hidden="true"/>最近执行</h2>
        <button className="link" onClick={() => go({ page: 'automation', game })}>
          查看执行记录
          <ArrowRight size={14} />
        </button>
      </div>
      {events.length ? (
        <ul className="hub-event-list">
          {events.slice(0, 5).map((event, index) => (
            <li key={event.when + ':' + index}>
              <span className="hub-event-icon">
                <Activity size={16} />
              </span>
              <p>
                <strong>{event.kind}</strong>
                <span>{event.detail}</span>
              </p>
              <time dateTime={event.when}>{moment(event.when, true)}</time>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>当前日期范围内没有执行记录</Empty>
      )}
    </section>
  )
}

export function GameHub({ data, game, ask, go }: { data: Data; game: Game; ask: AskControl; go: Go }) {
  const isTBH = game === 'tbh'
  const automation = data.automation
  const state = automation?.[game]
  const oldState = isTBH ? data.observer.tbh : data.status
  const settings = { ...automationDefaults, ...automation?.settings }
  const modeKey = isTBH ? 'tbh_mode' : 'deskrawl_mode'
  const [choice, choose] = useState<Mode>()
  const savedMode = settings[modeKey]
  const mode = choice ?? savedMode
  useEffect(() => {
    if (choice === savedMode) choose(undefined)
  }, [choice, savedMode])
  const target = activity(data, isTBH ? 'tbh' : 'gray')
  const [capacity, used] = [state?.capacity ?? oldState?.capacity, state?.bag_used ?? oldState?.bag_used]
  const actualFree = used != null && capacity != null ? Math.max(0, capacity - used) : null
  const canControl = !!automation && !data.readonly
  const action = state?.enabled ? (state.paused ? 'resume' : 'pause') : 'start'
  const modeChanged = state?.enabled && mode !== settings[modeKey]
  const command = ((modeChanged && !state?.paused ? 'start' : action) + '-' + game) as Command
  const clearRows = isTBH
    ? data.tbh.filter((row) => row.kind === '通关')
    : data.runs.filter((row) => row.result === '通关')
  const automationEvents = automation?.events.filter((row) => row.game === game) || []
  const corrosion = automationEvents.filter((row) => row.kind === '腐蚀')
  const confirmedGain = corrosion.every((row) => row.gain != null)
    ? sum(corrosion.map((row) => row.gain))
    : null
  const loot = data.loot?.filter((row) => row.game === game)
  const gains = loot
    ? lootStats(loot).quantity
    : isTBH
      ? data.tbh.filter((row) => row.kind === '获得').length
      : sum(data.items.map((row) => row.count))
  const currentMap = state?.level
    ? String(state.level)
    : state?.mode
      ? modeNames[state.mode]
      : isTBH
        ? data.observer.tbh?.level
        : data.status.map
  const invalidRecord = state?.stale || (!state?.enabled && oldState?.stale)
  const chestLabel = state?.chests?.join('、') || data.observer.tbh?.chests?.join('、') || '待识别'
  const resource = isTBH ? state?.pollution : state?.skulls
  const prefsAvailable = !!automation && !!bridge()?.save_automation
  const saveMode = (command.startsWith('start') || command.startsWith('resume')) && mode !== settings[modeKey]
  const chestJobActive = !isTBH && !!state?.chest_job?.active
  const featureTitle = isTBH ? '自动腐蚀' : '宝箱自动开启'
  const featureEnabled = isTBH ? automation?.settings.tbh_auto_corrode : automation?.settings.deskrawl_auto_chests
  return (
    <div className={'game-hub ' + game}>
      <div className="hub-toolbar">
        <button className="link" onClick={() => go({ page: 'home' })}>
          <ArrowLeft size={15} />
          {automation?.throne ? '三游戏总览' : '双游戏总览'}
        </button>
        <button className="button" onClick={() => go({ page: 'automation-settings' })}>
          <Settings2 size={15} />
          挂机设置
        </button>
      </div>
      <section className="panel hub-main" aria-label={gameNames[game] + '运行与控制'}>
        <GameBanner game={game} />
        <div className="hub-control-body">
          <div className="hub-game-status">
            <span className={'status ' + target.tone}>
              <span className="dot" />
              {target.title}
            </span>
            <div>
              <h2>
                <MapPin size={16} />
                {currentMap || '等待关卡识别'}
              </h2>
              <p>
                {state?.phase || oldState?.phase || '等待运行状态'}
                {invalidRecord ? ' · 上次记录' : ''}
              </p>
            </div>
          </div>
          <div className="hub-action-group">
            <label className="mode-select">
              <span>挂机模式</span>
              <select
                value={mode}
                disabled={!prefsAvailable || data.readonly || chestJobActive}
                onChange={(event) => choose(event.target.value as Mode)}
              >
                {(isTBH ? (['plague20', 'torment39'] as const) : (['gray4', 'rift50'] as const)).map(
                  (value) => (
                    <option key={value} value={value}>
                      {modeNames[value]}
                    </option>
                  ),
                )}
              </select>
            </label>
            <div className="control-actions">
              {state?.enabled && !state.paused && modeChanged && (
                <button
                  className="button"
                  disabled={!canControl}
                  onClick={() => ask(('pause-' + game) as Command)}
                >
                  <Pause size={15} />
                  暂停
                </button>
              )}
              {state?.enabled && (
                <button
                  className="button"
                  disabled={!canControl}
                  onClick={() => ask(('stop-' + game) as Command)}
                >
                  <Power size={15} />
                  停止
                </button>
              )}
              <button
                className="primary"
                disabled={!canControl || (saveMode && (!prefsAvailable || chestJobActive))}
                onClick={() => ask(command, saveMode ? { [modeKey]: mode } : undefined)}
              >
                {command.startsWith('pause') ? <Pause size={14} /> : <Play size={14} />}
                {modeChanged
                  ? state?.paused
                    ? '切换并继续'
                    : '切换模式'
                  : action === 'start'
                    ? '启动'
                    : action === 'pause'
                      ? '暂停'
                      : '继续'}
              </button>
            </div>
          </div>
        </div>
        {state?.detail && <p className="hub-detail">{state.detail}</p>}
        <dl className="hub-live-stats">
          <Stat label={isTBH ? '下次开箱' : '下次拾取'} icon={<Clock3 size={16} />}>
            <Countdown state={state} />
          </Stat>
          <Stat label="背包占用" icon={<Package size={16} />}>
            {used == null ? '待识别' : fmt(used) + ' / ' + fmt(capacity)}
            {actualFree != null && <small>剩 {actualFree} 格</small>}
          </Stat>
          <Stat
            label={isTBH ? '污染度' : '炼狱头骨'}
            icon={isTBH ? <FlaskConical size={16} /> : <Layers size={16} />}
          >
            {resource == null ? '待识别' : fmt(resource)}
          </Stat>
          <Stat label={isTBH ? '可见宝箱' : '当前波次'} icon={<Box size={16} />}>
            {isTBH ? chestLabel : (state?.wave ?? '待识别')}
          </Stat>
        </dl>
      </section>
      <section className="panel hub-chests" aria-labelledby="game-feature-title">
        <div className="hub-section-title">
          <h2 id="game-feature-title">
            {isTBH ? <FlaskConical size={17} /> : <Box size={17} />}
            {featureTitle}
          </h2>
          <button className="button" onClick={() => go({ page: 'automation-settings' })}>
            前往挂机设置
          </button>
        </div>
        <p>
          <strong>
            {typeof featureEnabled === 'boolean' ? (featureEnabled ? '已开启' : '已关闭') : '当前设置状态不可用'}
          </strong>
          {isTBH
            ? typeof featureEnabled === 'boolean' && ` · ${tbhStorageDetail(settings.tbh_free, featureEnabled)}`
            : ` · ${deskrawlAutoChestDetail}`}
        </p>
      </section>
      {!isTBH && automation && (
        <WarehouseChests
          state={state}
          canControl={canControl}
          grayMode={mode === 'gray4' && savedMode === 'gray4'}
          ask={ask}
        />
      )}
      <section className="panel hub-metrics" aria-label="筛选时段内的统计">
        <dl className="hub-live-stats">
          <Stat label="通关次数" icon={<Trophy size={16} />}>
            <NumberText value={clearRows.length} />
          </Stat>
          <Stat label="平均用时" icon={<TimerReset size={16} />}>
            {elapsed(mean(clearRows))}
          </Stat>
          <Stat label={isTBH && !loot ? '获得提示' : '已记录收获'} icon={<ArrowDownToLine size={16} />}>
            <NumberText value={gains} />
          </Stat>
          <Stat
            label={isTBH ? '腐蚀物品' : '出售金币'}
            icon={isTBH ? <FlaskConical size={16} /> : <Wallet size={16} />}
          >
            <NumberText
              value={isTBH ? sum(corrosion.map((row) => row.count)) : sum(data.sales.map((row) => row.gold))}
            />
            {isTBH && corrosion.length > 0 && (
              <small>
                {corrosion.length} 批 · 污染度 {confirmedGain == null ? '待核' : '+' + fmt(confirmedGain)}
              </small>
            )}
          </Stat>
        </dl>
      </section>
      <div className="hub-bottom">
        {loot && <LootRecent rows={loot} game={game} go={go} />}
        <EventsSummary data={data} game={game} go={go} />
        <section className="panel hub-links">
          <h2>统计与记录</h2>
          {isTBH ? (
            <button onClick={() => go({ page: 'tbh' })}>
              <Activity size={17} />
              <span>战斗与获得日志</span>
              <ChevronRight size={15} />
            </button>
          ) : (
            <>
              <button onClick={() => go({ page: 'runs' })}>
                <Swords size={17} />
                <span>实战记录</span>
                <ChevronRight size={15} />
              </button>
              <button onClick={() => go({ page: 'items' })}>
                <Package size={17} />
                <span>物品账本</span>
                <ChevronRight size={15} />
              </button>
              <button onClick={() => go({ page: 'sales' })}>
                <Wallet size={17} />
                <span>出售管理</span>
                <ChevronRight size={15} />
              </button>
              <button onClick={() => go({ page: 'trips' })}>
                <Archive size={17} />
                <span>回城汇总</span>
                <ChevronRight size={15} />
              </button>
            </>
          )}
        </section>
      </div>
    </div>
  )
}
