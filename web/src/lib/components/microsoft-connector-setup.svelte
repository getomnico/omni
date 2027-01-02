<script lang="ts">
    import { ConnectorSheet, CopyField, Field, Section } from '$lib/components/app'
    import { Input } from '$lib/components/ui/input'
    import microsoftLogo from '$lib/images/icons/microsoft.svg'
    import { AuthType } from '$lib/types'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        oauthRedirectUri?: string
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, oauthRedirectUri = '', onSuccess, onCancel }: Props = $props()

    let tenantId = $state('')
    let clientId = $state('')
    let clientSecret = $state('')
    let isSubmitting = $state(false)

    const microsoftSources = [
        { name: 'OneDrive', sourceType: 'one_drive' },
        { name: 'Outlook', sourceType: 'outlook' },
        { name: 'Outlook Calendar', sourceType: 'outlook_calendar' },
        { name: 'SharePoint', sourceType: 'share_point' },
        { name: 'Teams', sourceType: 'ms_teams' },
    ] as const

    async function createSourceWithCredentials(
        name: string,
        sourceType: string,
        credentials: Record<string, string>,
    ) {
        const sourceResponse = await fetch('/api/sources', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                scope: 'org',
                name,
                sourceType,
                config: {},
            }),
        })

        if (!sourceResponse.ok) {
            throw new Error(`Failed to create ${name} source`)
        }

        const source = await sourceResponse.json()

        const credentialsResponse = await fetch('/api/service-credentials', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                sourceId: source.id,
                provider: 'microsoft',
                authType: AuthType.BEARER_TOKEN,
                credentials,
            }),
        })

        if (!credentialsResponse.ok) {
            throw new Error(`Failed to create ${name} service credentials`)
        }
    }

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!tenantId.trim()) {
                throw new Error('Tenant ID is required')
            }
            if (!clientId.trim()) {
                throw new Error('Application (Client) ID is required')
            }
            if (!clientSecret.trim()) {
                throw new Error('Client Secret is required')
            }

            const trimmedTenant = tenantId.trim()
            const trimmedClientId = clientId.trim()
            const trimmedClientSecret = clientSecret.trim()

            const credentials = {
                tenant_id: trimmedTenant,
                client_id: trimmedClientId,
                client_secret: trimmedClientSecret,
            }

            for (const { name, sourceType } of microsoftSources) {
                await createSourceWithCredentials(name, sourceType, credentials)
            }

            // Same Azure AD app registration powers both flows: the per-source
            // app-only credentials above, and the per-user OAuth flow that
            // reads from connector_configs. Materialize tenant-specific
            // endpoints here so the generic OAuth client doesn't need to do
            // any string substitution.
            const oauthConfigResponse = await fetch('/api/connector-configs', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    provider: 'microsoft',
                    config: {
                        oauth_client_id: trimmedClientId,
                        oauth_client_secret: trimmedClientSecret,
                        oauth_auth_endpoint: `https://login.microsoftonline.com/${trimmedTenant}/oauth2/v2.0/authorize`,
                        oauth_token_endpoint: `https://login.microsoftonline.com/${trimmedTenant}/oauth2/v2.0/token`,
                    },
                }),
            })

            if (!oauthConfigResponse.ok) {
                throw new Error('Failed to save Microsoft OAuth configuration')
            }

            toast.success('Microsoft 365 added')

            tenantId = ''
            clientId = ''
            clientSecret = ''

            if (onSuccess) {
                onSuccess()
            }
        } catch (error: any) {
            console.error('Error setting up Microsoft 365:', error)
            toast.error(error.message || 'Failed to set up Microsoft 365')
        } finally {
            isSubmitting = false
        }
    }

    function handleCancel() {
        tenantId = ''
        clientId = ''
        clientSecret = ''
        if (onCancel) {
            onCancel()
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Microsoft 365"
    logo={microsoftLogo}
    guide="microsoft365"
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Register the app">
        <div class="space-y-4">
            <p class="text-muted-foreground text-sm">
                Register an app in Microsoft Entra, then grant admin consent for its permissions.
            </p>
            {#if oauthRedirectUri}
                <Field label="Redirect URI" id="ms-redirect-uri">
                    <CopyField id="ms-redirect-uri" value={oauthRedirectUri} label="redirect URI" />
                </Field>
            {/if}
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="Tenant ID" id="ms-tenant-id">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="ms-tenant-id"
                        bind:value={tenantId}
                        placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
            <Field label="Application (client) ID" id="ms-client-id">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="ms-client-id"
                        bind:value={clientId}
                        placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
            <Field label="Client secret" id="ms-client-secret">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="ms-client-secret"
                        bind:value={clientSecret}
                        type="password"
                        autocomplete="off"
                        placeholder="Enter your client secret"
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required />
                {/snippet}
            </Field>
        </div>
    </Section>
</ConnectorSheet>
