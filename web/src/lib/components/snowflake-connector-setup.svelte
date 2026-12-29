<script lang="ts">
    import { ConnectorSheet, Field, InlineAlert, Section } from '$lib/components/app'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import { Textarea } from '$lib/components/ui/textarea'
    import snowflakeLogo from '$lib/images/icons/snowflake.svg'
    import { openConnectorOAuth } from '$lib/oauth/connect'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import { toast } from 'svelte-sonner'

    interface Props {
        open: boolean
        onSuccess?: () => void
        onCancel?: () => void
    }

    let { open = false, onSuccess, onCancel }: Props = $props()
    let accountUrl = $state('')
    let warehouse = $state('')
    let role = $state('')
    let databases = $state('')
    let privateKey = $state('')
    let username = $state('')
    let privateKeyPassphrase = $state('')
    let mcpEndpoint = $state('')
    let mcpClientId = $state('')
    let mcpClientSecret = $state('')
    let mcpEnabled = $state(false)
    let writeToolsEnabled = $state(false)
    let readOnly = $state(true)
    let syncEnabled = $state(true)
    let submitting = $state(false)

    function httpsOrigin(value: string, label: string): string {
        const parsed = new URL(value.trim())
        if (
            parsed.protocol !== 'https:' ||
            parsed.username ||
            parsed.password ||
            parsed.port ||
            parsed.search ||
            parsed.hash ||
            parsed.pathname !== '/'
        ) {
            throw new Error(`${label} must be a credential-free HTTPS account URL`)
        }
        return parsed.origin
    }

    async function submit() {
        submitting = true
        let createdSourceId: string | null = null
        try {
            const normalizedAccount = httpsOrigin(accountUrl, 'Snowflake account URL')
            if (
                syncEnabled &&
                (!username.trim() || !privateKey.trim() || !warehouse.trim() || !role.trim())
            ) {
                throw new Error(
                    'Metadata username, private key, warehouse, and role are required when metadata sync is enabled',
                )
            }
            if (syncEnabled && !databases.split(',').some((value) => value.trim())) {
                throw new Error('At least one database is required when metadata sync is enabled')
            }
            if (
                mcpEnabled &&
                (!mcpEndpoint.trim() || !mcpClientId.trim() || !mcpClientSecret.trim())
            ) {
                throw new Error(
                    'MCP endpoint, OAuth client ID, and OAuth client secret are required',
                )
            }
            const sourceResponse = await fetch('/api/sources', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    scope: 'org',
                    name: 'Snowflake',
                    sourceType: 'snowflake',
                    isActive: true,
                    config: {
                        account_url: normalizedAccount,
                        warehouse: syncEnabled ? warehouse.trim() : null,
                        role: syncEnabled ? role.trim() : null,
                        databases: syncEnabled
                            ? databases
                                  .split(',')
                                  .map((value) => value.trim())
                                  .filter(Boolean)
                            : [],
                        sync_enabled: syncEnabled,
                        mcp_enabled: mcpEnabled,
                        mcp_endpoint_url: mcpEnabled ? mcpEndpoint.trim() : null,
                        oauth_issuer_url: mcpEnabled ? normalizedAccount : null,
                        write_tools_enabled: mcpEnabled && writeToolsEnabled,
                        read_only: !mcpEnabled || readOnly,
                    },
                }),
            })
            if (!sourceResponse.ok) throw new Error('Failed to create Snowflake source')
            const source = await sourceResponse.json()
            createdSourceId = typeof source.id === 'string' ? source.id : null
            if (mcpEnabled) {
                const oauthConfigResponse = await fetch('/api/connector-configs', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        provider: `snowflake:${source.id}`,
                        config: {
                            oauth_client_id: mcpClientId.trim(),
                            oauth_client_secret: mcpClientSecret,
                        },
                    }),
                })
                if (!oauthConfigResponse.ok) {
                    throw new Error('Failed to save Snowflake OAuth client')
                }
            }
            if (!syncEnabled) {
                toast.success(
                    mcpEnabled
                        ? 'Snowflake MCP configured. Starting OAuth discovery.'
                        : 'Snowflake source configured',
                )
                if (mcpEnabled) {
                    void openConnectorOAuth(
                        `/api/oauth/start?source_id=${encodeURIComponent(source.id)}&flow=user_read`,
                        (url) => (window.location.href = url),
                    )
                    return
                }
                onSuccess?.()
                return
            }
            const credentialResponse = await fetch('/api/service-credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    sourceId: source.id,
                    provider: 'snowflake',
                    authType: 'jwt',
                    credentials: {
                        username: username.trim(),
                        private_key: privateKey,
                        private_key_passphrase: privateKeyPassphrase || null,
                    },
                }),
            })
            if (!credentialResponse.ok)
                throw new Error('Failed to save Snowflake metadata credentials')
            if (mcpEnabled) {
                toast.success('Snowflake configured. Starting OAuth discovery.')
                void openConnectorOAuth(
                    `/api/oauth/start?source_id=${encodeURIComponent(source.id)}&flow=user_read`,
                    (url) => (window.location.href = url),
                )
                return
            }
            toast.success('Snowflake connected successfully')
            onSuccess?.()
        } catch (error: unknown) {
            if (createdSourceId !== null) {
                await fetch(`/api/sources/${encodeURIComponent(createdSourceId)}`, {
                    method: 'DELETE',
                }).catch(() => undefined)
            }
            toast.error(error instanceof Error ? error.message : 'Failed to set up Snowflake')
        } finally {
            submitting = false
        }
    }
