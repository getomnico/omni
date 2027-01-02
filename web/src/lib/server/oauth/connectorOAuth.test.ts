import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { OAuthStateManager } from './state'
import {
    dynamicRegistrationPayload,
    generateAuthUrlForUserWrite,
    isAutoManagedOAuthProvider,
    isClientConfigComplete,
    getOAuthConfigForSource,
    oauthCredentialExpiry,
    oauthServiceBaseUrl,
    parseOAuthSourceBinding,
    revokeDynamicallyRegisteredClient,
    scopesForExistingSourceUserFlow,
    staleDynamicClientReplacement,
    tokenEndpointAuthMethodForConfig,
    windshiftInternalOrigin,
    type OAuthManifestConfig,
} from './connectorOAuth'

const { redisMock } = vi.hoisted(() => ({
    redisMock: {
        getDel: vi.fn(),
        setEx: vi.fn(),
    },
}))

vi.mock('../redis', () => ({
    getRedisClient: vi.fn().mockResolvedValue(redisMock),
}))

const { validateRemoteMock, fetchRemoteMock } = vi.hoisted(() => ({
    validateRemoteMock: vi.fn(),
    fetchRemoteMock: vi.fn(),
}))

vi.mock('../mcp/client', async (importOriginal) => ({
    ...(await importOriginal()),
    validateRemoteMcpUrlForCredentialUse: validateRemoteMock,
    fetchWithPinnedRemoteMcpDns: fetchRemoteMock,
}))

const { storedCredential } = vi.hoisted(() => ({ storedCredential: vi.fn() }))

vi.mock('../repositories/service-credentials', () => ({
    serviceCredentialsRepository: { getByUserAndSource: storedCredential },
}))
vi.mock('../db/connector-configs', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    getConnectorConfig: vi.fn(async () => ({
        config: { oauth_client_id: 'client', oauth_client_secret: 'secret' },
    })),
}))

const baseManifest: OAuthManifestConfig = {
    provider: 'example',
    auth_endpoint: 'https://example.com/oauth/authorize',
    token_endpoint: 'https://example.com/oauth/token',
    userinfo_endpoint: 'https://example.com/userinfo',
    userinfo_email_field: 'email',
    identity_scopes: [],
    scopes: { example: { read: ['read'], write: ['read', 'write'] } },
    extra_auth_params: {},
    scope_separator: ' ',
    token_endpoint_auth_method: 'client_secret_post',
}

describe('windshiftInternalOrigin', () => {
    const windshiftManifest: OAuthManifestConfig = {
        ...baseManifest,
        provider: 'windshift',
        auth_endpoint: 'https://windshift.example.com/oauth/authorize',
        token_endpoint: 'http://windshift:8080/api/oauth/token',
        userinfo_endpoint: 'http://windshift:8080/api/oauth/userinfo',
        internal_base_url: 'http://windshift:8080/',
    }

    it('returns the exact origin of the manifest internal route', () => {
        expect(windshiftInternalOrigin(windshiftManifest)).toBe('http://windshift:8080')
    })

    it('returns null when no internal route marker is advertised', () => {
        const publicOnly = { ...windshiftManifest }
        delete publicOnly.internal_base_url
        expect(windshiftInternalOrigin(publicOnly)).toBeNull()
    })

    it('returns null for non-windshift providers even with a marker', () => {
        expect(
            windshiftInternalOrigin({ ...baseManifest, internal_base_url: 'http://x:1' }),
        ).toBeNull()
    })

    it('returns null for an invalid internal URL', () => {
        expect(
            windshiftInternalOrigin({ ...windshiftManifest, internal_base_url: 'not a url' }),
        ).toBeNull()
    })
})

