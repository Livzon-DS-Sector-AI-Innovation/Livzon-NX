import { PurchaseOrderClient } from '@/components/purchasing'
import { purchaseCategories } from '@/components/purchasing/purchaseRequestConstants'
import { fetchPurchaseOrders } from '@/lib/api/purchasing'
import { getAuthHeaders } from '@/lib/auth'
import { firstQueryValue, positiveListNumber, readListPagination, type ServerQueryRecord } from '@/lib/list-url-state'

export const dynamic = 'force-dynamic'

const DEFAULT_PAGE_SIZE = 20

export default async function PurchaseOrderPage({ searchParams }: {
  searchParams: Promise<ServerQueryRecord>
}) {
  const query = await searchParams
  const now = new Date()
  const year = positiveListNumber(firstQueryValue(query.year), now.getFullYear(), 2100)
  const category = firstQueryValue(query.category)
  const filters = {
    category: purchaseCategories.find((item) => item === category),
    year: year < 2000 ? now.getFullYear() : year,
    month: positiveListNumber(firstQueryValue(query.month), now.getMonth() + 1, 12),
  }
  const { page, pageSize: requestedPageSize } = readListPagination(query, DEFAULT_PAGE_SIZE)
  const pageSize = requestedPageSize <= 100 ? requestedPageSize : DEFAULT_PAGE_SIZE
  const response = await fetchPurchaseOrders(
    { ...filters, page, page_size: pageSize },
    await getAuthHeaders(),
  ).catch(() => null)

  return (
    <PurchaseOrderClient
      filters={filters}
      page={page}
      pageSize={pageSize}
      records={response?.data ?? null}
      total={Number(response?.meta?.total ?? response?.data.length ?? 0)}
    />
  )
}