</script>

<ConnectorSheet
    {open}
    title="Add Snowflake"
    logo={snowflakeLogo}
    description="Indexes metadata only. Warehouse rows and query results stay live-only."
    submitLabel="Add source"
    {submitting}
    onSubmit={submit}
    onCancel={() => onCancel?.()}>
    <Section title="1. Connect your account">
        <div class="space-y-4">
            <Field label="Account URL" id="snowflake-account">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="snowflake-account"
                        bind:value={accountUrl}
                        placeholder="https://account.snowflakecomputing.com"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <div class="flex items-center gap-2 text-sm">
                <Checkbox id="snowflake-sync" bind:checked={syncEnabled} />
                <Label for="snowflake-sync" class="font-normal">Sync metadata</Label>
            </div>
        </div>
    </Section>
    {#if syncEnabled}
        <Section title="2. Paste credentials">
            <div class="space-y-4">
                <Field label="Databases" id="snowflake-databases" help="Comma-separated.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-databases"
                            bind:value={databases}
                            placeholder="ANALYTICS"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="Metadata warehouse" id="snowflake-warehouse">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-warehouse"
                            bind:value={warehouse}
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="Metadata role" id="snowflake-role">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-role"
                            bind:value={role}
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="Metadata service username" id="snowflake-user">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-user"
                            bind:value={username}
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="Private key (PEM)" id="snowflake-key">
                    {#snippet children({ describedBy, invalid })}
                        <Textarea
                            id="snowflake-key"
                            bind:value={privateKey}
                            rows={5}
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="Private key passphrase" id="snowflake-passphrase" optional>
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-passphrase"
                            bind:value={privateKeyPassphrase}
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
            </div>
        </Section>
    {/if}
    <Section title={syncEnabled ? '3. Managed MCP tools' : '2. Managed MCP tools'}>
        <div class="space-y-4">
            <div class="flex items-center gap-2 text-sm">
                <Checkbox id="snowflake-mcp-enabled" bind:checked={mcpEnabled} />
                <Label for="snowflake-mcp-enabled" class="font-normal"
                    >Enable managed MCP tools</Label>
            </div>
            {#if mcpEnabled}
                <Field label="Managed MCP endpoint" id="snowflake-mcp">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-mcp"
                            bind:value={mcpEndpoint}
                            placeholder="https://account/api/v2/databases/.../mcp-servers/..."
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="OAuth client ID" id="snowflake-client-id">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-client-id"
                            bind:value={mcpClientId}
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <Field label="OAuth client secret" id="snowflake-client-secret">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="snowflake-client-secret"
                            bind:value={mcpClientSecret}
                            type="password"
                            autocomplete="off"
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <div class="flex items-center gap-2 text-sm">
                    <Checkbox id="snowflake-write-tools" bind:checked={writeToolsEnabled} />
                    <Label for="snowflake-write-tools" class="font-normal"
                        >Enable write-capable MCP tools</Label>
                </div>
                {#if writeToolsEnabled}
                    <div class="flex items-center gap-2 text-sm">
                        <Checkbox id="snowflake-read-only" bind:checked={readOnly} />
                        <Label for="snowflake-read-only" class="font-normal"
                            >Keep source read-only</Label>
                    </div>
                {/if}
                <InlineAlert
                    tone="info"
                    title="Snowflake MCP tools have not been discovered"
                    description="Add Snowflake and discover tools using a user OAuth credential.">
                    {#snippet action()}
                        <Button variant="outline" size="sm" onclick={submit}
                            >Add and discover tools</Button>
                    {/snippet}
                </InlineAlert>
            {/if}
        </div>
    </Section>
</ConnectorSheet>
