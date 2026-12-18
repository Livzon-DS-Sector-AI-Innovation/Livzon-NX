'use client'

import { useViewFields } from '@/components/shared/PageViewState'
import { useEffect } from 'react'
import Link from 'next/link'
import { useRouter, usePathname, useSearchParams } from 'next/navigation'
import { ApartmentOutlined } from '@ant-design/icons'
import { equipmentWorkshopCode, type WorkshopSummary } from '@/types/equipment-workshops'

// 车间专属色（与生产产线块同一套调色板；未列出的新车间用默认色）
const WORKSHOP_COLORS: Record<string, string> = {
  '101-1': '#1677ff',
  '101-2': '#13c2c2',
  '102-1': '#d46b08',
  '102-2': '#389e0d',
  '103': '#c41d7f',
  '201-1': '#5645d4',
  '201-2-mc': '#08979c',
  '201-3': '#cf1322',
  '203': '#d4b106',
}
const DEFAULT_WORKSHOP_COLOR = '#5667a3'
const WORKSHOP_STORAGE_KEY = 'dazah.equipment.workshop-context'

/** 车间名含括号后缀时拆成两行：201二车间（MC） → 201二车间 / （MC） */
function splitWorkshopName(name: string): [string, string | null] {
  const index = name.indexOf('（')
  if (index <= 0) return [name, null]
  return [name.slice(0, index), name.slice(index)]
}

interface WorkshopNavBlocksProps {
  workshops: readonly WorkshopSummary[]
  selectedCode?: string
  restoreSelection?: boolean
}

function workshopHref(pathname: string, query: string, code: string): string {
  const params = new URLSearchParams(query)
  // Normalizing an old code retains its filters. A different workshop has its own view.
  const previous = params.get('workshop')
  if (!previous || equipmentWorkshopCode(previous) !== code) {
    for (const key of [...params.keys()]) {
      if (!['module', 'workshop', 'tab'].includes(key)) params.delete(key)
    }
  }
  params.set('workshop', code)
  return `${pathname}?${params}`
}

export function WorkshopNavBlocks({ workshops, selectedCode, restoreSelection }: WorkshopNavBlocksProps) {
  const router = useRouter()
  const pathname = usePathname()
  const query = useSearchParams().toString()
  const fields = useViewFields()
  const moduleName = new URLSearchParams(query).get('module') ?? ''
  const memoryKey = fields ? WORKSHOP_STORAGE_KEY + ':' + fields.account + ':' + moduleName : WORKSHOP_STORAGE_KEY

  // A saved choice is only applied when it is present in the authorized snapshot.
  useEffect(() => {
    const requested = new URLSearchParams(query).get('workshop')
    if (requested && requested !== selectedCode && equipmentWorkshopCode(requested) === selectedCode) {
      router.replace(workshopHref(pathname, query, selectedCode), { scroll: false })
      return
    }
    try {
      const storage = fields ? window.sessionStorage : window.localStorage
      if (!restoreSelection) {
        if (selectedCode && requested === selectedCode) storage.setItem(memoryKey, selectedCode)
        return
      }
      const saved = storage.getItem(memoryKey)
      if (!saved) return
      const code = equipmentWorkshopCode(saved)
      if (!workshops.some((workshop) => workshop.code === code)) return
      if (code !== selectedCode) router.replace(workshopHref(pathname, query, code), { scroll: false })
      if (code !== saved) storage.setItem(memoryKey, code)
    } catch {
      // Use the server selection when browser storage is unavailable.
    }
  }, [pathname, query, restoreSelection, router, selectedCode, workshops, fields, memoryKey])

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 6 }}>
      {workshops.map((ws) => {
        const isActive = selectedCode === ws.code
        const [primaryName, suffixName] = splitWorkshopName(ws.name)
        return (
          // 弹性等宽：宽屏一行铺满，窄屏按 112px 基准自然换行
          <div key={ws.code} style={{ flex: '1 1 112px', minWidth: 0 }}>
            <Link
              href={workshopHref(pathname, query, ws.code)}
              prefetch={false}
              scroll={false}
              title={`切换到 ${ws.name}`}
              aria-current={isActive ? 'location' : undefined}
              onNavigate={() => {
                try {
                  const storage = fields ? window.sessionStorage : window.localStorage
                  storage.setItem(memoryKey, ws.code)
                } catch {
                  // The URL still carries the current choice.
                }
              }}
              data-testid={`workshop-block:${ws.code}`}
              className="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg border text-[var(--color-charcoal)] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-primary)]"
              style={{
                height: 44,
                padding: '0 4px',
                overflow: 'hidden',
                borderColor: isActive
                  ? 'var(--color-primary)'
                  : 'var(--color-hairline)',
                backgroundColor: isActive
                  ? 'var(--color-primary-soft)'
                  : 'var(--color-canvas)',
              }}
            >
              <ApartmentOutlined
                style={{ color: WORKSHOP_COLORS[ws.code] ?? DEFAULT_WORKSHOP_COLOR, fontSize: 15, flexShrink: 0 }}
              />
              <strong
                style={{
                  fontSize: 12,
                  lineHeight: '15px',
                  minWidth: 0,
                  maxWidth: '100%',
                  overflow: 'hidden',
                }}
              >
                <span style={{ display: 'block', whiteSpace: 'nowrap', textOverflow: 'ellipsis', overflow: 'hidden' }}>
                  {primaryName}
                </span>
                {suffixName && (
                  <span
                    style={{
                      display: 'block',
                      fontSize: 11,
                      fontWeight: 500,
                      color: 'var(--color-slate)',
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    {suffixName}
                  </span>
                )}
              </strong>
            </Link>
          </div>
        )
      })}
    </div>
  )
}
