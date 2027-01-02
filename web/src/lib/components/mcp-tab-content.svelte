<script lang="ts">
    import { goto } from '$app/navigation'
    import {
        ConnectorSheet,
        EmptyState,
        Field,
        InlineAlert,
        List,
        ListRow,
        SettingRow,
        SettingRows,
        StatusBadge,
        Section,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import { Switch } from '$lib/components/ui/switch'
    import { AuthType } from '$lib/types'
    import { Plus, Server } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'

    interface McpSource {
        id: string
        name: string
        sourceType: string
        authType: string | null
        config: Record<string, unknown>
        isActive: boolean
    }

    interface ManifestInfo {
        toolCount: number
        resourceCount: number
        readOnly: boolean
    }

    let {
        sources = [] as McpSource[],
        manifestBySourceType = {} as Record<string, ManifestInfo>,
        addOpen = $bindable(false),
    }: {
        sources: McpSource[]
        manifestBySourceType: Record<string, ManifestInfo>
        addOpen?: boolean
    } = $props()

    type ProbeResult = {
        ok: boolean
        serverName: string | null
        serverVersion: string | null
        toolCount: number | null
        resourceCount: number | null
        suggestedSourceType: string | null
        oauth: unknown | null
        offersOAuth: boolean | null
        error?: string
    }

    let probeError = $state<string | null>(null)
    let name = $state('')
    let endpointUrl = $state('')
    let sourceType = $state('')
    let authType = $state<string>('')
    let authTypeChosen = $state(false)
    /// The address where users can sign in with OAuth, from the last test.
    let oauthEndpointUrl = $state<string | null>(null)
    let bearerToken = $state('')
    let writeToolsEnabled = $state(false)
    let probe = $state<ProbeResult | null>(null)
    let isTesting = $state(false)
    let isCreating = $state(false)

    const needsUserSignIn = $derived(
        authType !== AuthType.OAUTH && oauthEndpointUrl === endpointUrl.trim(),
    )

    const canCreate = $derived(
        Boolean(probe?.ok && name.trim() && endpointUrl.trim() && sourceType.trim()),
    )

    function payload(includeSecret = true) {
        return {
            name: name.trim(),
            endpointUrl: endpointUrl.trim(),
            sourceType: sourceType.trim(),
            authType: authType || null,
            bearerToken: includeSecret ? bearerToken : undefined,
            writeToolsEnabled: writeToolsEnabled && !needsUserSignIn,
        }
    }

    function resetForm() {
        name = ''
        endpointUrl = ''
        sourceType = ''
        authType = ''
        authTypeChosen = false
        oauthEndpointUrl = null
        bearerToken = ''
        writeToolsEnabled = false
        probe = null
        isTesting = false
        isCreating = false
    }

    $effect(() => {
        if (addOpen) resetForm()
    })

    async function testConnection(retested = false) {
        isTesting = true
        probe = null
        probeError = null
        const tested = payload()
        try {
            const response = await fetch('/api/remote-mcp/test', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify(tested),
            })
            const body = (await response.json().catch(() => null)) as ProbeResult | null
            oauthEndpointUrl = body?.offersOAuth ? tested.endpointUrl : null
            const suggested = body?.offersOAuth ? AuthType.OAUTH : ''
            if (!retested && !authTypeChosen && authType !== suggested) {
                authType = suggested
                return await testConnection(true)
            }
            if (!response.ok || !body?.ok) {
                throw new Error(body?.error || 'Remote MCP probe failed')
            }
            probe = body
            if (!sourceType && body.suggestedSourceType) sourceType = body.suggestedSourceType
            if (!name && body.serverName) name = body.serverName
        } catch (error) {
            probeError = error instanceof Error ? error.message : "Couldn't reach the server"
        } finally {
            isTesting = false
        }
    }

    async function create() {
        if (!canCreate) return
        isCreating = true
        try {
            const response = await fetch('/api/remote-mcp', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify(payload()),
            })
            const body = await response.json().catch(() => null)
            if (!response.ok) throw new Error(body?.message || body?.error || 'Create failed')
            toast.success('MCP server added')
            addOpen = false
            resetForm()
            await goto(`/admin/settings/mcp/${body.id}`)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Create failed')
        } finally {
            isCreating = false
        }
    }

    function authLabel(authType: string | null): string {
        if (authType === AuthType.BEARER_TOKEN) return 'Bearer token'
        if (authType === AuthType.OAUTH) return 'OAuth'
        return 'No authentication'
    }

    function authOptionLabel(value: string): string {
        if (value === AuthType.BEARER_TOKEN) return 'Shared bearer token'
        if (value === AuthType.OAUTH) return 'Per-user OAuth'
        return 'None'
    }
</script>

