import { beforeEach, describe, expect, it, vi } from 'vitest'

const isInitialized = vi.fn()
const createFirstAdmin = vi.fn<() => Promise<{ id: string } | null>>()
const startSession = vi.fn()
const autoApproveDomainForAdmin = vi.fn()

vi.mock('$lib/server/system-flags', () => ({
    SystemFlags: { isInitialized, markAsInitialized: vi.fn() },
}))
vi.mock('$lib/server/users', () => ({ createFirstAdmin }))
vi.mock('$lib/server/auth.js', () => ({ startSession }))
vi.mock('$lib/server/db/users', () => ({
    userRepository: { emailExists: vi.fn(async () => false) },
}))
vi.mock('$lib/server/domains.js', () => ({
    DomainService: { extractDomainFromEmail: () => 'example.com', autoApproveDomainForAdmin },
}))
vi.mock('@node-rs/argon2', () => ({ hash: vi.fn(async () => 'hash') }))
vi.mock('$lib/server/extensions/events', () => ({
    emitEvent: vi.fn(),
    requestContext: vi.fn(() => ({})),
    requestInfo: vi.fn(() => ({})),
    userActor: vi.fn(),
}))

const { actions, load } = await import('./+page.server')

function submit(email = 'new@example.com') {
    const body = new FormData()
    body.set('email', email)
    body.set('password', 'correct-horse')
    body.set('confirmPassword', 'correct-horse')
    const request = new Request('http://localhost/signup', { method: 'POST', body })
    return actions.default({ request } as never)
}

beforeEach(() => {
    vi.clearAllMocks()
    createFirstAdmin.mockResolvedValue({ id: 'user-1' })
})

describe('sign-up', () => {
    it('creates the first admin on a new install', async () => {
        isInitialized.mockResolvedValue(false)
        await expect(submit()).rejects.toMatchObject({ status: 302, location: '/setup' })
        expect(createFirstAdmin).toHaveBeenCalledOnce()
        expect(startSession).toHaveBeenCalled()
        expect(autoApproveDomainForAdmin).toHaveBeenCalledWith('user-1')
    })

    it('refuses everyone once an admin exists', async () => {
        isInitialized.mockResolvedValue(true)
        expect(await submit()).toMatchObject({ status: 403 })
        expect(createFirstAdmin).not.toHaveBeenCalled()
        expect(startSession).not.toHaveBeenCalled()
    })

    it('starts no session when someone else became the first admin meanwhile', async () => {
        isInitialized.mockResolvedValue(false)
        createFirstAdmin.mockResolvedValue(null)
        expect(await submit()).toMatchObject({ status: 403 })
        expect(startSession).not.toHaveBeenCalled()
    })

    it.each([true, false])('tells the page whether an admin exists: %s', async (initialized) => {
        isInitialized.mockResolvedValue(initialized)
        expect(await load({ locals: {} } as never)).toEqual({ isFirstUser: !initialized })
    })
})
