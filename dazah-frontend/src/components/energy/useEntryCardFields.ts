import { useQuery } from '@tanstack/react-query'
import { ledgerRequest, type EntryCardSettings } from '@/lib/api/energy-ledger'

export const shanghaiDate = new Intl.DateTimeFormat('sv-SE', { dateStyle: 'short', timeZone: 'Asia/Shanghai' })

export function useEntryCardFields(date?: string) {
  const month = date?.slice(0, 7)
  return useQuery({
    queryKey: ['energy-ledger', 'entry-card-settings', 'fields', month],
    enabled: Boolean(month),
    queryFn: async () => {
      const settings = await ledgerRequest<EntryCardSettings>(`/entry-card-settings?reading_date=${month}-01`)
      return settings.field_options ?? {}
    },
  })
}
