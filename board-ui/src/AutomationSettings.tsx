import { useState, type FormEvent } from 'react'
import { Bell, Clock3, Crown, Gamepad2 } from 'lucide-react'
import { toast } from 'sonner'
import {
  automationDefaults,
  bridge,
  deskrawlAutoChestDetail,
  tbhAutoCorrodeDetail,
  throneForgeDetail,
  throneModes,
  throneSkills,
  type AutomationSettings,
  type Data,
} from './model'

type NumberKey =
  | 'deskrawl_minutes'
  | 'tbh_minutes'
  | 'tbh_free'
  | 'idle_seconds'
  | 'throne_minutes'
  | 'throne_free'
  | 'throne_skill_once'
  | 'throne_skill_daily'
  | 'throne_gold_floor'
type ToggleKey =
  | 'deskrawl_auto_chests'
  | 'tbh_auto_corrode'
  | 'immediate'
  | 'restore'
  | 'notify'
  | 'throne_audit'
  | 'throne_eggs'
  | 'throne_collect'
  | 'throne_forge'
  | 'throne_skills'

export default function AutomationSettingsPage({
  data,
  onSaved,
}: {
  data: Data
  onSaved: () => Promise<void>
}) {
  const initial = { ...automationDefaults, ...data.automation?.settings }
  const [changes, setChanges] = useState<Partial<AutomationSettings>>({})
  const [busy, setBusy] = useState(false)
  const settings = { ...initial, ...changes }
  const ready = !!data.automation && !!bridge()?.save_automation
  const autoChestsAvailable = typeof data.automation?.settings.deskrawl_auto_chests === 'boolean'
  const autoCorrodeAvailable = typeof data.automation?.settings.tbh_auto_corrode === 'boolean'
  const patch = { ...changes }
  if (!autoChestsAvailable) delete patch.deskrawl_auto_chests
  if (!autoCorrodeAvailable) delete patch.tbh_auto_corrode
  const modified = Object.keys(changes).length > 0
  const savable = Object.keys(patch).length > 0
  const disabled = busy || data.readonly || !ready
  function update<K extends keyof AutomationSettings>(key: K, value: AutomationSettings[K]) {
    setChanges((current) => ({ ...current, [key]: value }))
  }
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (disabled || !savable) return
    setBusy(true)
    try {
      const result = await bridge()?.save_automation?.(patch)
      if (!result?.ok) return toast.error(result?.message || '无法保存挂机设置')
      toast.success(result.message || '挂机设置已保存')
      await onSaved()
      setChanges({})
    } catch {
      toast.error('无法保存挂机设置')
    } finally {
      setBusy(false)
    }
  }
  const number = (
    key: NumberKey,
    label: string,
    unit: string,
    minimum: number,
    maximum?: number,
    detail?: string,
  ) => (
    <label className="automation-option">
      <span className="setting-label">
        <span>{label}</span>
        {detail && <small id={`${key}-description`}>{detail}</small>}
      </span>
      <span className="number-setting">
        <input
          aria-label={label}
          aria-describedby={detail ? `${key}-description` : undefined}
          type="number"
          value={Number.isNaN(settings[key]) ? '' : settings[key]}
          required
          min={minimum}
          max={maximum}
          step={1}
          onChange={(event) => update(key, event.target.valueAsNumber)}
        />
        <small>{unit}</small>
      </span>
    </label>
  )
  const toggle = (key: ToggleKey, label: string, detail: string, available = true) => (
    <div className="automation-option">
      <div>
        <span>{label}</span>
        <small id={`${key}-description`}>{detail}</small>
      </div>
      <button
        type="button"
        className="switch"
        role="switch"
        aria-label={label}
        aria-describedby={`${key}-description`}
        aria-checked={available && settings[key]}
        disabled={disabled || !available}
        onClick={() => update(key, !settings[key])}
      >
        <span />
      </button>
    </div>
  )
  return (
    <form className="automation-form" onSubmit={save}>
      {!ready && (
        <p className="warning" role="status">
          当前未连接挂机控制接口。下方显示默认设置。
        </p>
      )}
      <fieldset className="automation-fields" disabled={disabled}>
        <section className="panel automation-group">
          <div className="automation-group-title">
            <Clock3 size={20} />
            <div>
              <h2>拾取与整理</h2>
              <p>两款游戏分别计时，错过多个周期时只补收一次。</p>
            </div>
          </div>
          {number('deskrawl_minutes', '桌面破坏神拾取间隔', '分钟', 1, 1440)}
          {toggle(
            'deskrawl_auto_chests',
            '宝箱自动开启',
            autoChestsAvailable ? deskrawlAutoChestDetail : '桌面破坏神的开箱设置在当前控制接口不可用。',
            autoChestsAvailable,
          )}
          {number('tbh_minutes', 'TBH 开箱间隔', '分钟', 1, 1440)}
          {number('tbh_free', 'TBH 整理阈值（剩余空格）', '格', 1, 105, '背包剩余空格为此值或更少时触发整理。')}
          {toggle(
            'tbh_auto_corrode',
            '自动腐蚀',
            autoCorrodeAvailable ? tbhAutoCorrodeDetail : 'TBH 的自动腐蚀设置在当前控制接口不可用。',
            autoCorrodeAvailable,
          )}
          {toggle('immediate', '启动立即拾取', '开启助手时先收一次，再按设定间隔运行。')}
        </section>
        <section className="panel automation-group">
          <div className="automation-group-title">
            <Gamepad2 size={20} />
            <div>
              <h2>前台窗口</h2>
              <p>挂机任务轮流使用键鼠。检测到人工操作立即让出。</p>
            </div>
          </div>
          <label className="automation-option">
            <span>自动切窗模式</span>
            <select
              value={settings.focus}
              onChange={(event) => update('focus', event.target.value as AutomationSettings['focus'])}
            >
              <option value="global">全局空闲切换</option>
              <option value="games">仅游戏间切换</option>
            </select>
          </label>
          {number('idle_seconds', '自动切窗前连续空闲时间', '秒', 0, 3600)}
          {toggle('restore', '处理后恢复原窗口', '本次任务完成且没有人工操作时恢复。')}
        </section>
        {data.automation?.throne && (
          <section className="panel automation-group throne-settings">
            <div className="automation-group-title">
              <Crown size={20} />
              <div>
                <h2>挂机王座</h2>
                <p>只看战况时全程只读。托管和开荒模式仅在对应开关开启且画面通过核验时申请切窗。</p>
              </div>
            </div>
            <div className="throne-setting-grid">
              <div>
                <label className="automation-option">
                  <span>挂机王座模式</span>
                  <select
                    value={settings.throne_mode}
                    onChange={(event) =>
                      update('throne_mode', event.target.value as AutomationSettings['throne_mode'])
                    }
                  >
                    {Object.entries(throneModes).map(([key, name]) => (
                      <option key={key} value={key}>
                        {name}
                      </option>
                    ))}
                  </select>
                </label>
                {number(
                  'throne_free',
                  '背包余量阈值',
                  '格',
                  0,
                  200,
                  '装备背包剩余格数达到此值或更少时提醒，启用后的合成也按此值触发。',
                )}
                {toggle(
                  'throne_forge',
                  '低品质装备自动合成',
                  '适用于「托管日常」和「辅助开荒」。' + throneForgeDetail,
                )}
                {number('throne_minutes', '核账间隔', '分钟', 1, 1440)}
              </div>
              <div>
                {toggle('throne_audit', '定期核账', '空闲时打开统计或背包，核对战报和物品。')}
                {toggle('throne_eggs', '自动破壳与补窝', '核对成熟蛋、收录结果和剩余空窝。')}
                {toggle(
                  'throne_collect',
                  '补收遗留物品',
                  '原生收取完成后，确认跟班仍有待收物品且背包有空位才补收。',
                )}
              </div>
            </div>
            <details className="throne-budget" open={settings.throne_skills || undefined}>
              <summary>辅助开荒与技能预算</summary>
              {toggle(
                'throne_skills',
                '按预算升级技能',
                '仅在「辅助开荒」模式下，按勾选的角色与技能逐级升级。',
              )}
              <div className="throne-budget-grid">
                {number('throne_skill_once', '单次支出上限', '金币', 0)}
                {number('throne_skill_daily', '每日支出上限', '金币', 0)}
                {number('throne_gold_floor', '金币保底', '金币', 0)}
              </div>
              <p>单次或每日上限为 0、技能清单为空或无法核验消耗时，暂停自动升级。</p>
              <fieldset className="throne-skill-choices">
                <legend>允许升级的技能</legend>
                {throneSkills.map((skill) => (
                  <label key={skill}>
                    <input
                      type="checkbox"
                      checked={settings.throne_skill_allow.includes(skill)}
                      onChange={(event) =>
                        update(
                          'throne_skill_allow',
                          event.target.checked
                            ? [...settings.throne_skill_allow, skill]
                            : settings.throne_skill_allow.filter((name) => name !== skill),
                        )
                      }
                    />
                    {skill.replace('/', ' · ')}
                  </label>
                ))}
              </fieldset>
            </details>
          </section>
        )}
        <section className="panel automation-group">
          <div className="automation-group-title">
            <Bell size={20} />
            <div>
              <h2>通知与异常</h2>
              <p>查看仓满、资源不足、焦点变化及操作回执。</p>
            </div>
          </div>
          {toggle('notify', '接收挂机通知', '整理完成或需要人工确认时提示。')}
          <div className="automation-option">
            <span>操作结果待核</span>
            <small>暂停对应游戏的自动输入并保留记录。</small>
          </div>
        </section>
      </fieldset>
      <div className="automation-save">
        <p>{data.readonly ? '只读窗口' : '改动保存后生效。'}</p>
        <div className="control-actions">
          <button
            className="button"
            type="button"
            disabled={disabled || !modified}
            onClick={() => setChanges({})}
          >
            放弃更改
          </button>
          <button className="primary" type="submit" disabled={disabled || !savable}>
            {busy ? '正在保存…' : '保存设置'}
          </button>
        </div>
      </div>
    </form>
  )
}
