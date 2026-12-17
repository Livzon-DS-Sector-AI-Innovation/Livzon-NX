/** 页面停留时向本地库重取的间隔。后台实时同步是 5 分钟一次，页面取快一点，同步落库后很快能看见。 */
export const MONITORING_REFRESH_MS = 60_000

export interface MonitoringFactorColumn {
  code: string
  name: string
  unit: string
}

const EMPHASIS_CODES = new Set([
  'a00000', 'a19001', 'a21002', 'a21003', 'a21026', 'a34013',
  'a24087', 'a24088', 'a05002',
  'ZSa21002', 'ZSa21026', 'ZSa34013',
  'w00000', 'w01001', 'w01018', 'w21003',
])

export interface FactorGroup {
  title: string
  emphasis: boolean
  columns: MonitoringFactorColumn[]
}

export function factorGroups(columns: MonitoringFactorColumn[]): FactorGroup[] {
  const emphasis = columns.filter((column) => EMPHASIS_CODES.has(column.code))
  const rest = columns.filter((column) => !EMPHASIS_CODES.has(column.code))
  const water = columns.some((column) => column.code.startsWith('w'))
  const groups: FactorGroup[] = []
  if (emphasis.length) {
    groups.push({ title: water ? '水质指标' : '排放指标', emphasis: true, columns: emphasis })
  }
  if (rest.length) {
    groups.push({ title: emphasis.length ? '工况参数' : '监测指标', emphasis: false, columns: rest })
  }
  return groups
}

export interface DischargeStandard {
  text: string
  detail?: string
}

/**
 * 各排口已确认的排放限值。
 * 污水按日排放 7500 m³ 折成小时流量。
 * 热动站烟气执行 GB 13271，限值只对照基准氧含量 9% 的折算浓度。
 * RTO 非甲烷总烃小于 60。工况参数和仪器量程不是排放标准。
 */
export const DISCHARGE_STANDARDS: Record<string, DischargeStandard> = {
  w00000: { text: '≤312.5', detail: '日排放 7500 m³' },
  w21003: { text: '≤25' },
  w01018: { text: '≤200' },
  w01001: { text: '6～9' },
  ZSa21002: { text: '≤200', detail: '基准氧含量 9%' },
  ZSa21026: { text: '≤200', detail: '基准氧含量 9%' },
  ZSa34013: { text: '≤30', detail: '基准氧含量 9%' },
  a24088: { text: '≤60' },
}

export function dischargeStandard(code: string): DischargeStandard | undefined {
  return DISCHARGE_STANDARDS[code]
}

export function flagTone(label: string): 'ok' | 'warn' | 'bad' | 'muted' {
  if (label === '正常') return 'ok'
  if (label === '校准' || label === '维护') return 'warn'
  if (label === '故障' || label === '停运' || label === '超限') return 'bad'
  return 'muted'
}
