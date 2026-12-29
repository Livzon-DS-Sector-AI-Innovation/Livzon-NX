const gear = "M10 2h4l.8 3 2 .9 2.6-1.2 2 3-2.1 2.2.4 2.2 2.3 1.6-1.4 3.4-3.1-.1-1.5 1.5-.6 3.1h-4l-.6-3.1-1.8-1.2-3 .8-2.2-3.2L6 12.5l-.3-2-2.8-1.7 1.6-3.5 3.2.6 1.5-1zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0"
const paths: Record<string, string> = {
  production: "M3 21h18V4h-4v9l-6-4v4L4 9v12M7 17h1m3 0h1m3 0h1",
  menu: "M3 6h18M3 12h18M3 18h18",
  equipment: gear,
  settingsGear: gear,
  energy: "M14 2 3 14h8l-1 8 11-12h-8z",
  environment: "M5 3h14M6 3v15a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3V3M6 12h12",
  safety: "M12 2l8 3v7q0 6-8 10-8-4-8-10V5z",
  rd: "M9 3h6m-5 0v6L4 19a1.3 1.3 0 0 0 1.2 2h13.6a1.3 1.3 0 0 0 1.2-2L14 9V3M8 13c3-2 6 2 9 0",
  registration: "M5 3h9l5 5v13H5zM14 3v5h5M9 12h6M9 16h5",
  quality: "M21 11v1a9 9 0 1 1-5-8m5-1L11 14l-3-3",
  admin: "M3 21h18M5 21V3h14v18M9 21v-4h6v4M9 7h1m4 0h1m-6 3h1m4 0h1m-6 3h1m4 0h1",
  hr: "M3 21v-2a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v2M13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0m3-4q6 4 0 8m1 3q4 .7 4 5v2",
  warehouse: "M2 3h20v5H2zM4 8v13h16V8M10 12h4",
  purchasing: "M2 3h3l3 13h11l3-10H6M9 20a1 1 0 1 0 0 .1M19 20a1 1 0 1 0 0 .1",
  shelf: "M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM3 9h18M9 9v11",
  folder: "M3 5q0-1 1-1h6l2 3h8q1 0 1 1v11q0 1-1 1H4q-1 0-1-1Z",
  folderOpen: "M3 18V5q0-1 1-1h6l2 3h7q1 0 1 1v2M3 19l3-8h16l-3 9H4q-1 0-1-1Z",
  bookmark: "M5 4q0-1 1-1h12q1 0 1 1v17l-7-5-7 5Z",
  clock: "M3 4v6h6M3.5 10A9 9 0 1 1 4 16M12 7v5l3 2",
  search: "M16.7 16.7L21 21M18.5 10.5a8 8 0 1 1-16 0 8 8 0 1 1 16 0",
  chevrons: "M7 9l5-5 5 5M7 15l5 5 5-5",
  settings: "M4 7h8M16 7h4M12 5h4v4h-4zM4 17h4M12 17h8M8 15h4v4H8z",
  plus: "M5 12h14M12 5v14",
  feedback: "M20.5 11.4c0 4.45-3.8 8-8.5 8-1.44 0-2.72-.28-3.89-.83L3 20l1.2-4.62A7.52 7.52 0 0 1 3 11.4c0-4.4 4-8 9-8s8.5 3.6 8.5 8ZM8 11.5h.1m3.9 0h.1m3.9 0h.1",
  help: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM9 9a3 3 0 0 1 6 0c0 3-3 2-3 5M12 17v.2",
  return: "M8 5l-6 6 6 6m-6-6h13c4 0 6 3 6 7",
  exit: "M10 4H4v16h6M9 12h12m-5-5 5 5-5 5",
  reset: "M4 4v6h6m-6 0a8.5 8.5 0 1 1 1 7",
  people: "M3 21v-2a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v2M13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0m3-4q6 4 0 8m1 3q4 .7 4 5v2",
  close: "M6 6l12 12M6 18L18 6",
  left: "M15 5l-7 7 7 7",
  right: "M9 5l7 7-7 7",
}

export function NavigationIcon({ name, filled = false }: { name: string; filled?: boolean }) {
  return <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill={filled ? "currentColor" : "none"}
    stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" data-symbol={name}>
    <path d={paths[name] ?? paths.registration} />
  </svg>
}
