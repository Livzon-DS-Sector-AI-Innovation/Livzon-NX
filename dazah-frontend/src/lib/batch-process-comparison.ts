import { normalizeFa450Batch, type Fa450SourceRow, type Fa450Snapshot } from './fa450-source'
import { lvSheetTemplate, lvProcessSheets } from './lv-workbook-sheets'
import { mvProcessSeries } from './mv-process-series'
import { sourceRowUrl } from './mv-integrity'

export type ProcessStage = '种子罐' | '发酵罐'

export function batchProcessReadings(snapshot: Fa450Snapshot, rows: Fa450SourceRow[], metric: string, stage: ProcessStage, batch: string) {
  const sheet = lvProcessSheets.find(item => item.key === metric)
  const meta = snapshot.sheets?.find(item => item.section === metric)
  const key = normalizeFa450Batch(batch)
  const matching = rows.filter(row => row.section === metric && normalizeFa450Batch(row.batch) === key)
  if (!sheet || !meta || matching.length !== 1) {
    return {
      points: [], unit: '', explicitPercent: false, source: null,
      issue: matching.length > 1 ? '有多条原表记录，请先核对' : '暂无实测记录',
    }
  }
  const row = matching[0]
  const template = lvSheetTemplate(sheet, meta)
  const series = mvProcessSeries(template.groups, row.values).find(item => item.title === stage)
  const points = (series?.points ?? []).flatMap(point => {
    const match = point.label.match(/^(\d+(?:\.\d+)?)\s*h$/i)
    const hour = point.label === '接后' ? 0 : match ? Number(match[1]) : null
    return hour == null ? [] : [{ hour, value: point.value, raw: point.raw }]
  }).sort((a, b) => a.hour - b.hour)
  const duplicate = new Set(points.map(point => point.hour)).size !== points.length
  const labels = Object.values(template.groups.find(group => group.title === stage)?.fields ?? {})
  const measured = points.filter(point => point.value != null)
  const numPercent = measured.filter(point => String(point.raw).normalize('NFKC').trim().endsWith('%')).length
  const mixed = numPercent > 0 && numPercent !== measured.length
  const unit = numPercent > 0 || labels.some(label => /%|百分比/.test(label)) ? '%' : ''
  const issue = mixed ? '原表混用了百分号和值，请先核对单位'
    : duplicate ? '原表培养时长有重复，请先核对'
    : points.some(point => point.value != null) ? '' : '暂无可按培养时长对齐的读数'
  return { points: duplicate || mixed ? [] : points, unit, explicitPercent: numPercent > 0, source: sourceRowUrl(snapshot, row), issue }
}
