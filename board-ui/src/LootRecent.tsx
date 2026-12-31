import { ChevronRight, PackageOpen } from 'lucide-react'
import { gameNames, type Game, type LootRow } from './model'
import { includedLoot, lootCount, lootName, lootQuality } from './lootModel'
import { LootMarketPrice } from './LootDetail'
import { Empty, ItemIcon, Jump, type Go } from './parts'

export default function LootRecent({ rows, go, game }: { rows: LootRow[]; go: Go; game?: Game }) {
  const recent = rows.filter(includedLoot).slice(0, game ? 4 : 5)
  return (
    <section className="panel loot-preview">
      <div className="between">
        <h2>
          <PackageOpen size={18} aria-hidden="true" />
          最近收获
        </h2>
        <Jump label="收获明细" onClick={() => go({ page: 'loot', game })} />
      </div>
      {recent.length ? (
        <ul className="loot-recent-list">
          {recent.map((row) => (
            <li key={row.id}>
              <button onClick={() => go({ page: 'loot', game: row.game, term: row.name })}>
                <ItemIcon
                  name={row.name}
                  color={row.color}
                  iconKey={row.game === 'tbh' ? 'tbh:' + row.name + ':' + row.quality : undefined}
                />
                <span className="loot-recent-name">
                  <strong>{lootName(row)}</strong>
                  <small>
                    {!game && gameNames[row.game] + ' · '}
                    <span className="loot-grade" data-game={row.game} data-grade={lootQuality(row)}>
                      {lootQuality(row)}
                    </span>
                    {row.stacked && ' · 堆叠'}
                  </small>
                </span>
                <LootMarketPrice row={row} compact />
                <span className={row.count == null ? 'loot-review' : 'loot-amount'}>{lootCount(row)}</span>
                <ChevronRight size={15} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>这个时段还没有收获记录</Empty>
      )}
    </section>
  )
}
