'use client'

import { useEffect, useRef, useState, type ReactNode } from 'react'

export function LogoutForm({ buttonClassName, className, icon, label }: {
  buttonClassName: string
  className?: string
  icon?: ReactNode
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

  const text = pending ? '退出中…' : label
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
        // Carry only the transition time across the native POST and redirect.
        try {
          sessionStorage.setItem('dazah.logoutTransition', String(Date.now()))
        } catch { /* Storage is optional for the animation. */ }
        submitting.current = true
        setPending(true)
      }}
    >
      <button type="submit" className={buttonClassName} disabled={pending} aria-busy={pending}
        aria-label={icon ? text : undefined} title={icon ? text : undefined}>
        {icon ?? text}
      </button>
    </form>
  )
}
