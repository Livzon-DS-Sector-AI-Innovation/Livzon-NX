import styles from './AuthLayout.module.css'

const paths = {
  sun: 'M16.5 12a4.5 4.5 0 1 1-9 0 4.5 4.5 0 1 1 9 0M12 2v2M12 20v2M2 12h2M20 12h2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41',
  moon: 'M20.85 13.8A9 9 0 1 1 10.2 3.15a7 7 0 0 0 10.65 10.65Z',
  monitor:
    'M4 4h16a1.5 1.5 0 0 1 1.5 1.5v10A1.5 1.5 0 0 1 20 17H4a1.5 1.5 0 0 1-1.5-1.5v-10A1.5 1.5 0 0 1 4 4ZM12 17v4M8 21h8',
  help: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM9 9a3 3 0 0 1 6 0c0 3-3 2-3 5M12 17v.2',
  check: 'M5 12l5 5L20 7',
  next: 'M4 12h16l-7-7m7 7-7 7',
  down: 'M5 9l7 7 7-7',
  back: 'M20 12H4l7-7m-7 7 7 7',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5m0-9v.5',
  up: 'M5 15l7-7 7 7',
  clock: 'M3 4v6h6M3.5 10A9 9 0 1 1 4 16M12 7v5l3 2',
  shield: 'M12 2l8 3v7q0 6-8 10-8-4-8-10V5z',
}

export function AuthIcon({ name }: { name: keyof typeof paths }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  )
}

export function AuthEmblem({ name }: { name: 'check' | 'clock' | 'info' | 'shield' }) {
  return (
    <div
      className={styles.emblem + ' ' + (name === 'check' ? styles.success : styles.notice)}
      aria-hidden="true"
      data-emblem={name}
    >
      <AuthIcon name={name} />
    </div>
  )
}
