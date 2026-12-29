import { useState, type FormEvent } from 'react'
import { Bell, Clock3, Gamepad2 } from 'lucide-react'
import { toast } from 'sonner'
import { automationDefaults, bridge, type AutomationSettings, type Data } from './model'

type NumberKey = 'deskrawl_minutes' | 'tbh_minutes' | 'tbh_free' | 'idle_seconds'
type ToggleKey = 'immediate' | 'restore' | 'notify'

export default function AutomationSettingsPage({ data, onSaved }: { data: Data; onSaved: () => void }) {
  const initial = { ...automationDefaults, ...data.automation?.settings }
  const [changes, setChanges] = useState<Partial<AutomationSettings>>({})
  const [busy, setBusy] = useState(false)
  const settings = { ...initial, ...changes }
  const ready = !!data.automation && !!bridge()?.save_automation
  const modified = Object.keys(changes).length > 0
  const disabled = busy || data.readonly || !ready
  function update<K extends keyof AutomationSettings>(key: K, value: AutomationSettings[K]) {
    setChanges((current) => ({ ...current, [key]: value }))
  }
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (disabled || !modified) return
    setBusy(true)
    try {
      const result = await bridge()?.save_automation?.(changes)
      if (!result?.ok) return toast.error(result?.message || '无法保存挂机设置')
      toast.success(result.message || '挂机设置已保存')
      setChanges({})
      onSaved()
    } catch {
      toast.error('无法保存挂机设置')
    } finally {
      setBusy(false)
    }
  }
  const number = (key: NumberKey, label: string, unit: string, minimum: number, maximum: number) => (
    <label className="automation-option">
      <span>{label}</span>
      <span className="number-setting">
        <input
          aria-label={label}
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
  const toggle = (key: ToggleKey, label: string, detail: string) => (
    <div className="automation-option">
      <div>
        <span>{label}</span>
        <small>{detail}</small>
      </div>
      <button
        type="button"
        className="switch"
        role="switch"
        aria-label={label}
        aria-checked={settings[key]}
        disabled={disabled}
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
          当前未连接双挂控制接口。下方显示默认设置。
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
          {number('tbh_minutes', 'TBH 开箱间隔', '分钟', 1, 1440)}
          {number('tbh_free', 'TBH 整理阈值（剩余空格）', '格', 1, 105)}
          {toggle('immediate', '启动立即拾取', '开启助手时先收一次，再按设定间隔运行。')}
        </section>
        <section className="panel automation-group">
          <div className="automation-group-title">
            <Gamepad2 size={20} />
            <div>
              <h2>前台窗口</h2>
              <p>两款游戏轮流使用键鼠。检测到人工操作立即让出。</p>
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
        <p>{data.readonly ? '只读窗口' : '拾取间隔保存后生效。'}</p>
        <div className="control-actions">
          <button
            className="button"
            type="button"
            disabled={disabled || !modified}
            onClick={() => setChanges({})}
          >
            放弃更改
          </button>
          <button className="primary" type="submit" disabled={disabled || !modified}>
            {busy ? '正在保存…' : '保存设置'}
          </button>
        </div>
      </div>
    </form>
  )
}
