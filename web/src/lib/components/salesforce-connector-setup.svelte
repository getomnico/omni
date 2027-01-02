<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import salesforceLogo from '$lib/images/icons/salesforce.svg'
    import { openConnectorOAuth } from '$lib/oauth/connect'
    import { Input } from '$lib/components/ui/input'
    import { Textarea } from '$lib/components/ui/textarea'
    import * as Tabs from '$lib/components/ui/tabs'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    type AuthMode = 'jwt' | 'token' | 'no-sync'
    let authMode = $state<AuthMode>('jwt')

    // Connected App (JWT) fields
    let consumerKey = $state('')
    let privateKey = $state('')
    let username = $state('')
    let loginUrl = $state('https://login.salesforce.com')

    // Static token fields
    let instanceUrl = $state('')
    let accessToken = $state('')

    // Per-user native-action OAuth fields
    let oauthClientId = $state('')
    let oauthClientSecret = $state('')

    let isSubmitting = $state(false)

    function normalizeUrl(value: string, kind: 'login' | 'instance'): string {
        let normalized = value.trim()
        if (!/^https?:\/\//i.test(normalized)) normalized = `https://${normalized}`
        const parsed = new URL(normalized)
        const host = parsed.hostname.toLowerCase().replace(/\.$/, '')
        const isLoginHost =
            host === 'login.salesforce.com' ||
            host === 'test.salesforce.com' ||
            host.endsWith('.my.salesforce.com') ||
            host.endsWith('.sandbox.my.salesforce.com')
        const isInstanceHost = host.endsWith('.salesforce.com') || host.endsWith('.force.com')
        if (
            parsed.protocol !== 'https:' ||
            parsed.username ||
            parsed.password ||
            parsed.port ||
            parsed.search ||
            parsed.hash ||
            (parsed.pathname !== '/' && parsed.pathname !== '') ||
            (kind === 'login' ? !isLoginHost : !isInstanceHost)
        ) {
            throw new Error(`Invalid Salesforce ${kind} URL`)
        }
        return parsed.origin
    }

    async function handleSubmit() {
        isSubmitting = true
        try {
            const normalizedInstance = instanceUrl.trim()
                ? normalizeUrl(instanceUrl, 'instance')
                : null
            const normalizedLogin = normalizeUrl(loginUrl, 'login')
            const sourceConfig: Record<string, unknown> = {
                login_url: normalizedLogin,
            }
            if (normalizedInstance) {
                sourceConfig.instance_url = normalizedInstance
            }

            let credentials: Record<string, string> | null = null
            let authType: AuthType | null = null

            if (authMode === 'jwt') {
                if (!normalizedInstance) {
                    throw new Error('Instance URL is required to bind Salesforce OAuth to this org')
                }
                if (!consumerKey.trim() || !privateKey.trim() || !username.trim()) {
                    throw new Error(
                        'Consumer Key, Private Key and Username are required for Connected App auth',
                    )
                }
                authType = AuthType.JWT
                credentials = {
                    client_id: consumerKey.trim(),
                    private_key: privateKey,
                    username: username.trim(),
                    login_url: normalizedLogin,
                }
                credentials.instance_url = normalizedInstance
            } else if (authMode === 'token') {
                if (!normalizedInstance || !accessToken.trim()) {
                    throw new Error('Instance URL and Access Token are required')
                }
                authType = AuthType.BEARER_TOKEN
                credentials = {
                    access_token: accessToken,
                    instance_url: normalizedInstance,
                }
            } else {
                if (!oauthClientId.trim() || !oauthClientSecret.trim()) {
                    throw new Error('Client ID and Client Secret are required for no-sync setup')
                }
                sourceConfig.sync_enabled = false
            }

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Salesforce',
                    sourceType: 'salesforce',
                    config: sourceConfig,
                    isActive: authMode === 'no-sync',
                }),
            })

            if (!sourceResponse.ok) {
                const body = await sourceResponse.json().catch(() => null)
                throw new Error(body?.message || 'Failed to create Salesforce source')
            }

            const source: unknown = await sourceResponse.json()
            if (
                !source ||
                typeof source !== 'object' ||
                !('id' in source) ||
                typeof source.id !== 'string'
            ) {
                throw new Error('Salesforce source response did not include an id')
            }

            if (authMode === 'no-sync') {
                const oauthConfigResponse = await fetch('/api/connector-configs', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        provider: `salesforce:${source.id}`,
                        config: {
                            oauth_client_id: oauthClientId.trim(),
                            oauth_client_secret: oauthClientSecret.trim(),
                        },
                    }),
                })
                if (!oauthConfigResponse.ok) {
                    await fetch(`/api/sources/${source.id}`, { method: 'DELETE' }).catch(
                        () => undefined,
                    )
                    const body = await oauthConfigResponse.json().catch(() => null)
                    throw new Error(body?.message || 'Failed to save Salesforce OAuth client')
                }

                toast.success('Salesforce native actions configured. Authorize this org.')
                const returnTo = encodeURIComponent(
                    `/admin/settings/integrations/salesforce/${source.id}`,
                )
                void openConnectorOAuth(
                    `/api/oauth/start?source_id=${source.id}&flow=user_read&return_to=${returnTo}`,
                    (url) => (window.location.href = url),
                )
                return
            }

            if (!authType || !credentials) {
                throw new Error('Salesforce sync credentials are incomplete')
            }
            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: 'salesforce',
                    activate: true,
                    authType,
                    credentials,
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error('Failed to create Salesforce service credentials')
            }

            toast.success('Salesforce connected successfully!')

            consumerKey = ''
            privateKey = ''
            username = ''
            loginUrl = 'https://login.salesforce.com'
            instanceUrl = ''
            accessToken = ''
            oauthClientId = ''
            oauthClientSecret = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: unknown) {
            console.error('Error setting up Salesforce:', error)
            toast.error(error instanceof Error ? error.message : 'Failed to set up Salesforce')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        consumerKey = ''
        privateKey = ''
        username = ''
        loginUrl = 'https://login.salesforce.com'
        instanceUrl = ''
        accessToken = ''
        oauthClientId = ''
        oauthClientSecret = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Salesforce"
    logo={salesforceLogo}
    guide="salesforce"
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Choose how to connect">
        <div class="space-y-3">
            <Tabs.Root bind:value={authMode}>
                <Tabs.List aria-label="Salesforce authentication mode">
                    <Tabs.Trigger value="jwt" class="cursor-pointer"
                        >External Client App</Tabs.Trigger>
                    <Tabs.Trigger value="token" class="cursor-pointer">Access token</Tabs.Trigger>
                    <Tabs.Trigger value="no-sync" class="cursor-pointer">Actions only</Tabs.Trigger>
                </Tabs.List>
            </Tabs.Root>
            <p class="text-muted-foreground text-sm">
                {#if authMode === 'jwt'}
                    Syncs Salesforce records. Needs an External Client App with the JWT bearer flow.
                {:else if authMode === 'token'}
                    For quick trials only. The token expires after a few hours.
                {:else}
                    Omni does not sync records. Each person signs in to Salesforce to use its
                    actions.
                {/if}
            </p>
            {#if authMode !== 'no-sync'}
                <p class="text-muted-foreground text-sm">
                    Per-user native actions require an External Client App. Configure it after
                    adding the source, under Integrations, OAuth apps.
                </p>
            {/if}
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            {#if authMode === 'jwt'}
                <Field
                    label="Consumer key"
                    id="consumer-key"
                    help="The client ID of the External Client App.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="consumer-key"
                            bind:value={consumerKey}
                            placeholder="3MVG9..."
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field
                    label="Private key (PEM)"
                    id="private-key"
                    help="The key that matches the app's certificate.">
                    {#snippet children({ describedBy, invalid })}
                        <Textarea
                            id="private-key"
                            bind:value={privateKey}
                            placeholder="-----BEGIN PRIVATE KEY-----..."
                            rows={5}
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field label="Username" id="username" help="The Salesforce user the app acts as.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="username"
                            bind:value={username}
                            placeholder="you@yourorg.com"
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field
                    label="Login URL"
                    id="login-url"
                    help="For a sandbox, use https://test.salesforce.com.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="login-url"
                            bind:value={loginUrl}
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field label="Instance URL" id="instance-url">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="instance-url"
                            bind:value={instanceUrl}
                            placeholder="https://yourorg-dev-ed.my.salesforce.com"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
            {:else if authMode === 'token'}
                <Field label="Instance URL" id="instance-url-token">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="instance-url-token"
                            bind:value={instanceUrl}
                            placeholder="https://yourorg.salesforce.com"
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field label="Access token" id="access-token">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="access-token"
                            bind:value={accessToken}
                            placeholder="Your Salesforce access token"
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
            {:else}
                <Field label="Client ID" id="oauth-client-id">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="oauth-client-id"
                            bind:value={oauthClientId}
                            placeholder="External Client App consumer key"
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field label="Client secret" id="oauth-client-secret">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="oauth-client-secret"
                            bind:value={oauthClientSecret}
                            placeholder="External Client App consumer secret"
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
                <Field
                    label="Login URL"
                    id="oauth-login-url"
                    help="For a sandbox, use https://test.salesforce.com.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="oauth-login-url"
                            bind:value={loginUrl}
                            aria-describedby={describedBy}
                            aria-invalid={invalid}
                            required />
                    {/snippet}
                </Field>
            {/if}
        </div>
    </Section>
</ConnectorSheet>