describe('OAuth connector helpers', () => {
    it('derives Snowflake account OAuth endpoints when discovery is unavailable', async () => {
        validateRemoteMock.mockImplementation(async (url: string) => url)
        fetchRemoteMock.mockResolvedValue({ ok: false })
        vi.stubGlobal(
            'fetch',
            vi.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    starts_on_demand: false,
                    connectors: [
                        {
                            running: true,
                            source_type: 'snowflake',
                            manifest: {
                                oauth: {
                                    provider: 'snowflake',
                                    auth_endpoint: 'https://login.snowflake.com/oauth/authorize',
                                    token_endpoint:
                                        'https://login.snowflake.com/oauth/token-request',
                                    identity_scopes: ['session:role:all', 'refresh_token'],
                                    scopes: {
                                        snowflake: {
                                            read: ['session:role:all', 'refresh_token'],
                                            write: ['session:role:all', 'refresh_token'],
                                        },
                                    },
                                    issuer_source_config_key: 'oauth_issuer_url',
                                    client_config_provider_template: 'snowflake:{source_id}',
                                    pkce_required: true,
                                    validate_endpoint_urls: true,
                                },
                            },
                        },
                    ],
                }),
            }),
        )

        const config = await getOAuthConfigForSource({
            id: 'source-1',
            sourceType: 'snowflake',
            integrationType: 'connector',
            config: {
                account_url: 'https://acme.snowflakecomputing.com',
                oauth_issuer_url: 'https://acme.snowflakecomputing.com',
            },
        })

        expect(config?.auth_endpoint).toBe('https://acme.snowflakecomputing.com/oauth/authorize')
        expect(config?.token_endpoint).toBe(
            'https://acme.snowflakecomputing.com/oauth/token-request',
        )
        expect(config?.client_config_provider).toBe('snowflake:source-1')
        vi.unstubAllGlobals()
    })

    it('derives credential expiry from expires_in', () => {
        const expiry = oauthCredentialExpiry({ expires_in: 7200 }, 'refresh-token')
        expect(expiry).not.toBeNull()
        const delta = (expiry as Date).getTime() - Date.now()
        expect(delta).toBeGreaterThan(7100 * 1000)
        expect(delta).toBeLessThanOrEqual(7200 * 1000)
    })

    it('derives credential expiry from expires_in even without a refresh token', () => {
        const expiry = oauthCredentialExpiry({ expires_in: 7200 }, null)
        expect(expiry).not.toBeNull()
    })

    it('falls back to the default lifetime only when a refresh token exists', () => {
        const expiry = oauthCredentialExpiry({}, 'refresh-token')
        expect(expiry).not.toBeNull()
        const delta = (expiry as Date).getTime() - Date.now()
        expect(delta).toBeGreaterThan((3600 - 1) * 1000)
        expect(delta).toBeLessThanOrEqual(3600 * 1000)
    })

    it('persists no expiry when expires_in is missing and there is no refresh token', () => {
        expect(oauthCredentialExpiry({}, null)).toBeNull()
        expect(oauthCredentialExpiry({})).toBeNull()
    })

    it('treats a non-positive expires_in as missing', () => {
        const expiry = oauthCredentialExpiry({ expires_in: 0 }, 'refresh-token')
        expect(expiry).not.toBeNull()
        const delta = (expiry as Date).getTime() - Date.now()
        expect(delta).toBeGreaterThan((3600 - 1) * 1000)
    })

    describe('parseOAuthSourceBinding', () => {
        it('returns null for an absent or null binding', () => {
            expect(parseOAuthSourceBinding({})).toBeNull()
            expect(parseOAuthSourceBinding({ source_binding: null })).toBeNull()
        })

        it('returns provider-defined binding fields', () => {
            expect(
                parseOAuthSourceBinding({
                    source_binding: { organization_id: '00D123', instance_url: 'https://x' },
                }),
            ).toEqual({ organization_id: '00D123', instance_url: 'https://x' })
            expect(parseOAuthSourceBinding({ source_binding: { workspace_id: 'ws-1' } })).toEqual({
                workspace_id: 'ws-1',
            })
        })

        it('rejects non-string binding values', () => {
            expect(() =>
                parseOAuthSourceBinding({
                    source_binding: { organization_id: '00D123', read_only: true },
                }),
            ).toThrow('invalid binding field: read_only')
        })

        it('rejects non-string binding values', () => {
            expect(() =>
                parseOAuthSourceBinding({ source_binding: { organization_id: 42 } }),
            ).toThrow('invalid binding field: organization_id')
        })

        it('rejects empty binding field names', () => {
            expect(() => parseOAuthSourceBinding({ source_binding: { '': 'x' } })).toThrow(
                'invalid binding field name',
            )
        })

        it('rejects a malformed response body', () => {
            expect(() => parseOAuthSourceBinding('nope')).toThrow('invalid response')
        })
    })

    beforeEach(() => {
        vi.clearAllMocks()
    })

    it('atomically consumes OAuth state with GETDEL', async () => {
        redisMock.getDel.mockResolvedValueOnce(
            JSON.stringify({ id: 'state-1', state_token: 'state-1', provider: 'example' }),
        )

        await expect(OAuthStateManager.validateAndConsumeState('state-1')).resolves.toMatchObject({
            state_token: 'state-1',
        })
        expect(redisMock.getDel).toHaveBeenCalledOnce()
        expect(redisMock.getDel).toHaveBeenCalledWith('oauth_state:state-1')
    })

    it('infers auto-managed dynamic client registration providers from manifest fields', () => {
        expect(
            isAutoManagedOAuthProvider({
                ...baseManifest,
                registration_endpoint: 'https://example.com/oauth/register',
                token_endpoint_auth_method: 'none',
            }),
        ).toBe(true)

        expect(
            isAutoManagedOAuthProvider({
                ...baseManifest,
                registration_endpoint: 'https://example.com/oauth/register',
                token_endpoint_auth_method: 'client_secret_post',
            }),
        ).toBe(false)
    })

    it('builds provider-specific public-client registration metadata', () => {
        expect(
            dynamicRegistrationPayload(
                'windshift',
                'https://omni.example/api/oauth/callback',
                'mcp:access',
                'none',
                ['authorization_code', 'refresh_token'],
            ),
        ).toEqual({
            client_name: 'Omni Windshift MCP',
            redirect_uris: ['https://omni.example/api/oauth/callback'],
            grant_types: ['authorization_code', 'refresh_token'],
            response_types: ['code'],
            token_endpoint_auth_method: 'none',
            scope: 'mcp:access',
        })

        expect(
            dynamicRegistrationPayload(
                'clickup',
                'https://omni.example/api/oauth/callback',
                'tasks:read',
            ),
        ).toMatchObject({
            client_name: 'Omni ClickUp MCP',
            grant_types: ['authorization_code'],
        })

        expect(
            dynamicRegistrationPayload(
                'atlassian',
                'https://omni.example/api/oauth/callback',
                'read:jira-work',
                'none',
                ['authorization_code', 'refresh_token'],
            ),
        ).toMatchObject({
            client_name: 'Omni Atlassian MCP',
            grant_types: ['authorization_code', 'refresh_token'],
            token_endpoint_auth_method: 'none',
        })
    })

    it('checks configured state based on token endpoint auth method', () => {
        expect(isClientConfigComplete({ oauth_client_id: 'public-client' }, 'none')).toBe(true)
        expect(
            isClientConfigComplete(
                { oauth_client_id: 'confidential-client' },
                'client_secret_post',
            ),
        ).toBe(false)
        expect(
            isClientConfigComplete(
                {
                    oauth_client_id: 'confidential-client',
                    oauth_client_secret: 'secret',
                },
                'client_secret_basic',
            ),
        ).toBe(true)
    })

    it('uses typed stored token endpoint auth methods and falls back safely', () => {
        expect(tokenEndpointAuthMethodForConfig({ oauth_token_endpoint_auth_method: 'none' })).toBe(
            'none',
        )
        expect(
            tokenEndpointAuthMethodForConfig(
                { oauth_token_endpoint_auth_method: 'bogus' },
                { ...baseManifest, token_endpoint_auth_method: 'client_secret_basic' },
            ),
        ).toBe('client_secret_basic')
        expect(tokenEndpointAuthMethodForConfig(undefined, undefined)).toBe('client_secret_post')
    })

    it('derives a deployment base URL from its OAuth authorization endpoint', () => {
        expect(oauthServiceBaseUrl('https://windshift.example/oauth/authorize')).toBe(
            'https://windshift.example',
        )
        expect(
            oauthServiceBaseUrl('https://example.com/windshift/oauth/authorize?prompt=login'),
        ).toBe('https://example.com/windshift')
    })

    it('limits write elevation to the requested connector scopes', () => {
        const config: OAuthManifestConfig = {
            ...baseManifest,
            scopes: {
                windshift: {
                    read: ['mcp:access', 'items:read'],
                    write: ['mcp:access', 'items:read', 'items:write', 'items:delete'],
                },
            },
        }

        expect(
            scopesForExistingSourceUserFlow(config, 'windshift', 'write', ['items:write']),
        ).toEqual(['mcp:access', 'items:read', 'items:write'])
    })

    it('accepts a read scope that an action needs', () => {
        const config: OAuthManifestConfig = {
            ...baseManifest,
            scopes: { files: { read: ['read'], write: ['docs', 'sheets'] } },
        }

        expect(scopesForExistingSourceUserFlow(config, 'files', 'write', ['read'])).toEqual([
            'read',
        ])
    })

    it('rejects requested scopes not declared by the connector', () => {
        expect(() =>
            scopesForExistingSourceUserFlow(baseManifest, 'example', 'write', ['unexpected:write']),
        ).toThrow('Unsupported write scopes')
    })
})

