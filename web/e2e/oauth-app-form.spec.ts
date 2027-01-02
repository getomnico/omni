import { expect, test } from '@playwright/test'
import crypto from 'node:crypto'
import postgres from 'postgres'
import { createClient } from 'redis'
import { ulid } from 'ulid'

function requiredEnv(name: string): string {
    const value = process.env[name]
    if (!value) throw new Error(`Missing required environment variable: ${name}`)
    return value
}

const SOURCES_PAGE = '/admin/settings/integrations'
let githubSourceId: string

test.beforeEach(async ({ context, baseURL }) => {
    const userId = ulid()
    githubSourceId = ulid()
    const sql = postgres({
        host: requiredEnv('DATABASE_HOST'),
        port: Number.parseInt(requiredEnv('DATABASE_PORT'), 10),
        database: requiredEnv('DATABASE_NAME'),
        username: requiredEnv('DATABASE_USERNAME'),
        password: requiredEnv('DATABASE_PASSWORD'),
    })
    await sql`
        INSERT INTO users (id, email, role, is_active, auth_method, must_change_password)
        VALUES (${userId}, ${`${userId}@example.test`}, 'admin', true, 'magic_link', false)
    `
    await sql`
        INSERT INTO sources (id, name, source_type, config, is_active, scope, created_by)
        VALUES (${githubSourceId}, 'GitHub', 'github', '{}', true, 'org', ${userId})
    `
    await sql.end()

    const token = crypto.randomUUID()
    const id = crypto.createHash('sha256').update(token).digest('hex')
    const redis = createClient({ url: requiredEnv('REDIS_URL') })
    await redis.connect()
    await redis.setEx(
        `session:${id}`,
        600,
        JSON.stringify({ id, userId, expiresAt: new Date(Date.now() + 600_000) }),
    )
    await redis.disconnect()
    await context.addCookies([
        { name: requiredEnv('SESSION_COOKIE_NAME'), value: token, url: baseURL },
    ])
})

test('the link on a source opens the app form, and Back closes it', async ({ page }) => {
    const sourcePage = `${SOURCES_PAGE}/github/${githubSourceId}`
    await page.goto(sourcePage)
    await page.getByRole('link', { name: 'Add OAuth app' }).click()
    const form = page.getByRole('dialog', { name: /GitHub/ })
    await expect(form).toBeVisible()

    await page.goBack()
    await expect(page).toHaveURL(sourcePage)
    await expect(form).toBeHidden()
})

test('Cancel closes the app form and it stays closed after a reload', async ({ page }) => {
    await page.goto(`${SOURCES_PAGE}?tab=oauth&provider=github`)
    const form = page.getByRole('dialog', { name: /GitHub/ })
    await form.getByRole('button', { name: 'Cancel' }).click()
    await expect(form).toBeHidden()
    await expect(page).toHaveURL(`${SOURCES_PAGE}?tab=oauth`)

    await page.reload()
    await expect(page.getByRole('heading', { name: 'OAuth apps' })).toBeVisible()
    await expect(form).toBeHidden()
})

test('the app form replaces the setup form that links to it', async ({ page }) => {
    await page.goto(SOURCES_PAGE)
    const addApp = page.getByRole('link', { name: 'Add OAuth app' })
    // The button does nothing until the page has loaded its scripts.
    await expect(async () => {
        await page.getByRole('button', { name: /Google Ads/ }).click({ timeout: 1000 })
        await expect(addApp).toBeVisible({ timeout: 1000 })
    }).toPass()
    await addApp.click()
    await expect(page.getByRole('dialog')).toHaveCount(1)
    await expect(page.getByRole('dialog', { name: /OAuth app/ })).toBeVisible()

    await page.goBack()
    await expect(page.getByRole('dialog')).toHaveCount(0)
})
