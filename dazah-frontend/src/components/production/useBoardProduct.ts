import { useState } from 'react'
import { useSaveField, useViewFields } from '@/components/shared/PageViewState'
import { useProductContextStore } from '@/stores/product-context'

// Validate the requested product before the first business request. A direct link
// always wins over the last selection, but can never expand the visible sections.
export function useBoardProduct(visible: readonly string[], linked?: string | null, defaultProduct = 'FA') {
  const fields = useViewFields()
  const shared = useProductContextStore(s => s.productCode)
  const [selected, select] = useState(() => fields?.get('product') ?? linked ?? defaultProduct)
  const requested = fields ? selected : linked ?? shared
  const product = visible.find(code => code === requested) ?? visible[0] ?? ''
  useSaveField('product', product || undefined)
  const setShared = useProductContextStore(s => s.setProductCode)
  return { product, select: fields ? select : setShared }
}
