/** Keep untrusted field values as literal text when opened in a spreadsheet. */
export function csvCell(value: unknown): string {
  const raw = String(value ?? '')
  const prefix = typeof value === 'string' && /^[\s\uFEFF]*[=+@-]/u.test(raw) ? "'" : ''
  return `"${prefix}${raw.replaceAll('"', '""')}"`
}
