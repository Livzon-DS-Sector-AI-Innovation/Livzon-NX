type ProcessValue = string | number | null | undefined

export type MvProcessGroup = { title: string; fields: Record<string, string> }

function readPoint(value: ProcessValue) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  const text = value?.normalize('NFKC').trim() ?? ''
  if (!/^[+-]?(?:(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?%?$/i.test(text)) return null
  const number = Number(text.replaceAll(',', '').replace(/%$/, ''))
  return Number.isFinite(number) ? number : null
}

function measurementLabel(label: string) {
  const [group, time] = label.split(' · ')
  if (group === '开始补甘油') return time === '补甘油量L' ? group : null
  if (group === '开始补糖') return time === '补糖量L' ? group : null
  if (/^出罐(?!周期)/.test(group)) return '出罐'
  const sampleTime = time ?? group
  if (/^(?:消后|接后|\d+(?:\.\d+)?\s*(?:h|hr))$/i.test(sampleTime)) {
    return sampleTime.replace(/hr$/i, 'h')
  }
  return null
}

export function mvProcessSeries(groups: readonly MvProcessGroup[], values: Record<string, ProcessValue>) {
  return groups.map(group => {
    const points = Object.entries(group.fields).flatMap(([column, heading]) => {
      const label = measurementLabel(heading)
      if (!label) return []
      const value = values[column]
      return [{ label, value: readPoint(value), raw: value }]
    })
    const valid = points.filter(point => point.value != null)
    return {
      title: group.title,
      points,
      hasValues: valid.length > 0,
      percentages: valid.length > 0 && valid.every(point => String(point.raw).trim().endsWith('%')),
    }
  })
}
