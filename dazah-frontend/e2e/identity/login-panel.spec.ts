import { expect, test } from '@playwright/test'

for (const [colorScheme, width] of [['light', 1280], ['dark', 320]] as const) {
  test(`${colorScheme} 已验证会话失效显示时钟，返回登录后保留历史账号`, async ({ page, context, baseURL }) => {
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' })
    await page.setViewportSize({ width, height: 812 })
    await context.addCookies([{ name: 'auth_token', value: 'logout-from-nav:expired', url: baseURL! }])
    await page.goto('/login')
    await expect(page.getByRole('heading', { name: '欢迎回来' })).toBeVisible()
    await expect(page.locator('[data-emblem="badge"]')).toBeVisible()
    await page.waitForFunction(() => localStorage.getItem('dazah.login.verified') === '1')
    await context.clearCookies({ name: 'auth_token' })
    await page.reload()
    await expect(page.getByRole('heading', { name: '登录已过期' })).toBeVisible()
    await expect(page.locator('[data-emblem="clock"]')).toBeVisible()
    await expect(page.getByText('上次登录的账号')).toBeVisible()
    await expect(page.getByRole('button', { name: '重新登录' })).toBeInViewport()
    await expect(page.getByText('继续进入工作台')).toHaveCount(0)
    await page.getByRole('button', { name: '返回登录页' }).click()
    await expect(page.getByText('上次登录的账号')).toBeVisible()
    await expect(page.getByRole('heading', { name: '欢迎登录' })).toBeVisible()
    await expect(page.getByRole('button', { name: '重新授权登录' })).toBeInViewport()
    await page.goto('/login?error=timeout')
    await expect(page.getByRole('heading', { name: '授权已超时' })).toBeVisible()
    await expect(page.locator('[data-emblem="clock"]')).toBeVisible()
    await expect(page.getByRole('button', { name: '重新授权', exact: true })).toBeEnabled()
    await page.getByRole('button', { name: '返回登录页' }).click()
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByText('上次登录的账号')).toBeVisible()
  })
}

test('重新打开浏览器且会话仍有效时无需飞书授权', async ({ browser, context, page, baseURL }) => {
  await context.addCookies([{
    name: 'auth_token', value: 'page-query', url: baseURL!, httpOnly: true,
    expires: Math.floor(Date.now() / 1000) + 3600,
  }])
  await page.goto('/login')
  await expect(page.getByText('当前账号已登录')).toBeVisible()
  const storageState = await context.storageState()
  await page.close()
  const reopened = await browser.newContext({ baseURL, storageState })
  try {
    const tab = await reopened.newPage()
    const requests: string[] = []
    reopened.on('request', request => requests.push(new URL(request.url()).pathname))
    await tab.goto('/login')
    await tab.getByRole('link', { name: '继续进入工作台' }).click()
    await expect(tab).toHaveURL(/\/purchasing\/supplier$/)
    expect(requests).not.toContain('/auth/login')
  } finally {
    await reopened.close()
  }
})

for (const [theme, width] of [['dark', 320], ['light', 1280]] as const) {
  test(`${theme} 会话失效后选择历史账号必须重新授权，移除记录后刷新不再显示`, async ({ page, context, baseURL }) => {
    await page.setViewportSize({ width, height: 812 })
    await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' })
    await page.goto('/login')
    await page.evaluate(() => localStorage.setItem('dazah.feishu.accounts.v1', JSON.stringify([
      { id: 'a', name: '成员甲' }, { id: 'b', name: '成员乙' },
    ])))
    await context.addCookies([{ name: 'auth_token', value: 'invalid-session', url: baseURL! }])
    await page.reload()
    await expect(page.getByText('成员甲')).toBeVisible()
    await expect(page.getByText('继续进入工作台')).toHaveCount(0)
    const switcher = page.getByRole('button', { name: '切换飞书账号' })
    await switcher.click()
    await expect(page.getByText('成员乙')).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.getByRole('button', { name: /^成员乙/ }).press('Enter')
    await context.route('**/auth/login?**', route =>
      route.fulfill({ status: 302, headers: { location: '/login?error=access_denied' } }))
    await page.getByRole('button', { name: '重新授权登录' }).click()
    await expect(page.getByRole('alert').filter({ hasText: '取消飞书授权' })).toBeVisible()
    await switcher.click()
    await page.getByRole('button', { name: '移除历史账号 成员乙' }).click()
    await page.reload()
    await switcher.click()
    await expect(page.getByText('成员甲')).toBeVisible()
    await expect(page.getByText('成员乙')).toHaveCount(0)
  })
}

