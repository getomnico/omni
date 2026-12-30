import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { env, stored } = vi.hoisted(() => ({
    env: {} as Record<string, string | undefined>,
    stored: new Map<string, { value: string }>(),
}))
vi.mock('$env/dynamic/private', () => ({ env }))
vi.mock('./db/configuration', () => ({
    getUser: async (userId: string) => stored.get(userId) ?? null,
    setUser: async (userId: string, _key: string, value: { value: string }) => {
        stored.set(userId, value)
    },
}))

const admin = { id: 'admin-1', role: 'admin' }
const logger = { debug: vi.fn() } as unknown as import('./logger').Logger

function release(tag: string, flags: { draft?: boolean; prerelease?: boolean } = {}) {
    return {
        tag_name: tag,
        html_url: `https://github.com/getomnico/omni/releases/tag/${tag}`,
        draft: false,
        prerelease: false,
        ...flags,
    }
}

const fetchMock = vi.fn<typeof fetch>()

function publish(...releases: ReturnType<typeof release>[]) {
    fetchMock.mockImplementation(async () => Response.json(releases))
}

async function load() {
    return import('./update-notice')
}

beforeEach(() => {
    vi.resetModules()
    vi.useFakeTimers()
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    stored.clear()
    env.OMNI_BUILD_VERSION = 'v0.2.5'
    delete env.UPDATE_CHECK_ENABLED
})

afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
})

describe('getUpdateNotice', () => {
    it('picks the highest published server release', async () => {
        publish(
            release('desktop-v9.0.0'),
            release('v0.3.0', { draft: true }),
            release('v0.4.0', { prerelease: true }),
            release('v0.2.9'),
            release('v0.2.10'),
        )
        const { getUpdateNotice } = await load()

        expect(await getUpdateNotice(admin, logger)).toEqual({
            currentVersion: '0.2.5',
            latestVersion: '0.2.10',
            releaseNotesUrl: 'https://github.com/getomnico/omni/releases/tag/v0.2.10',
        })
    })

    it('tells nobody but admins, and asks GitHub nothing for them', async () => {
        publish(release('v0.2.6'))
        const { getUpdateNotice } = await load()

        expect(await getUpdateNotice({ id: 'u', role: 'user' }, logger)).toBeNull()
        expect(fetchMock).not.toHaveBeenCalled()
    })

    it.each([
        ['the check is turned off', 'v0.2.5', 'false'],
        ['the server is a branch build', 'master', undefined],
        ['the server has no build version', undefined, undefined],
    ])('stays quiet and offline when %s', async (_case, version, enabled) => {
        publish(release('v0.2.6'))
        env.OMNI_BUILD_VERSION = version
        env.UPDATE_CHECK_ENABLED = enabled
        const { getUpdateNotice } = await load()

        expect(await getUpdateNotice(admin, logger)).toBeNull()
        expect(fetchMock).not.toHaveBeenCalled()
    })

    it('says nothing when the server is up to date', async () => {
        publish(release('v0.2.5'), release('v0.2.4'))
        const { getUpdateNotice } = await load()

        expect(await getUpdateNotice(admin, logger)).toBeNull()
    })

    it('stays dismissed until a newer release', async () => {
        publish(release('v0.2.6'))
        const { getUpdateNotice, dismissUpdateNotice } = await load()
        await dismissUpdateNotice(admin.id, '0.2.6')

        expect(await getUpdateNotice(admin, logger)).toBeNull()

        publish(release('v0.2.7'))
        vi.advanceTimersByTime(12 * 60 * 60 * 1000)
        expect((await getUpdateNotice(admin, logger))?.latestVersion).toBe('0.2.7')
    })

    it('caches the answer, and retries a failed check an hour later', async () => {
        fetchMock.mockRejectedValue(new TypeError('fetch failed'))
        const { getUpdateNotice } = await load()

        expect(await getUpdateNotice(admin, logger)).toBeNull()
        expect(await getUpdateNotice(admin, logger)).toBeNull()
        expect(fetchMock).toHaveBeenCalledTimes(1)

        publish(release('v0.2.6'))
        vi.advanceTimersByTime(60 * 60 * 1000)
        expect((await getUpdateNotice(admin, logger))?.latestVersion).toBe('0.2.6')
        expect((await getUpdateNotice(admin, logger))?.latestVersion).toBe('0.2.6')
        expect(fetchMock).toHaveBeenCalledTimes(2)
    })

    it('sends nothing about the install to GitHub', async () => {
        publish(release('v0.2.6'))
        const { getUpdateNotice } = await load()
        await getUpdateNotice(admin, logger)

        const [url, init] = fetchMock.mock.calls[0]
        expect(url).toBe('https://api.github.com/repos/getomnico/omni/releases?per_page=100')
        expect(init?.headers).toEqual({
            Accept: 'application/vnd.github+json',
            'User-Agent': 'omni',
        })
    })
})
