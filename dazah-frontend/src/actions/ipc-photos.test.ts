import { afterEach, expect, it, vi } from 'vitest'
import { IPC_PHOTO_PAGE_KEY } from '@/lib/production-overview-sections'

vi.mock('@/lib/server-api', () => ({ getServerApiBaseUrl: () => 'http://backend.test' }))
vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({
  'Content-Type': 'application/json', 'X-Dazah-Page-Key': IPC_PHOTO_PAGE_KEY,
}) }))

import {
  addIpcPhoto,
  archiveIpcPhotoBatch,
  createIpcPhotoBatch,
  getIpcPhotoBatch,
  getIpcPhotoFeishuConfig,
  getIpcPhotoVersions,
  listIpcPhotoBatches,
  saveIpcPhotoFeishuConfig,
} from './ipc-photos'

const origin = 'http://backend.test/api/v1/production/ipc-photo-batches'

afterEach(() => vi.unstubAllGlobals())

it('preserves the batch filter, pagination and encoded identifiers in read requests', async () => {
  const fetchMock = vi.fn(async () => Response.json({ code: 200, data: [] }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(listIpcPhotoBatches({ product: 'MV', batchNo: 'MV-1/2', page: 3 }))
    .resolves.toMatchObject({ code: 200 })
  await getIpcPhotoBatch('old/id')
  await getIpcPhotoVersions('old/id', 2, 4)

  expect(fetchMock).toHaveBeenCalledWith(origin + '?page=3&product_code=MV&batch_no=MV-1%2F2',
    expect.objectContaining({ cache: 'no-store' }))
  expect(fetchMock).toHaveBeenCalledWith(origin + '/old%2Fid', expect.any(Object))
  expect(fetchMock).toHaveBeenCalledWith(origin + '/old%2Fid/sheets/2/versions?page=4', expect.any(Object))
})

it('allows fetch to add the multipart boundary for both upload operations', async () => {
  const fetchMock = vi.fn(async () => Response.json({ code: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  const form = new FormData()
  form.set('photo', new Blob(['sample'], { type: 'image/png' }), 'record.png')

  await createIpcPhotoBatch(form)
  await addIpcPhoto('batch/id', form)

  const request = { method: 'POST', body: form, headers: { 'X-Dazah-Page-Key': IPC_PHOTO_PAGE_KEY }, cache: 'no-store' }
  expect(fetchMock).toHaveBeenNthCalledWith(1, origin, request)
  expect(fetchMock).toHaveBeenNthCalledWith(2, origin + '/batch%2Fid/photos', request)
})

it('keeps the HTTP status when photo archival is rejected', async () => {
  const fetchMock = vi.fn(async () => Response.json({ code: 200, message: 'already archived' }, { status: 409 }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(archiveIpcPhotoBatch('batch')).resolves.toMatchObject({ code: 409 })
  expect(fetchMock).toHaveBeenCalledWith(origin + '/batch/archive', expect.objectContaining({ method: 'POST' }))
})

it('sends a normalized bot setting with an explicit page context', async () => {
  const data = { app_id: 'cli_example', chat_id: 'oc_example' }
  const fetchMock = vi.fn(async () => Response.json({ code: 200, data }))
  vi.stubGlobal('fetch', fetchMock)
  const endpoint = origin + '/settings/feishu'
  await expect(getIpcPhotoFeishuConfig()).resolves.toEqual({ ok: true, data })
  await expect(saveIpcPhotoFeishuConfig({
    app_id: ' cli_example ', chat_id: ' oc_example ', name: ' 质控归档 ',
  })).resolves.toEqual({ ok: true, data })
  expect(fetchMock).toHaveBeenNthCalledWith(1, endpoint, expect.objectContaining({
    method: 'GET', headers: expect.objectContaining({ 'X-Dazah-Page-Key': IPC_PHOTO_PAGE_KEY }),
  }))
  expect(fetchMock).toHaveBeenNthCalledWith(2, endpoint, expect.objectContaining({
    method: 'PUT', body: JSON.stringify({ app_id: 'cli_example', name: '质控归档', chat_id: 'oc_example' }),
  }))
})

it('rejects invalid app or group identifiers before saving configuration', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  await expect(saveIpcPhotoFeishuConfig({ app_id: 'invalid' }))
    .resolves.toEqual({ ok: false, message: '请输入有效的飞书 App ID' })
  await expect(saveIpcPhotoFeishuConfig({ app_id: 'cli_example', chat_id: 'invalid' }))
    .resolves.toEqual({ ok: false, message: '请输入有效的飞书群 ID' })
  expect(fetchMock).not.toHaveBeenCalled()
})
