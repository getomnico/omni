import { describe, expect, it } from 'vitest'
import { enabledConnectorsLine, needsEnabling } from './connector-enablement'

describe('enabledConnectorsLine', () => {
    it('keeps the connectors that are already on', () => {
        expect(enabledConnectorsLine(['web'], 'notion')).toBe('ENABLED_CONNECTORS=web,notion')
    })

    it('uses the Compose profile name and lists it once', () => {
        expect(enabledConnectorsLine(['paperless'], 'paperless_ngx')).toBe(
            'ENABLED_CONNECTORS=paperless',
        )
    })
})

describe('needsEnabling', () => {
    const stopped = { running: false }

    it('asks for a stopped connector to be enabled', () => {
        expect(needsEnabling(stopped, { startsOnDemand: false, composeConnectors: null })).toBe(
            true,
        )
    })

    it('never does where connectors start on demand', () => {
        expect(needsEnabling(stopped, { startsOnDemand: true, composeConnectors: null })).toBe(
            false,
        )
    })
})
