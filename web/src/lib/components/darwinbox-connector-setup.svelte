<script lang="ts">
    import { ConnectorSheet, Field, Section } from '$lib/components/app'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import darwinboxLogo from '$lib/images/icons/darwinbox.jpg'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import { AuthType } from '$lib/types'
    import { buildDarwinboxConfig, extractApiError } from '$lib/darwinbox-config'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()

    type DarwinboxAuthMode = 'basic' | 'client_credentials' | 'dynamic_token'
    type DarwinboxGrantType = 'authorization_code' | 'refresh_token'

    let baseUrl = $state('')
    let authMode = $state<DarwinboxAuthMode>('basic')
    let username = $state('')
    let password = $state('')
    let apiKey = $state('')
    let clientId = $state('')
    let clientSecret = $state('')
    let grantType = $state<DarwinboxGrantType>('refresh_token')
    let authorizationCode = $state('')
    let refreshToken = $state('')
    let datasetKey = $state('')
    let readOnly = $state(true)
    let participantEmails = $state('')
    let isSubmitting = $state(false)

    async function handleSubmit() {
        isSubmitting = true
        try {
            if (!baseUrl.trim()) throw new Error('Darwinbox base URL is required')
            if (authMode === 'basic') {
                if (!username.trim()) throw new Error('Username is required')
                if (!password.trim()) throw new Error('Password is required')
                if (!apiKey.trim()) throw new Error('API key is required for Basic auth')
            } else {
                if (!clientId.trim()) throw new Error('Client ID is required')
                if (!clientSecret.trim()) throw new Error('Client secret is required')
                if (
                    authMode === 'dynamic_token' &&
                    grantType === 'authorization_code' &&
                    !authorizationCode.trim()
                ) {
                    throw new Error('Authorization code is required')
                }
                if (
                    authMode === 'dynamic_token' &&
                    grantType === 'refresh_token' &&
                    !refreshToken.trim()
                ) {
                    throw new Error('Refresh token is required')
                }
            }
            if (!datasetKey.trim()) throw new Error('Dataset key is required')
            const participants = participantEmails
                .split(',')
                .map((v) => v.trim().toLowerCase())
                .filter(Boolean)
            const config = buildDarwinboxConfig({
                baseUrl,
                readOnly,
                participantMode: participants.length > 0 ? 'allowlist' : 'all',
                participantEmails: participants,
            })

            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Darwinbox',
                    sourceType: 'darwinbox',
                    isActive: true,
                    config,
                }),
            })

            if (!sourceResponse.ok)
                throw new Error(
                    await extractApiError(sourceResponse, 'Failed to create Darwinbox source'),
                )
            const source = await sourceResponse.json()

            const credentials =
                authMode === 'basic'
                    ? {
                          auth_type: 'basic',
                          username,
                          password,
                          api_key: apiKey,
                          dataset_key: datasetKey,
                      }
                    : authMode === 'client_credentials'
                      ? {
                            auth_type: 'client_credentials',
                            client_id: clientId,
                            client_secret: clientSecret,
                            api_key: apiKey.trim() || null,
                            dataset_key: datasetKey,
                        }
                      : {
                            auth_type: 'dynamic_token',
                            client_id: clientId,
                            client_secret: clientSecret,
                            grant_type: grantType,
                            code: grantType === 'authorization_code' ? authorizationCode : null,
                            refresh_token: grantType === 'refresh_token' ? refreshToken : null,
                            api_key: apiKey.trim() || null,
                            dataset_key: datasetKey,
                        }

            const credentialsResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: 'darwinbox',
                    authType: authMode === 'basic' ? AuthType.BASIC_AUTH : AuthType.OAUTH,
                    credentials,
                }),
            })

            if (!credentialsResponse.ok) {
                throw new Error(
                    await extractApiError(
                        credentialsResponse,
                        'Failed to save Darwinbox credentials',
                    ),
                )
            }

            toast.success('Darwinbox source created')
            onSuccess?.()
        } catch (e) {
            toast.error(e instanceof Error ? e.message : 'Failed to create Darwinbox source')
        } finally {
            isSubmitting = false
        }
    }

    function reset() {
        baseUrl = ''
        authMode = 'basic'
        username = ''
        password = ''
        apiKey = ''
        clientId = ''
        clientSecret = ''
        grantType = 'refresh_token'
        authorizationCode = ''
        refreshToken = ''
        datasetKey = ''
        readOnly = true
        participantEmails = ''
        isSubmitting = false
    }

    function handleCancel() {
        reset()
        onCancel?.()
    }

    function authModeLabel(mode: DarwinboxAuthMode): string {
        switch (mode) {
            case 'basic':
                return 'Basic auth + API key'
            case 'client_credentials':
                return 'OAuth2 client credentials'
            case 'dynamic_token':
                return 'Legacy dynamic token'
        }
    }

    function grantTypeLabel(type: DarwinboxGrantType): string {
        switch (type) {
            case 'refresh_token':
                return 'Refresh token'
            case 'authorization_code':
                return 'Authorization code'
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Darwinbox"
    logo={darwinboxLogo}
    description="Syncs the employee directory and organization data. The dataset key controls which users and fields the API can access."
    submitLabel="Add source"
    submitting={isSubmitting}
    onSubmit={handleSubmit}
    onCancel={handleCancel}>
    <Section title="1. Choose how to authenticate">
        <div class="space-y-4">
            <Field label="Darwinbox base URL" id="darwinbox-url">
                {#snippet children({ describedBy })}
                    <Input
                        id="darwinbox-url"
                        bind:value={baseUrl}
                        placeholder="https://acme.darwinbox.in"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
            <Field
                label="Authentication mode"
                id="darwinbox-auth-mode"
                help="Basic auth requires the Darwinbox API username, password and API key. Token modes use client credentials and only require an API key if your tenant expects it.">
                {#snippet children({ describedBy })}
                    <Select.Root type="single" bind:value={authMode}>
                        <Select.Trigger
                            id="darwinbox-auth-mode"
                            class="w-full"
                            aria-describedby={describedBy}>
                            {authModeLabel(authMode)}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="basic">Basic auth + API key</Select.Item>
                            <Select.Item value="client_credentials"
                                >OAuth2 client credentials</Select.Item>
                            <Select.Item value="dynamic_token">Legacy dynamic token</Select.Item>
                        </Select.Content>
                    </Select.Root>
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="2. Paste credentials">
        <div class="space-y-4">
            {#if authMode === 'basic'}
                <Field label="API username" id="darwinbox-username">
                    {#snippet children({ describedBy })}
                        <Input
                            id="darwinbox-username"
                            bind:value={username}
                            aria-describedby={describedBy}
                            required />
                    {/snippet}
                </Field>
                <Field label="API password" id="darwinbox-password">
                    {#snippet children({ describedBy })}
                        <Input
                            id="darwinbox-password"
                            bind:value={password}
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            required />
                    {/snippet}
                </Field>
            {:else}
                <Field label="Client ID" id="darwinbox-client-id">
                    {#snippet children({ describedBy })}
                        <Input
                            id="darwinbox-client-id"
                            bind:value={clientId}
                            aria-describedby={describedBy}
                            required />
                    {/snippet}
                </Field>
                <Field label="Client secret" id="darwinbox-client-secret">
                    {#snippet children({ describedBy })}
                        <Input
                            id="darwinbox-client-secret"
                            bind:value={clientSecret}
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            required />
                    {/snippet}
                </Field>
                {#if authMode === 'dynamic_token'}
                    <Field label="Grant type" id="darwinbox-grant-type">
                        {#snippet children({ describedBy })}
                            <Select.Root type="single" bind:value={grantType}>
                                <Select.Trigger
                                    id="darwinbox-grant-type"
                                    class="w-full"
                                    aria-describedby={describedBy}>
                                    {grantTypeLabel(grantType)}
                                </Select.Trigger>
                                <Select.Content>
                                    <Select.Item value="refresh_token">Refresh token</Select.Item>
                                    <Select.Item value="authorization_code"
                                        >Authorization code</Select.Item>
                                </Select.Content>
                            </Select.Root>
                        {/snippet}
                    </Field>
                    {#if grantType === 'refresh_token'}
                        <Field label="Refresh token" id="darwinbox-refresh-token">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="darwinbox-refresh-token"
                                    bind:value={refreshToken}
                                    type="password"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    required />
                            {/snippet}
                        </Field>
                    {:else}
                        <Field label="Authorization code" id="darwinbox-authorization-code">
                            {#snippet children({ describedBy })}
                                <Input
                                    id="darwinbox-authorization-code"
                                    bind:value={authorizationCode}
                                    type="password"
                                    autocomplete="off"
                                    aria-describedby={describedBy}
                                    required />
                            {/snippet}
                        </Field>
                    {/if}
                {/if}
            {/if}
            <Field label="API key" id="darwinbox-api-key" optional={authMode !== 'basic'}>
                {#snippet children({ describedBy })}
                    <Input
                        id="darwinbox-api-key"
                        bind:value={apiKey}
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            <Field label="Dataset key" id="darwinbox-dataset-key">
                {#snippet children({ describedBy })}
                    <Input
                        id="darwinbox-dataset-key"
                        bind:value={datasetKey}
                        type="password"
                        autocomplete="off"
                        aria-describedby={describedBy}
                        required />
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="3. Set access controls">
        <div class="space-y-4">
            <div class="flex items-center gap-2">
                <Checkbox id="darwinbox-read-only" bind:checked={readOnly} />
                <label for="darwinbox-read-only" class="text-sm">
                    Read-only mode (prevents all mutations)
                </label>
            </div>
            <Field
                label="Approved action participant emails"
                id="darwinbox-participants"
                optional
                help="Leave empty to let every authenticated organization member invoke Darwinbox actions.">
                {#snippet children({ describedBy })}
                    <Input
                        id="darwinbox-participants"
                        bind:value={participantEmails}
                        placeholder="user1@example.com, user2@example.com"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>
</ConnectorSheet>
