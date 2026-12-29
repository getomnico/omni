import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it, vi } from 'vitest'

const { env } = vi.hoisted(() => ({
    env: {
        DATABASE_HOST: 'postgres',
        DATABASE_NAME: 'omni',
        DATABASE_USERNAME: 'admin',
        DATABASE_PASSWORD: 'admin-password',
        REDIS_URL: 'redis://redis:6379',
        SEARCHER_URL: 'http://searcher',
        INDEXER_URL: 'http://indexer',
        AI_SERVICE_URL: 'http://ai',
        CONNECTOR_MANAGER_URL: 'http://connector-manager',
        APP_URL: 'http://localhost',
    } as Record<string, string | undefined>,
}))
vi.unmock('$lib/server/config')
vi.mock('$env/dynamic/private', () => ({ env }))

import { constructDatabaseUrl } from './config'

describe('constructDatabaseUrl', () => {
    it('uses the login from the environment, or else the one that the migrator saved', () => {
        const dir = mkdtempSync(join(tmpdir(), 'database-login-'))
        writeFileSync(join(dir, 'DATABASE_USERNAME'), 'omni_service')
        writeFileSync(join(dir, 'DATABASE_PASSWORD'), 'p@ss\n')
        env.DATABASE_LOGIN_DIR = dir
        expect(constructDatabaseUrl()).toBe('postgresql://admin:admin-password@postgres:5432/omni')

        // Compose passes unset variables as empty ones.
        env.DATABASE_USERNAME = ''
        env.DATABASE_PASSWORD = undefined
        expect(constructDatabaseUrl()).toBe('postgresql://omni_service:p%40ss@postgres:5432/omni')

        writeFileSync(join(dir, 'DATABASE_PASSWORD'), '')
        expect(() => constructDatabaseUrl()).toThrow('DATABASE_PASSWORD')
    })
})
