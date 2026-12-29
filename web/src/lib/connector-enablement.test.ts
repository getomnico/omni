import { describe, expect, it } from 'vitest'
import { enabledConnectorsLine } from './connector-enablement'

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
