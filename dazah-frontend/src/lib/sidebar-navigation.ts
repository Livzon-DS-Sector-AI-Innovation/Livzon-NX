const navigationRequest = 'dazah:sidebar-navigation'

export function requestSidebarNavigation(navigate: () => void) {
  if (document.dispatchEvent(new CustomEvent(navigationRequest, { cancelable: true, detail: navigate }))) navigate()
}

export function interceptSidebarNavigation(confirm: (navigate: () => void) => void) {
  function intercept(event: Event) {
    if (!(event instanceof CustomEvent) || typeof event.detail !== 'function' || event.defaultPrevented) return
    event.preventDefault()
    confirm(event.detail)
  }
  document.addEventListener(navigationRequest, intercept)
  return () => document.removeEventListener(navigationRequest, intercept)
}
