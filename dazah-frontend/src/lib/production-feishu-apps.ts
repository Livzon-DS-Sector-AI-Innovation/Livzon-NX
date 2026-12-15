const STORAGE_KEY = 'feishu_saved_apps'

export interface SavedApp {
  id: string
  name: string
  app_id: string
  app_secret: string
}

function isSavedApp(value: unknown): value is SavedApp {
  return !!value && typeof value === 'object'
    && 'id' in value && typeof value.id === 'string'
    && 'name' in value && typeof value.name === 'string'
    && 'app_id' in value && typeof value.app_id === 'string'
    && 'app_secret' in value && typeof value.app_secret === 'string'
}

export function loadApps(): SavedApp[] {
  if (typeof window === 'undefined') return []
  try {
    const entries: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]')
    return Array.isArray(entries) ? entries.filter(isSavedApp) : []
  } catch {
    return []
  }
}

export function saveApps(apps: SavedApp[]) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(apps.map(({ id, name, app_id }) => ({ id, name, app_id, app_secret: '' }))))
}
