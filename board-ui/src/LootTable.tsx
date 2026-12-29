import { fmt, gameNames, moment, type LootRow } from './model'
import { lootCount, lootName, lootNeedsReview, lootQuality, type lootGroups } from './lootModel'
import { LootMarketPrice } from './LootDetail'
import { Empty, ItemIcon } from './parts'

export default function LootTable({
  visible,
  grouped,
  showExcluded,
  filtered,
  select,
}: {
  visible: { row: LootRow; group?: ReturnType<typeof lootGroups>[number] }[]
  grouped: boolean
  showExcluded: boolean
  filtered: boolean
  select: (id: string) => void
}) {
  return (
    <>
      {visible.length ? (
        <div className="table-scroll loot-table-scroll">
          <table
            className="loot-table"
            aria-label={showExcluded ? '排除项记录' : grouped ? '按物品汇总的收获' : '收获流水'}
          >
            <thead>
              <tr>
                <th scope="col">物品 / 品级</th>
                <th scope="col">{showExcluded ? '排除原因' : 'Steam 价格'}</th>
                <th scope="col">{grouped ? '记录总量' : '本次增量'}</th>
                <th scope="col">{grouped ? '最近入包' : '入包时间'}</th>
              </tr>
            </thead>
            <tbody>
              {visible.map(({ row, group }) => (
                <tr key={group?.key || row.id}>
                  <td>
                    <button
                      className="loot-item-link"
                      onClick={() => select(row.id)}
                      title={grouped ? '查看最近一次收获详情' : '查看收获详情'}
                    >
                      <ItemIcon
                        name={row.name}
                        color={row.color}
                        iconKey={row.game === 'tbh' ? 'tbh:' + row.name + ':' + row.quality : undefined}
                      />
                      <span>
                        <strong>{lootName(row)}</strong>
                        <small>
                          <span className="loot-grade" data-game={row.game} data-grade={lootQuality(row)}>
                            {lootQuality(row)}
                          </span>
                          {' · '}
                          {row.kind || '种类待核'}
                        </small>
                      </span>
                    </button>
                  </td>
                  <td>
                    {showExcluded ? (
                      <span className="loot-subtle">{row.exclusion_reason || '不参与收获统计'}</span>
                    ) : (
                      <LootMarketPrice row={row} />
                    )}
                  </td>
                  <td>
                    <span className="loot-amount">
                      {group ? (group.quantityKnown ? fmt(group.quantity) : '待核') : lootCount(row)}
                    </span>
                    <span className="loot-row-tags">
                      {group ? (
                        <>
                          {group.stacked > 0 && <span className="loot-tag">堆叠 {fmt(group.stacked)}</span>}
                          {group.pending > 0 && (
                            <span className="loot-review">待核 {fmt(group.pending)} 条</span>
                          )}
                        </>
                      ) : (
                        <>
                          {row.stacked && <span className="loot-tag">叠入原格</span>}
                          {lootNeedsReview(row) && <span className="loot-review">待核实</span>}
                        </>
                      )}
                    </span>
                  </td>
                  <td>
                    <time dateTime={row.when}>{moment(row.when)}</time>
                    <small className="loot-location">
                      {gameNames[row.game]}
                      {row.map && ' · ' + row.map}
                    </small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>
          {showExcluded
            ? '没有符合条件的排除项'
            : filtered
              ? '没有符合筛选条件的收获'
              : '这个时段还没有收获记录'}
        </Empty>
      )}
    </>
  )
}