<Section title="Connected servers">
    {#if sources.length > 0}
        <List label="Connected MCP servers">
            {#each sources as source (source.id)}
                {@const m = manifestBySourceType[source.sourceType]}
                <ListRow
                    title={source.name}
                    href={`/admin/settings/mcp/${source.id}`}
                    muted={!source.isActive}
                    meta={[
                        m ? `${m.toolCount} tools` : 'Not yet discovered',
                        authLabel(source.authType),
                        source.config.read_only === false && !m?.readOnly ? null : 'Read-only',
                    ]
                        .filter(Boolean)
                        .join(' · ')}>
                    {#snippet icon()}
                        <Server class="text-muted-foreground size-5" />
                    {/snippet}
                    {#snippet status()}
                        {#if !source.isActive}
                            <StatusBadge tone="neutral" label="Paused" />
                        {:else if !m}
                            <StatusBadge tone="warning" label="Can't connect" />
                        {/if}
                    {/snippet}
                </ListRow>
            {/each}
        </List>
    {:else}
        <EmptyState
            icon={Server}
            title="Give Omni more tools"
            description="Add a remote MCP server to make its tools available in chat.">
            {#snippet action()}
                <Button variant="outline" onclick={() => (addOpen = true)}>
                    <Plus />Add MCP server
                </Button>
            {/snippet}
        </EmptyState>
    {/if}
</Section>

<ConnectorSheet
    open={addOpen}
    title="Add MCP server"
    description="Connect to a remote MCP server over HTTP or HTTPS. Its tools and resources are detected automatically."
    submitLabel="Add MCP server"
    submitting={isCreating}
    submitDisabled={!canCreate}
    onSubmit={create}
    onCancel={() => {
        addOpen = false
        resetForm()
    }}>
    {#snippet secondary()}
        <Button
            type="button"
            variant="outline"
            loading={isTesting}
            onclick={() => testConnection()}>
            Test connection
        </Button>
    {/snippet}
    <Section title="1. Server">
        <div class="space-y-4">
            <Field label="Name" id="mcp-name">
                {#snippet children({ describedBy })}
                    <Input
                        id="mcp-name"
                        bind:value={name}
                        placeholder="Acme MCP"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            <Field label="Server URL" id="mcp-endpoint">
                {#snippet children({ describedBy })}
                    <Input
                        id="mcp-endpoint"
                        bind:value={endpointUrl}
                        placeholder="https://mcp.example.com/sse"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
            <Field
                label="Slug"
                id="mcp-slug"
                help="Can't be changed later. Use 2 to 50 lowercase letters, numbers, hyphens or underscores, starting with a letter.">
                {#snippet children({ describedBy })}
                    <Input
                        id="mcp-slug"
                        bind:value={sourceType}
                        placeholder="acme"
                        aria-describedby={describedBy} />
                {/snippet}
            </Field>
        </div>
    </Section>
    <Section title="2. Authentication">
        <div class="space-y-4">
            <Field label="Authentication" id="mcp-auth">
                <Select.Root
                    type="single"
                    bind:value={authType}
                    onValueChange={() => (authTypeChosen = true)}>
                    <Select.Trigger id="mcp-auth" class="w-full">
                        {authOptionLabel(authType)}
                    </Select.Trigger>
                    <Select.Content>
                        <Select.Item value="">None</Select.Item>
                        <Select.Item value={AuthType.BEARER_TOKEN}>Shared bearer token</Select.Item>
                        <Select.Item value={AuthType.OAUTH}>Per-user OAuth</Select.Item>
                    </Select.Content>
                </Select.Root>
            </Field>
            {#if authType === AuthType.BEARER_TOKEN}
                <Field label="Bearer token" id="mcp-token">
                    {#snippet children({ describedBy })}
                        <Input
                            id="mcp-token"
                            type="password"
                            bind:value={bearerToken}
                            placeholder="Paste token"
                            autocomplete="off"
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
            {:else if authType === AuthType.OAUTH}
                <p class="text-muted-foreground text-sm">
                    After you add the server, set up OAuth and authorize admin access on its page.
                </p>
            {/if}
            <SettingRows>
                <SettingRow
                    label="Allow write tools"
                    description={needsUserSignIn
                        ? 'To allow write tools, change Authentication to Per-user OAuth.'
                        : 'Omni asks each user before it makes a change.'}>
                    <Switch
                        bind:checked={
                            () => writeToolsEnabled && !needsUserSignIn,
                            (checked) => (writeToolsEnabled = checked)
                        }
                        disabled={needsUserSignIn}
                        aria-label="Allow write tools" />
                </SettingRow>
            </SettingRows>
        </div>
    </Section>
    {#if probe?.ok}
        <InlineAlert
            tone="info"
            title={probe.serverName ? `Connected to ${probe.serverName}` : 'Connected'}
            description={`${probe.toolCount ?? 0} tools · ${probe.resourceCount ?? 0} resources${probe.serverVersion ? ` · v${probe.serverVersion}` : ''}`} />
    {:else if probeError}
        <InlineAlert
            tone="danger"
            title="Couldn't connect to the server"
            description="Check the URL and credentials, then test again."
            details={probeError} />
    {/if}
</ConnectorSheet>
