'use client'

import { useEffect, useRef, useState } from 'react'

export function LogoutForm({ buttonClassName, className, label }: {
  buttonClassName: string
  className?: string
  label: string
}) {
  const submitting = useRef(false)
  const [pending, setPending] = useState(false)

  useEffect(() => {
    function resetSubmission() {
      submitting.current = false
      setPending(false)
    }
    window.addEventListener('pageshow', resetSubmission)
    return () => window.removeEventListener('pageshow', resetSubmission)
  }, [])

  return (
    <form
      action="/auth/logout/session"
      method="post"
      className={className}
      onSubmit={(event) => {
        if (submitting.current) {
          event.preventDefault()
          return
        }
        submitting.current = true
        setPending(true)
      }}
    >
      <button type="submit" className={buttonClassName} disabled={pending} aria-busy={pending}>
        {pending ? '退出中…' : label}
      </button>
    </form>
  )
}