for (const [mode, matching] of [['弹窗', true], ['弹窗', false], ['整页', false]] as const) {
  test(`${mode}授权时历史账号与飞书回调${matching ? '一致才进入工作台' : '不一致时要求重新确认'}`, async ({ page, context, baseURL }) => {
    if (mode === '整页') await page.addInitScript(() => { window.open = () => null })
    await page.goto('/login')
    await page.evaluate(id => localStorage.setItem('dazah.feishu.accounts.v1',
      JSON.stringify([{ id, name: '测试成员' }])), matching ? '00000000-0000-0000-0000-000000000001' : 'other')
    await page.reload()
    await context.route('**/auth/login?**', async route => {
      await context.addCookies([{ name: 'auth_token', value: 'logout-from-nav:history', url: baseURL!, httpOnly: true }])
      await route.fulfill({ status: 302, headers: { location: '/login/complete' } })
    })
    await page.getByRole('button', { name: '重新授权登录' }).click()
    if (matching) {
      await expect(page).toHaveURL(/\/purchasing\/supplier$/)
    } else {
      await expect(page.getByRole('alert').filter({ hasText: '登录账号已变更' })).toBeVisible()
      await page.getByRole('button', { name: '返回登录' }).click()
      await expect(page.getByText('当前账号已登录')).toBeVisible()
      await expect(page.getByText('CI 测试管理员')).toBeVisible()
    }
  })
}

