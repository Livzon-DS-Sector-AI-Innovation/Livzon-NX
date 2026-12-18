export const feishuLabels = { wiki: '知识库', sheets: '电子表格', base: '多维表格' } as const

export function parseProductionLink(input: string) {
  try {
    const url = new URL(input.trim())
    if (url.protocol !== 'https:' || url.username || url.password || url.port ||
        !/^[a-z0-9][a-z0-9-]*\.feishu\.cn$/.test(url.hostname)) return null
    const match = url.pathname.match(/^\/(wiki|base|sheets)\/([A-Za-z0-9_-]{1,128})\/*$/)
    if (!match) return null
    const type = match[1] as keyof typeof feishuLabels
    const sheets = url.searchParams.getAll('sheet')
    const tables = url.searchParams.getAll('table')
    if (sheets.length + tables.length > 1 || (type === 'sheets' && tables.length) || (type === 'base' && sheets.length)) return null
    const sheetId = sheets[0] || tables[0] || ''
    if (sheetId && !/^[A-Za-z0-9_-]{1,128}$/.test(sheetId)) return null
    return { type, label: feishuLabels[type], token: type === 'wiki' ? '' : match[2], sheetId, url: input.trim() }
  } catch {
    return null
  }
}

export const linkPlaceholder = '粘贴飞书表格链接，支持知识库、电子表格和多维表格'
export const invalidLink = '请粘贴有效的飞书知识库、电子表格或多维表格链接'
