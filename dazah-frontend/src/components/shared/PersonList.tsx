import { Avatar, Space, Tooltip } from 'antd'

interface Person {
  name?: string | null
  avatar_url?: string | null
  open_id?: string | null
  id?: string | number | null
}

interface PersonListProps {
  people?: readonly Person[] | null
  fallbackName?: string | null
  emptyText?: string
  variant?: 'inline' | 'chips'
  unknownName?: string
}

export function PersonList({ people, fallbackName, emptyText = '-', variant = 'inline', unknownName = '-' }: PersonListProps) {
  const chips = variant === 'chips'
  const list: readonly Person[] = people?.length ? people : fallbackName ? [{ name: fallbackName }] : []
  if (!list.length) return <span>{emptyText}</span>

  const members = list.map((person, index) => {
    const key = person.open_id ?? person.id ?? `${person.name}-${index}`
    const label = person.name || unknownName
    const member = (
      <span key={key} className="inline-flex items-center gap-1">
        <Avatar
          size={20}
          src={person.avatar_url || undefined}
          style={chips && !person.avatar_url ? { background: 'var(--color-primary)', color: 'var(--color-canvas)', fontSize: 12 } : undefined}
        >
          {person.name?.slice(0, 1) || '?'}
        </Avatar>
        <span>{label}</span>
      </span>
    )
    return chips ? <Tooltip key={key} title={person.name}>{member}</Tooltip> : member
  })

  return chips
    ? <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">{members}</span>
    : <Space size={4} wrap>{members}</Space>
}