describe('staleDynamicClientReplacement', () => {
    const openRegistration: OAuthManifestConfig = {
        ...baseManifest,
        registration_endpoint: 'https://auth.example.com/register',
        token_endpoint_auth_method: 'none',
    }
    const staleClient = {
        oauth_client_id: 'old-client',
        oauth_dynamic_client_registration: 'true',
        oauth_registration_endpoint: 'https://example.com/v1/register',
    }

    it('leaves manually configured clients alone', () => {
        expect(staleDynamicClientReplacement(openRegistration, { oauth_client_id: 'x' })).toBe(
            'none',
        )
    })

    it('re-registers over a stale public client when registration is open', () => {
        expect(staleDynamicClientReplacement(openRegistration, staleClient)).toBe('none')
    })

    it('revokes a stale client that came with management credentials', () => {
        expect(
            staleDynamicClientReplacement(openRegistration, {
                ...staleClient,
                oauth_registration_client_uri: 'https://auth.example.com/register/old-client',
                oauth_registration_access_token: 'registration-token',
            }),
        ).toBe('revoke')
    })

    it('refuses when registration needs an admin token and the client cannot be revoked', () => {
        expect(
            staleDynamicClientReplacement(
                { ...openRegistration, registration_requires_initial_access_token: true },
                staleClient,
            ),
        ).toBe('refuse')
    })
})

