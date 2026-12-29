import { describe, expect, it } from 'vitest'
import { formatRelativeTime, pluralize, sourceRowState } from './source-status'

const now = new Date('2026-12-15T12:00:00Z')
const base = {
    isActive: true,
    isRevoked: false,
    syncDisabled: false,
    health: 'healthy' as const,
    sync: null,
    documentCount: null,
    noun: 'threads',
    connectorStopped: false,
    startsOnDemand: true,
    createdAt: new Date('2026-12-15T11:00:00Z'),
    now,
}

describe('formatRelativeTime', () => {
    it('uses the largest whole unit', () => {
        expect(formatRelativeTime(new Date('2026-12-15T11:48:00Z'), now)).toBe('12 min ago')
        expect(formatRelativeTime(new Date('2026-12-15T09:00:00Z'), now)).toBe('3 h ago')
        expect(formatRelativeTime(new Date('2026-12-13T12:00:00Z'), now)).toBe('2 days ago')
    })
})

describe('pluralize', () => {
    it('singularises one item', () => {
        expect(pluralize(1, 'documents')).toBe('1 document')
        expect(pluralize(1, 'entries')).toBe('1 entry')
        expect(pluralize(1271, 'documents')).toBe('1,271 documents')
    })
})

describe('sourceRowState', () => {
    it('shows no badge for a healthy source', () => {
        const state = sourceRowState({
            ...base,
            documentCount: 7,
            sync: {
                status: 'completed',
                completedAt: new Date('2026-12-15T11:57:00Z'),
                documentsScanned: 7,
                documentsUpdated: 0,
                errorMessage: null,
            },
        })
        expect(state.badge).toBeNull()
        expect(state.meta).toBe('Synced 3 min ago · 7 threads')
    })

    it('shows one danger badge for a failing source', () => {
        const state = sourceRowState({ ...base, health: 'unhealthy' })
        expect(state.badge?.tone).toBe('danger')
    })

    it('mutes a source paused after it synced', () => {
        const state = sourceRowState({
            ...base,
            isActive: false,
            sync: {
                status: 'completed',
                completedAt: new Date('2026-12-15T11:57:00Z'),
                documentsScanned: 7,
                documentsUpdated: 0,
                errorMessage: null,
            },
        })
        expect(state).toMatchObject({ muted: true, badge: { tone: 'neutral', label: 'Paused' } })
    })

    it('offers to start a source that was never started', () => {
        const state = sourceRowState({
            ...base,
            isActive: false,
            hasSyncChoices: true,
            startsOnDemand: false,
        })
        expect(state).toMatchObject({
            badge: { label: 'Not started' },
            meta: 'Choose what to sync, then start it',
            canStart: true,
        })
    })

    it('puts a stopped connector before a source that was never started', () => {
        const state = sourceRowState({
            ...base,
            isActive: false,
            connectorStopped: true,
            startsOnDemand: false,
        })
        expect(state).toMatchObject({ connectorWait: 'not_running' })
    })

    it('shows a starting source while its connector starts', () => {
        const state = sourceRowState({
            ...base,
            connectorStopped: true,
            createdAt: new Date('2026-12-15T11:58:00Z'),
        })
        expect(state).toMatchObject({
            badge: { tone: 'info', label: 'Starting' },
            connectorWait: 'starting',
        })
    })

    it('says the connector is not running after the grace period', () => {
        const state = sourceRowState({ ...base, connectorStopped: true })
        expect(state).toMatchObject({
            badge: { tone: 'warning', label: 'Not running' },
            connectorWait: 'not_running',
        })
    })

    it('says the connector is not running at once when nothing starts it', () => {
        const state = sourceRowState({
            ...base,
            connectorStopped: true,
            startsOnDemand: false,
            createdAt: new Date('2026-12-15T11:59:00Z'),
        })
        expect(state.connectorWait).toBe('not_running')
    })

    it('keeps the sync state of a source that synced before its connector stopped', () => {
        const state = sourceRowState({
            ...base,
            connectorStopped: true,
            sync: {
                status: 'completed',
                completedAt: new Date('2026-12-15T11:57:00Z'),
                documentsScanned: 7,
                documentsUpdated: 0,
                errorMessage: null,
            },
        })
        expect(state.badge).toBeNull()
    })

    it('leaves a never-started source paused where connectors start on demand', () => {
        const state = sourceRowState({ ...base, isActive: false, startsOnDemand: true })
        expect(state).toMatchObject({ badge: { label: 'Paused' } })
        expect(state.canStart).toBeUndefined()
    })
})
