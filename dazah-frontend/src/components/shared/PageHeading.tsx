interface PageHeadingProps {
  title: string
  description: string
  className?: string
}

export function PageHeading({ title, description, className }: PageHeadingProps) {
  return (
    <header className={className}>
      <h1 className="mb-2 text-[22px] font-semibold text-[var(--color-charcoal)]">{title}</h1>
      <p className="text-[14px] text-[var(--color-steel)]">{description}</p>
    </header>
  )
}
