<script lang="ts">
    import {
        ConnectorSheet,
        CopyField,
        DescriptionItem,
        DescriptionList,
        Field,
        Section,
    } from '$lib/components/app'
    import { Input } from '$lib/components/ui/input'
    import { toast } from 'svelte-sonner'
    import { invalidateAll } from '$app/navigation'

    interface Props {
        open: boolean
        provider: string
        displayName: string
        configured?: boolean
        registrationRequiresInitialAccessToken?: boolean
        config?: Record<string, unknown>
        redirectUri?: string
        scopes?: string[]
        onSaved?: () => void
        onCancel?: () => void
    }

    let {
        open = false,
        provider,
        displayName,
        configured = false,
        registrationRequiresInitialAccessToken = false,
        config = {},
        redirectUri,
        scopes = [],
        onSaved,
        onCancel,
    }: Props = $props()

    let clientIdOverride = $state<string | null>(null)
    let clientSecret = $state('')
    let registrationInitialAccessToken = $state('')
    let isSaving = $state(false)

    const requiresInitialAccessToken = $derived(registrationRequiresInitialAccessToken)
    const savedClientId = $derived(
        open && typeof config.oauth_client_id === 'string' ? config.oauth_client_id : '',
    )
    const clientId = $derived(clientIdOverride ?? savedClientId)

    async function save() {
        if (
            !clientId.trim() &&
            !(requiresInitialAccessToken && registrationInitialAccessToken.trim())
        ) {
            toast.error(
                `Client ID is required unless ${displayName} dynamic registration is configured`,
            )
            return
        }
        if (
            !configured &&
            !clientSecret.trim() &&
            !(requiresInitialAccessToken && registrationInitialAccessToken.trim())
        ) {
            toast.error(
                `Client secret is required unless ${displayName} dynamic registration is configured`,
            )
            return
        }

        isSaving = true
        try {
            const nextConfig: Record<string, unknown> = { ...config }
            delete nextConfig.oauth_client_secret
            delete nextConfig.oauth_registration_initial_access_token
            if (clientId.trim()) nextConfig.oauth_client_id = clientId.trim()
            else delete nextConfig.oauth_client_id
            if (clientSecret.trim()) {
                nextConfig.oauth_client_secret = clientSecret.trim()
            }
            if (registrationInitialAccessToken.trim()) {
                nextConfig.oauth_registration_initial_access_token =
                    registrationInitialAccessToken.trim()
            }

            const response = await fetch('/api/connector-configs', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ provider, config: nextConfig }),
            })

            if (!response.ok) {
                const body = await response.json().catch(() => null)
                throw new Error(body?.message || 'Failed to save OAuth client')
            }

            toast.success(`${displayName} OAuth client saved`)
            await invalidateAll()
            onSaved?.()
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Failed to save OAuth client')
        } finally {
            isSaving = false
        }
    }

    function cancel() {
        clientIdOverride = null
        clientSecret = ''
        registrationInitialAccessToken = ''
        onCancel?.()
    }
</script>

<ConnectorSheet
    {open}
    title={`${configured ? 'Edit' : 'Add'} ${displayName} OAuth app`}
    submitLabel={configured ? 'Save changes' : 'Add OAuth app'}
    submitting={isSaving}
    onSubmit={save}
    onCancel={cancel}>
    <Section title="1. Register the app">
        <div class="text-muted-foreground space-y-3 text-sm">
            {#if provider === 'google'}
                <p>
                    In Google Cloud, set up the OAuth consent screen with user type
                    <strong class="text-foreground">Internal</strong>. Internal apps are limited to
                    your Google Workspace and don't need Google's app verification. Then create an
                    OAuth client of type Web application.
                </p>
            {:else}
                <p>Create an OAuth app with {displayName}, then paste its credentials below.</p>
            {/if}
        </div>
        <div class="mt-4 space-y-4">
            {#if redirectUri}
                <Field label="Redirect URI" id="oauth-redirect-uri">
                    {#snippet children()}
                        <CopyField
                            id="oauth-redirect-uri"
                            value={redirectUri}
                            label="redirect URI" />
                    {/snippet}
                </Field>
            {/if}
            {#if scopes.length > 0}
                <DescriptionList>
                    <DescriptionItem label="Scopes">
                        <span class="font-mono text-xs break-all">{scopes.join(', ')}</span>
                    </DescriptionItem>
                </DescriptionList>
            {/if}
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            <Field label="Client ID" id="oauth-client-id">
                {#snippet children({ describedBy })}
                    <Input
                        id="oauth-client-id"
                        value={clientId}
                        class="font-mono"
                        oninput={(event) =>
                            (clientIdOverride = (event.currentTarget as HTMLInputElement).value)}
                        placeholder={`${displayName} client ID`}
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            {#if requiresInitialAccessToken}
                <Field
                    label="Initial access token"
                    id="oauth-registration-token"
                    optional
                    help="Needed only for dynamic client registration. Leave blank when you use a pre-created OAuth client.">
                    {#snippet children({ describedBy })}
                        <Input
                            id="oauth-registration-token"
                            type="password"
                            bind:value={registrationInitialAccessToken}
                            autocomplete="off"
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
            {/if}
            <Field
                label="Client secret"
                id="oauth-client-secret"
                help={configured
                    ? 'Stored encrypted and never shown. Leave blank to keep it, or enter a new one to replace it.'
                    : 'Stored encrypted. Omni never shows it again.'}>
                {#snippet children({ describedBy })}
                    <Input
                        id="oauth-client-secret"
                        type="password"
                        bind:value={clientSecret}
                        autocomplete="off"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>
</ConnectorSheet>
