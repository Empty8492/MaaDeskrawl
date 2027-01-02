import { useEffect, useState, type ReactNode } from 'react'
import {
  Archive,
  ArrowLeft,
  ArrowRight,
  Coins,
  Egg,
  Eye,
  KeyRound,
  MapPin,
  Package,
  Pause,
  Play,
  Power,
  Settings2,
  Shield,
  Swords,
  Timer,
  Trophy,
} from 'lucide-react'
import { Countdown, GameBanner, type AskControl } from './Automation'
import { ThroneRecords } from './ThroneRecords'
import {
  automationDefaults,
  bridge,
  fmt,
  moment,
  throneActivity,
  throneBag,
  throneDue,
  throneDuration,
  throneModes,
  throneReading,
  type Data,
  type ThroneBook,
  type ThroneMode,
} from './model'
import { Empty, type Go } from './parts'
import './throne.css'

function Reading({ label, icon, children }: { label: string; icon: ReactNode; children: ReactNode }) {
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

function slots(used?: number, capacity?: number) {
  return used != null && capacity != null && used >= 0 && capacity > 0 && used <= capacity
    ? `${fmt(used)} / ${fmt(capacity)}`
    : '待识别'
}

function switchReading(value?: boolean) {
  return value == null ? '待识别' : value ? '已开启' : '已关闭'
}

export default function ThroneHub({
  data,
  records,
  go,
  ask,
}: {
  data: Data
  records?: ThroneBook
  go: Go
  ask: AskControl
}) {
  const state = data.automation?.throne
  const book = state?.book
  const settings = { ...automationDefaults, ...data.automation?.settings }
  const status = throneActivity(state)
  const [choice, choose] = useState<ThroneMode>()
  const mode = choice ?? settings.throne_mode
  const changed = mode !== settings.throne_mode
  useEffect(() => {
    if (!changed) choose(undefined)
  }, [changed])
  const canControl = !!state && !data.readonly
  const canSave = canControl && !!bridge()?.save_automation
  const action = !state?.enabled ? 'start' : state.paused ? 'resume' : changed ? 'start' : 'pause'
  const [primaryLabel, PrimaryIcon] =
    action === 'pause'
      ? ['暂停', Pause]
      : action === 'resume'
        ? [changed ? '切换并继续' : '继续', Play]
        : [state?.enabled ? '切换模式' : '启动', Play]
  const bag = throneBag(state)
  const last = book?.runs[0]
  const noFreshReading =
    !state?.enabled || state.paused || state.stale || state.frame_stale || !state.last_frame_at
  const latest = state?.last_result_at || book?.last_result_at || undefined
  const read = <Key extends Parameters<typeof throneReading>[1]>(key: Key) => throneReading(state, key)
  const currentMode = state?.mode ?? settings.throne_mode
  const forgeActive = settings.throne_forge && currentMode !== 'observe'
  const due = throneDue(state)
  const eggsAt = read('eggs_at') ?? book?.observations?.eggs?.when
  const heroes = read('heroes')
  const combat = read('combat')
  const advice = read('advice')
  const stall = book?.stall
  const report =
    last &&
    [last.level, last.kind, last.seconds != null && throneDuration(last.seconds), last.baseline && '连接前记录']
      .filter(Boolean)
      .join(' · ')
  const rows: [string, string | undefined][] = [
    ['最高通关', book?.best_clear ?? undefined],
    ['最高到达', book?.best_seen ?? undefined],
    ['最近一场', report],
    ['最近战报采集', latest && moment(latest)],
  ]
  return (
    <div className="game-hub throne-hub">
      <div className="hub-toolbar">
        <button className="link" onClick={() => go({ page: 'home' })}>
          <ArrowLeft size={15} />
          三游戏总览
        </button>
        <button className="button" onClick={() => go({ page: 'automation-settings' })}>
          <Settings2 size={15} />
          挂机设置
        </button>
      </div>
      <section className="panel hub-main" aria-label="挂机王座运行与控制">
        <GameBanner game="throne" />
        <div className="hub-control-body">
          <div className="hub-game-status">
            <span className={'status ' + status.tone}>
              <span className="dot" />
              {status.title}
            </span>
            <div>
              <h2>
                <MapPin size={16} />
                {state?.level || '等待关卡识别'}
              </h2>
              <p>
                {state?.phase || throneModes[currentMode]}
                {state?.level && noFreshReading ? ' · 最近读数' : ''}
              </p>
              {state?.enabled && (
                <p>{currentMode === 'observe' ? '只看战况 · 全程只读' : throneModes[currentMode]}</p>
              )}
            </div>
          </div>
          <div className="hub-action-group">
            <label className="mode-select">
              <span>挂机模式</span>
              <select
                value={mode}
                disabled={!canSave}
                onChange={(event) => choose(event.target.value as ThroneMode)}
              >
                {(Object.keys(throneModes) as ThroneMode[]).map((key) => (
                  <option key={key} value={key}>
                    {throneModes[key]}
                  </option>
                ))}
              </select>
            </label>
            <div className="control-actions">
              {changed && state?.enabled && !state.paused && (
                <button className="button" disabled={!canControl} onClick={() => ask('pause-throne')}>
                  <Pause size={15} />
                  暂停
                </button>
              )}
              {state?.enabled && (
                <button className="button" disabled={!canControl} onClick={() => ask('stop-throne')}>
                  <Power size={15} />
                  停止
                </button>
              )}
              <button
                className="primary"
                disabled={!canControl || (changed && !canSave)}
                onClick={() => ask(`${action}-throne`, changed ? { throne_mode: mode } : undefined)}
              >
                <PrimaryIcon size={14} />
                {primaryLabel}
              </button>
            </div>
          </div>
        </div>
        {state?.detail && <p className="hub-detail">{state.detail}</p>}
        <dl className="hub-live-stats throne-live-stats">
          <Reading label="装备背包" icon={<Package size={16} />}>
            {slots(bag?.used, bag?.capacity)}
            {bag && <small title={bag.when ? '记录于 ' + moment(bag.when) : undefined}>剩 {bag.free} 格</small>}
          </Reading>
          <Reading label="金币余额" icon={<Coins size={16} />}>
            {fmt(read('gold'))}
          </Reading>
          <Reading label="首领钥匙" icon={<KeyRound size={16} />}>
            {fmt(read('keys'))}
          </Reading>
          <Reading label="最后观测" icon={<Eye size={16} />}>
            {state?.last_frame_at ? (
              <time dateTime={state.last_frame_at} title={moment(state.last_frame_at)}>
                {moment(state.last_frame_at, !noFreshReading)}
              </time>
            ) : (
              '待识别'
            )}
          </Reading>
        </dl>
      </section>
      {bag && bag.free <= settings.throne_free && (
        <p className="warning" role="status">
          {noFreshReading || bag.when ? '最近读到装备背包' : '装备背包'}剩余 {bag.free} 格。
          {forgeActive && state?.enabled && !state.paused && !state.hold && '空闲时核验低品质装备合成。'}
        </p>
      )}
      <div className="throne-panels">
        <section className="panel throne-section">
          <h2>
            <Trophy size={18} />
            主线进度
          </h2>
          <dl className="throne-readings">
            {rows.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value || '待识别'}</dd>
              </div>
            ))}
          </dl>
        </section>
        <section className="panel throne-section">
          <h2>
            <Egg size={18} />
            日常托管
          </h2>
          <dl className="throne-readings">
            <div>
              <dt>育蛋棚</dt>
              <dd>
                {read('eggs') || '待识别'}
                {eggsAt && <small title={moment(eggsAt)}> · {moment(eggsAt, true)}</small>}
              </dd>
            </div>
            <div>
              <dt>跟班携带</dt>
              <dd>{slots(read('follower'), read('follower_capacity'))}</dd>
            </div>
            <div>
              <dt>上次核账</dt>
              <dd>{read('last_audit_at') ? moment(read('last_audit_at')) : '待识别'}</dd>
            </div>
            <div>
              <dt>低品质装备自动合成</dt>
              <dd>{settings.throne_forge && !forgeActive ? '待切换托管模式' : switchReading(forgeActive)}</dd>
            </div>
            <div>
              <dt>{due ? state?.next_kind : '待办'}</dt>
              <dd>
                {due ? (
                  <Countdown state={state} />
                ) : book?.pending ? (
                  `待核对 · ${book.pending.operation}`
                ) : (
                  '暂无'
                )}
              </dd>
            </div>
          </dl>
        </section>
        <section className="panel throne-section">
          <h2>
            <Archive size={18} />
            收取与仓储
          </h2>
          <dl className="throne-readings">
            <div>
              <dt>材料背包</dt>
              <dd>{slots(read('material_used'), read('material_capacity'))}</dd>
            </div>
            <div>
              <dt>仓页占用</dt>
              <dd>{slots(read('bank_used'), read('bank_capacity'))}</dd>
            </div>
            <div>
              <dt>原生自动收取</dt>
              <dd>{switchReading(read('auto_collect'))}</dd>
            </div>
            <div>
              <dt>每关结束收取</dt>
              <dd>{switchReading(read('each_stage'))}</dd>
            </div>
            <div>
              <dt>保护可交易装备</dt>
              <dd>{switchReading(read('protect_trade'))}</dd>
            </div>
            <div>
              <dt>管家累计收取</dt>
              <dd>{fmt(read('collected_total'))}</dd>
            </div>
          </dl>
        </section>
        <section className="panel throne-section">
          <h2>
            <Shield size={18} />
            英雄养成与开荒
          </h2>
          {heroes?.length ? (
            <ul className="throne-list">
              {heroes.map((hero, i) => (
                <li key={i}>{hero}</li>
              ))}
            </ul>
          ) : (
            <Empty>等待英雄面板的可见记录</Empty>
          )}
          {stall && (
            <>
              <p className="throne-note warning">
                反复退关 · {stall.level} 连续挑战失败 {stall.count} 次
              </p>
              {!!stall.recent?.length && (
                <ul className="throne-list">
                  {stall.recent.map((run, index) => (
                    <li key={index}>
                      {[run.time, throneDuration(run.seconds), run.first_death?.hero, run.first_death?.skill]
                        .filter(Boolean)
                        .join(' · ')}
                    </li>
                  ))}
                </ul>
              )}
              {!advice && (
                <p className="throne-note">
                  {stall.first_death?.hero
                    ? `优先复核${stall.first_death.hero}的站位和现有装备。`
                    : '优先复核队伍站位和现有装备。'}
                  调整后用同关战报对照。
                </p>
              )}
            </>
          )}
          {advice && <p className="throne-note">{advice}</p>}
        </section>
        <section className="panel throne-section">
          <h2>
            <Swords size={18} />
            队伍战况
          </h2>
          {combat?.length ? (
            <ul className="throne-list">
              {combat.map((row, i) => (
                <li key={i}>{row}</li>
              ))}
            </ul>
          ) : (
            <Empty>等待战斗面板的输出、承伤或治疗记录</Empty>
          )}
          {last?.first_death?.hero && (
            <p className="throne-note">
              首个阵亡　{last.first_death.hero}
              {last.first_death.skill ? ` · ${last.first_death.skill}` : ''}
              {last.first_death.damage != null ? ` · ${fmt(last.first_death.damage)}` : ''}
            </p>
          )}
        </section>
      </div>
      <ThroneRecords book={records} />
      <section className="panel throne-section">
        <h2>
          <Timer size={18} />
          执行日志
        </h2>
        <button
          className="link throne-more"
          onClick={() => go({ page: 'automation', automationGame: 'throne' })}
        >
          查看挂机王座执行记录 <ArrowRight size={14} />
        </button>
      </section>
    </div>
  )
}