describe('revokeDynamicallyRegisteredClient', () => {
    const registrationConfig = {
        oauth_registration_client_uri:
            'https://login.salesforce.com/services/oauth2/register/abc123',
        oauth_registration_access_token: 'registration-token',
        oauth_registration_endpoint: 'https://login.salesforce.com/services/oauth2/register',
    }

    beforeEach(() => {
        vi.clearAllMocks()
        validateRemoteMock.mockImplementation(async (endpoint: string) => endpoint)
        fetchRemoteMock.mockResolvedValue(new Response(null, { status: 204 }))
    })

    it('does nothing when no registration metadata is stored', async () => {
        expect(await revokeDynamicallyRegisteredClient('salesforce:src-1', {})).toBe(false)
        expect(fetchRemoteMock).not.toHaveBeenCalled()
    })

    it('rejects a non-HTTPS client registration URI', async () => {
        const config = {
            ...registrationConfig,
            oauth_registration_client_uri:
                'http://login.salesforce.com/services/oauth2/register/abc',
        }
        expect(await revokeDynamicallyRegisteredClient('salesforce:src-1', config)).toBe(false)
        expect(fetchRemoteMock).not.toHaveBeenCalled()
    })

    it('rejects a client URI pointing at a different origin than the registration endpoint', async () => {
        const config = {
            ...registrationConfig,
            oauth_registration_client_uri: 'https://evil.example.com/services/oauth2/register/abc',
        }
        expect(await revokeDynamicallyRegisteredClient('salesforce:src-1', config)).toBe(false)
        expect(fetchRemoteMock).not.toHaveBeenCalled()
    })

    it('deletes the registered client with the bearer registration token', async () => {
        expect(
            await revokeDynamicallyRegisteredClient('salesforce:src-1', registrationConfig),
        ).toBe(true)
        expect(fetchRemoteMock).toHaveBeenCalledTimes(1)
        const [url, init] = fetchRemoteMock.mock.calls[0]
        expect(url.toString()).toBe(registrationConfig.oauth_registration_client_uri)
        expect(init.method).toBe('DELETE')
        expect(init.headers.Authorization).toBe('Bearer registration-token')
    })

    it('treats a 404 as already revoked', async () => {
        fetchRemoteMock.mockResolvedValue(new Response(null, { status: 404 }))
        expect(
            await revokeDynamicallyRegisteredClient('salesforce:src-1', registrationConfig),
        ).toBe(true)
    })

    it('fails closed when the provider rejects the deletion', async () => {
        fetchRemoteMock.mockResolvedValue(new Response(null, { status: 500 }))
        expect(
            await revokeDynamicallyRegisteredClient('salesforce:src-1', registrationConfig),
        ).toBe(false)
    })

    it('fails closed when the provider is unreachable', async () => {
        fetchRemoteMock.mockRejectedValue(new Error('network down'))
        expect(
            await revokeDynamicallyRegisteredClient('salesforce:src-1', registrationConfig),
        ).toBe(false)
    })
})

describe('generateAuthUrlForUserWrite', () => {
    afterEach(() => vi.unstubAllGlobals())

    it('asks again for write scopes the user allowed, without requiring them', async () => {
        const oauth = {
            ...baseManifest,
            scopes: { files: { read: ['read'], write: ['docs', 'sheets', 'slides'] } },
        }
        vi.stubGlobal(
            'fetch',
            vi.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    starts_on_demand: false,
                    connectors: [{ running: true, source_type: 'files', manifest: { oauth } }],
                }),
            }),
        )
        storedCredential.mockResolvedValue({
            config: { granted_scopes: ['read', 'docs', 'email'] },
        })

        const { url } = await generateAuthUrlForUserWrite({
            sourceId: 'source-1',
            sourceType: 'files',
            userId: 'user-1',
            requiredScopes: ['sheets'],
        })

        expect(new URL(url).searchParams.get('scope')).toBe('read sheets docs')
        const { metadata } = JSON.parse(redisMock.setEx.mock.calls[0][2])
        expect(metadata.requiredScopes).toEqual(['read', 'sheets'])
        expect(metadata.requestedScopes).toEqual(['read', 'sheets', 'docs'])
    })
})
