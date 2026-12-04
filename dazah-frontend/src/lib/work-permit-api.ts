/**
 * 8 大作业票（妙搭镜像）与特种作业证件的页面键 / URL 组装。
 * 独立于 "use server" 的 actions（Server Action 文件只能导出 async 函数）。
 */

export const WORK_PERMITS_PAGE_KEY = 'safety:ops-safety:work-permits'
export const WORK_CERTIFICATES_PAGE_KEY = 'safety:ops-safety:work-certificates'
export const GUARDIAN_ROSTER_PAGE_KEY = 'safety:ops-safety:guardian-roster'

export function certificateFileContentUrl(
  certificateId: string,
  fileId: string
): string {
  return `/api/v1/safety/work-certificates/${certificateId}/files/${fileId}/content`
}

export function certificateFilePreviewUrl(
  certificateId: string,
  fileId: string
): string {
  return `/api/v1/safety/work-certificates/${certificateId}/files/${fileId}/preview`
}

/** 妙搭作业票系统发起入口（外链；票种选择页）。 */
export const PERMITS_NEW_URL =
  'https://j0eukrlohu.feishuapp.com/app/app_17jq1g6gkxz/permits/new'

/** 妙搭作业票 PDF 下载（本平台代理）。 */
export function workPermitPdfUrl(permitId: string): string {
  return `/api/v1/safety/work-permits/${permitId}/pdf`
}
