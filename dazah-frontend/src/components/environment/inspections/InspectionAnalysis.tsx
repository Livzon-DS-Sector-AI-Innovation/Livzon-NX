'use client'

export interface InspectionHit {
  date: string
  position: string
  condition: string
  rule_text: string
  text: string
}

export function InspectionAnalysis({
  hits,
  explaining,
}: {
  hits: InspectionHit[]
  explaining: boolean
}) {
  return (
    <section className="mt-4 rounded-lg border border-[var(--color-border)] p-3">
      <h2 className="mb-2 text-base font-semibold text-[var(--color-ink)]">异常分析</h2>
      {hits.length === 0 ? (
        <p className="text-sm text-[var(--color-text-secondary)]">近期没有标出的异常</p>
      ) : (
        <ul className="space-y-2">
          {hits.map((hit) => (
            <li key={`${hit.date}-${hit.position}-${hit.condition}`} className="text-sm text-[var(--color-ink)]">
              <span className="mr-2 text-[var(--color-text-secondary)]">{hit.date}</span>
              {hit.text || hit.rule_text}
            </li>
          ))}
        </ul>
      )}
      {explaining ? <p className="mt-2 text-sm text-[var(--color-text-secondary)]">正在生成说明</p> : null}
    </section>
  )
}
