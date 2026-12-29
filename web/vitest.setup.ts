import { vi } from 'vitest'

// Tests that check the calls themselves stub fetch, and don't need a real secret.
vi.mock('$lib/server/service-secret', () => ({
    serviceFetch: (url: string | URL, init?: RequestInit) =>
        init === undefined ? fetch(url) : fetch(url, init),
}))
