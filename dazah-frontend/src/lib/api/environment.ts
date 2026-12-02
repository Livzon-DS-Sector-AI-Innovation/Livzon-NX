import { getAuthHeaders } from '@/lib/auth'
import { serverApiUrl } from '@/lib/server-api'
import { getUserErrorMessage, UserFacingError } from '@/lib/user-error'
import type { paths } from '@/types/generated/schema'

type EnvironmentModuleResponse =
  paths['/api/v1/environment/']['get']['responses'][200]['content']['application/json']
type EnvironmentModuleInfo = Pick<EnvironmentModuleResponse, 'code' | 'name' | 'description'>

const REQUEST_TIMEOUT_MS = 8000

export async function fetchModuleInfo(): Promise<EnvironmentModuleInfo> {
  try {
    const response = await fetch(serverApiUrl('/environment/'), {
      headers: await getAuthHeaders(),
      cache: 'no-store',
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    })
    if (!response.ok) {
      throw new UserFacingError(getUserErrorMessage(undefined, undefined, response.status))
    }

    const data: unknown = await response.json()
    if (
      data && typeof data === 'object' &&
      'code' in data && typeof data.code === 'string' &&
      'name' in data && typeof data.name === 'string' &&
      'description' in data && typeof data.description === 'string'
    ) {
      return { code: data.code, name: data.name, description: data.description }
    }

    throw new UserFacingError(getUserErrorMessage(undefined, undefined, 502))
  } catch (error) {
    if (error instanceof UserFacingError) throw error
    const status = error instanceof Error && error.name === 'TimeoutError' ? 504 : 502
    throw new UserFacingError(getUserErrorMessage(undefined, undefined, status))
  }
}
