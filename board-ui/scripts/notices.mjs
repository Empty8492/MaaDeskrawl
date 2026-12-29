import { readFileSync, writeFileSync, readdirSync, existsSync, statSync } from 'node:fs'
import { join } from 'node:path'
const output = 'dist/index.html'
if (statSync(output).size >= 2000000) throw new Error('看板超过 2 MB 离线资源预算')
const deps = JSON.parse(readFileSync('package-lock.json', 'utf8')).packages
const groups = new Map()
for (const [key, info] of Object.entries(deps)) {
  if (!key || info.dev || !existsSync(key)) continue
  const files = readdirSync(key).filter((name) => /^(?:licen[cs]e|notice|ofl)(?:$|[.-])/i.test(name))
  const name = key.split('node_modules/').pop()
  if (!files.length) throw new Error('找不到许可文本 ' + name)
  const notice = files.map((f) => readFileSync(join(key, f), 'utf8').trim()).join('\n\n')
  const group = groups.get(notice) ?? []
  group.push(name + ' ' + info.version + ' (' + info.license + ')')
  groups.set(notice, group)
}
const text = [...groups]
  .map(([license, deps]) => deps.join('\n') + '\n\n' + license)
  .join('\n\n' + '='.repeat(72) + '\n\n')
writeFileSync('THIRD_PARTY_NOTICES.txt', text + '\n')