for (const width of [1280, 820, 375]) {
  test(`登录入口在 ${width}px 下显示完整布局与错误恢复`, async ({ page, context }) => {
    await context.addCookies([
      { name: 'auth_token', value: 'invalid-session', url: 'http://127.0.0.1:3200' },
    ])
    await page.setViewportSize({ width, height: 850 })
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.goto('/login?error=access_denied')
    await expect(page.getByRole('heading', { name: '已取消授权' })).toBeVisible()
    await expect(page.getByRole('group', { name: '外观模式' })).toHaveCount(0)
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await page.getByRole('button', { name: '登录遇到问题？' }).click()
    await expect(page.getByText('找不到企业账号怎么办？')).toBeVisible()
    await page.getByRole('button', { name: '返回', exact: true }).click()
    const login = page.getByRole('button', { name: '重新授权' })
    await expect(login).toBeVisible()
    await login.focus()
    await expect(login).toBeFocused()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}

for (const colorScheme of ['light', 'dark'] as const) {
  test(`${colorScheme} 外观下登录后端不可用时保留目标页面并允许重试`, async ({ page }) => {
    await page.emulateMedia({ colorScheme })
    await page.goto('/login?next=%2Fquality%3Ftab%3Dtodo')
    const login = page.getByRole('button', { name: '使用飞书登录' })
    const opened = page.waitForEvent('popup')
    await login.click()
    const popup = await opened
    await expect(
      page.getByRole('heading', { name: '暂时无法连接飞书' }),
    ).toBeVisible()
    expect(new URL(page.url()).searchParams.get('next')).toBe('/quality?tab=todo')
    await expect(page.locator('[data-emblem="info"]')).toBeVisible()
    await expect(page.getByRole('button', { name: '重试' })).toBeEnabled()
    await page.getByRole('button', { name: '返回登录页' }).click()
    await expect(login).toBeEnabled()
    await expect.poll(() => popup.isClosed()).toBe(true)
  })
}

test('旧飞书登录地址在后端不可用时也返回登录页', async ({ page }) => {
  await page.goto('/api/v1/identity/auth/login?next=%2Flogin%2Fcomplete%3Fnext%3D%252Fproduction')
  await expect(page).toHaveURL(/\/login\?/)
  await expect(
    page.getByRole('heading', { name: '暂时无法连接飞书' }),
  ).toBeVisible()
  expect(new URL(page.url()).searchParams.get('next')).toBe('/production')
})

test('本地登录区分失败原因，重试成功后进入原业务页面', async ({ page, context }) => {
  const destination = '/purchasing/supplier?filter=a%2Fb#supplier-list'
  await page.goto(`/login?next=${encodeURIComponent(destination)}`)
  await page.getByRole('button', { name: '本地账号登录' }).click()

  for (const [password, message] of [
    ['fixture-invalid', '账号或密码不正确，请重新输入。'],
    ['fixture-rate-limit', '登录尝试过于频繁，请稍后重试。'],
    ['fixture-maintenance', '本地登录服务暂时不可用，请稍后重试。'],
  ]) {
    await page.getByRole('textbox', { name: '账号' }).fill('local-login-fixture')
    await page.getByLabel('密码').fill(password)
    await page.getByRole('button', { name: '验证并进入系统' }).click()
    await expect(page.getByRole('alert').filter({ hasText: message })).toBeVisible()
    const retry = new URL(page.url())
    expect(retry.pathname).toBe('/login')
    expect(retry.searchParams.get('next')).toBe(destination)
    expect((await context.cookies()).some((cookie) => cookie.name === 'auth_token')).toBe(false)
  }

  await page.getByRole('textbox', { name: '账号' }).fill('local-login-fixture')
  await page.getByLabel('密码').fill('fixture-success')
  await page.getByRole('button', { name: '验证并进入系统' }).click()
  await expect(page).toHaveURL((url) => url.pathname + url.search + url.hash === destination)
  expect((await context.cookies()).find((cookie) => cookie.name === 'auth_token')).toMatchObject({
    httpOnly: true,
  })
})

test('认证入口未完成跳转时恢复操作', async ({ page, context }) => {
  await context.addCookies([
    { name: 'auth_token', value: 'invalid-session', url: 'http://127.0.0.1:3200' },
  ])
  await page.addInitScript(() => {
    window.open = () => null
  })
  // A no-content response retains the current page instead of completing navigation.
  await page.route('**/auth/login?**', (route) => route.fulfill({ status: 204 }))
  await page.goto('/login')
  await page.getByRole('button', { name: '使用飞书登录' }).click()
  await expect(page.getByRole('button', { name: '取消' })).toBeEnabled()
  await expect(page.getByRole('status')).toContainText('正在连接飞书')
  await expect(page.getByRole('alert').filter({ hasText: '检查网络后重试' })).toBeVisible({
    timeout: 15000,
  })
  await expect(page.getByRole('button', { name: '使用飞书登录' })).toBeEnabled()
})

test('飞书跨域授权回到原窗口，主页面按实际权限进入目标页面', async ({ page, context, baseURL }) => {
  const target = '/purchasing/supplier?filter=a%2Fb#list'
  const start = '/login?next=' + encodeURIComponent(target)
  const provider = 'https://feishu-login.test/authorize'
  await context.route('**/auth/login?**', (route) =>
    route.fulfill({
      contentType: 'text/html; charset=utf-8',
      body: '<meta http-equiv="refresh" content="0;url=' + provider + '">',
    }),
  )
  await context.route(provider, (route) =>
    route.fulfill({
      contentType: 'text/html; charset=utf-8',
      headers: { 'Cross-Origin-Opener-Policy': 'same-origin' },
      body: '<button>模拟飞书授权</button>',
    }),
  )
  await page.goto(start)
  const opened = page.waitForEvent('popup')
  await page.getByRole('button', { name: '使用飞书登录' }).click()
  const popup = await opened
  await expect(popup.getByRole('button', { name: '模拟飞书授权' })).toBeVisible()
  await expect(page.getByRole('status')).toHaveText('等待飞书授权')
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(start)
  await context.addCookies([{ name: 'auth_token', value: 'page-query', url: baseURL!, httpOnly: true }])
  await popup.goto('/login/complete?next=%2Fproduction', { waitUntil: 'commit' })
  await expect.poll(() => popup.isClosed()).toBe(true)
  await expect(page).toHaveURL((url) => url.pathname + url.search + url.hash === target)
  await expect(page.getByRole('heading', { name: '供应商管理' })).toBeVisible()
})

test('已登录账号可快捷进入，拒绝切换账号后保留原会话', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: 'page-query', url: baseURL!, httpOnly: true }])
  await context.route('**/auth/login?**', (route) =>
    route.fulfill({ status: 302, headers: { location: '/login?error=access_denied' } }),
  )
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: '欢迎回来' })).toBeVisible()
  const opened = page.waitForEvent('popup')
  await page.getByRole('button', { name: '切换飞书账号' }).click()
  const popup = await opened
  await expect.poll(() => popup.isClosed()).toBe(true)
  await expect(page.getByRole('alert').filter({ hasText: '取消飞书授权' })).toBeVisible()
  await page.getByRole('link', { name: '继续进入工作台' }).click()
  await expect(page).toHaveURL(/\/purchasing\/supplier$/)
})

test('仅收到回调但没有有效会话时不能进入工作台，可回到原卡片', async ({ page, context, baseURL }) => {
  // The mock identity endpoint uses a default member unless explicitly given an expired session.
  await context.addCookies([
    { name: 'auth_token', value: 'invalid-session', url: baseURL!, httpOnly: true },
  ])
  const start = '/login?next=%2Fquality'
  await context.route('**/auth/login?**', (route) =>
    route.fulfill({
      status: 302,
      headers: { location: '/login/complete?next=%2Fquality' },
    }),
  )
  await page.goto(start)
  const opened = page.waitForEvent('popup')
  await page.getByRole('button', { name: '使用飞书登录' }).click()
  const popup = await opened
  await expect.poll(() => popup.isClosed()).toBe(true)
  await expect(page.getByRole('heading', { name: '身份验证未完成' })).toBeVisible()
  await page.getByRole('button', { name: '返回登录' }).click()
  await expect(page.getByRole('heading', { name: '欢迎登录' })).toBeVisible()
  await expect(page).toHaveURL((url) => url.pathname + url.search === start)
})
