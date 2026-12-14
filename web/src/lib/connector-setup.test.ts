import { describe, expect, it } from 'vitest'
import { AccessMode } from '$lib/types'
import {
    coveredSourceTypes,
    describeConnector,
    individualConnectBlock,
    orgSourceCoversUser,
    type ConnectorManifestEntry,
    type CoverageSource,
} from './connector-setup'

const googleOAuth = {
    provider: 'google',
    identity_scopes: ['openid', 'email'],
    scopes: {
        google_drive: { read: ['drive.readonly'] },
        gmail: { read: ['gmail.readonly'] },
    },
}

function googleEntries(modes: AccessMode[]): ConnectorManifestEntry[] {
    return ['google_drive', 'gmail', 'google_chat'].map((source_type) => ({
        source_type,
        manifest: {
            connector_id: 'google',
            display_name: 'Google Workspace',
            access_modes: modes,
            oauth: googleOAuth,
        },
    }))
}

function orgSource(overrides: Partial<CoverageSource> = {}): CoverageSource {
    return {
        sourceType: 'google_drive',
        scope: 'org',
        isActive: true,
        isDeleted: false,
        userFilterMode: 'all',
        userWhitelist: [],
        userBlacklist: [],
        ...overrides,
    }
}

describe('what a connector offers', () => {
    it('offers both ways when the connector declares both modes', () => {
        const info = describeConnector(
            'google',
            googleEntries([AccessMode.ORG_WIDE, AccessMode.PER_USER]),
        )
        expect(info.org.available).toBe(true)
        expect(info.individual.available).toBe(true)
        expect(info.personalSourceTypes).toEqual(['google_drive', 'gmail'])
        expect(info.oauthScopes).toEqual(['openid', 'email', 'drive.readonly', 'gmail.readonly'])
    })

    it('greys out the organization option when it is turned off', () => {
        const info = describeConnector('google', googleEntries([AccessMode.PER_USER]))
        expect(info.org).toEqual({
            available: false,
            reason: 'Organization-wide setup is turned off for this workspace.',
        })
        expect(info.individual.available).toBe(true)
    })

    it('keeps existing connectors organization-only until they declare per_user', () => {
        const info = describeConnector('slack', [
            {
                source_type: 'slack',
                manifest: { connector_id: 'slack', display_name: 'Slack', access_modes: [] },
            },
        ])
        expect(info.org.available).toBe(true)
        expect(info.individual).toEqual({
            available: false,
            reason: "Slack doesn't support individual connections yet.",
        })
    })

    it('needs an OAuth manifest for individual connections', () => {
        const info = describeConnector('x', [
            {
                source_type: 'x',
                manifest: {
                    connector_id: 'x',
                    display_name: 'X',
                    access_modes: [AccessMode.PER_USER],
                },
            },
        ])
        expect(info.individual.available).toBe(false)
    })
})

describe('coverage by the organization filter', () => {
    it('covers everyone when the filter is off', () => {
        expect(orgSourceCoversUser(orgSource(), 'a@acme.com')).toBe(true)
    })

    it('covers only whitelisted people, ignoring case', () => {
        const source = orgSource({ userFilterMode: 'whitelist', userWhitelist: ['A@acme.com'] })
        expect(orgSourceCoversUser(source, 'a@ACME.com')).toBe(true)
        expect(orgSourceCoversUser(source, 'b@acme.com')).toBe(false)
    })

    it('covers everyone except blacklisted people', () => {
        const source = orgSource({ userFilterMode: 'blacklist', userBlacklist: ['b@acme.com'] })
        expect(orgSourceCoversUser(source, 'a@acme.com')).toBe(true)
        expect(orgSourceCoversUser(source, 'b@acme.com')).toBe(false)
    })

    it('reads lists stored as JSON strings', () => {
        const source = orgSource({
            userFilterMode: 'whitelist',
            userWhitelist: '["a@acme.com"]',
        })
        expect(orgSourceCoversUser(source, 'a@acme.com')).toBe(true)
    })

    it('ignores removed, disabled and personal sources', () => {
        expect(orgSourceCoversUser(orgSource({ isDeleted: true }), 'a@acme.com')).toBe(false)
        expect(orgSourceCoversUser(orgSource({ isActive: false }), 'a@acme.com')).toBe(false)
        expect(orgSourceCoversUser(orgSource({ scope: 'user' }), 'a@acme.com')).toBe(false)
    })

    it('works per source type', () => {
        const sources = [orgSource({ sourceType: 'google_drive' })]
        expect(coveredSourceTypes(['google_drive', 'gmail'], sources, 'a@acme.com')).toEqual([
            'google_drive',
        ])
    })
})

describe('starting an individual connection', () => {
    const info = describeConnector(
        'google',
        googleEntries([AccessMode.ORG_WIDE, AccessMode.PER_USER]),
    )
    const base = {
        requestedSourceTypes: ['google_drive'],
        info,
        oauthConfigured: true,
        orgSources: [] as CoverageSource[],
        email: 'a@acme.com',
    }

    it('allows a person who is not covered', () => {
        expect(individualConnectBlock(base)).toBeNull()
    })

    it('blocks when the OAuth app is not configured', () => {
        expect(individualConnectBlock({ ...base, oauthConfigured: false })?.kind).toBe(
            'not_configured',
        )
    })

    it('blocks a person the organization connection covers', () => {
        const block = individualConnectBlock({ ...base, orgSources: [orgSource()] })
        expect(block?.kind).toBe('covered')
    })

    it('allows a person the organization filter leaves out', () => {
        const orgSources = [
            orgSource({ userFilterMode: 'whitelist', userWhitelist: ['b@acme.com'] }),
        ]
        expect(individualConnectBlock({ ...base, orgSources })).toBeNull()
    })

    it('blocks connectors that do not offer individual connections', () => {
        expect(individualConnectBlock({ ...base, info: null })?.kind).toBe('not_offered')
        expect(
            individualConnectBlock({ ...base, requestedSourceTypes: ['google_chat'] })?.kind,
        ).toBe('not_offered')
    })
})
