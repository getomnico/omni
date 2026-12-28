import { describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/db/configuration', () => ({
    getGlobal: vi.fn(),
    getUser: vi.fn(),
    setGlobal: vi.fn(),
    setUser: vi.fn(),
    deleteUser: vi.fn(),
}))

import { PATCH } from './+server'

describe('PATCH /api/configuration', () => {
    it("doesn't read the body when nobody is signed in", async () => {
        const request = new Request('http://localhost/api/configuration', {
            method: 'PATCH',
            body: '{}',
        })
        const event = { request, locals: { user: null } } as unknown as Parameters<typeof PATCH>[0]

        await expect(PATCH(event)).rejects.toMatchObject({ status: 401 })
        expect(request.bodyUsed).toBe(false)
    })
})
