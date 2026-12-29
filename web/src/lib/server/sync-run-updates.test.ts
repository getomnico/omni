import { expect, it, vi } from 'vitest'

vi.mock('./config.js', () => ({
    // Nothing listens on port 1.
    constructDatabaseUrl: () => 'postgresql://user:pass@127.0.0.1:1/omni',
}))

import { onSyncRunUpdate } from './sync-run-updates.js'

it('leaves no shutdown handlers behind when connecting fails', async () => {
    const before = process.listenerCount('SIGTERM')
    for (let attempt = 0; attempt < 3; attempt++) {
        await expect(onSyncRunUpdate(() => {})).rejects.toThrow('ECONNREFUSED')
    }
    expect(process.listenerCount('SIGTERM')).toBe(before)
})
