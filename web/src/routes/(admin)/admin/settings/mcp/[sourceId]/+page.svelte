<script lang="ts">
    import ToolRows from '$lib/components/sources/tool-rows.svelte'
    import MaskedCredentialInput from '$lib/components/masked-credential-input.svelte'
    import { openConnectorOAuth } from '$lib/oauth/connect'
    import { goto, invalidateAll } from '$app/navigation'
    import { page } from '$app/state'
    import {
        ConfirmDialog,
        Field,
        PageContainer,
        PageHeader,
        SaveBar,
        Section,
        SettingRow,
        SettingRows,
        StatusBadge,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import { Switch } from '$lib/components/ui/switch'
    import OAuthClientConfigDialog from '$lib/components/oauth-integrations/oauth-client-config-dialog.svelte'
    import { AuthType } from '$lib/types'
    import { Server } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
    const source = $derived(data.source)

    const sourceConfig = $derived(data.source.config as Record<string, unknown>)
    const initialName = $derived(data.source.name)
    const initialEndpointUrl = $derived(String(sourceConfig.endpoint_url ?? ''))
    const initialAuthType = $derived<string>(data.source.authType ?? '')
    const initialWriteToolsEnabled = $derived(sourceConfig.read_only === false)
    const initialDestructiveToolsEnabled = $derived(sourceConfig.destructive_tools_enabled === true)

    // svelte-ignore state_referenced_locally
    let name = $state(initialName)
    // svelte-ignore state_referenced_locally
    let endpointUrl = $state(initialEndpointUrl)
    // svelte-ignore state_referenced_locally
    let authType = $state<string>(initialAuthType)
    let bearerToken = $state('')
    // svelte-ignore state_referenced_locally
    let writeToolsEnabled = $state(initialWriteToolsEnabled)
    // svelte-ignore state_referenced_locally
    let destructiveToolsEnabled = $state(initialDestructiveToolsEnabled)
    let isTesting = $state(false)
    let isSaving = $state(false)
    let deleteOpen = $state(false)
    let oauthDialogOpen = $state(false)
    let probeSummary = $state<string | null>(null)

    const needsUserSignIn = $derived(
        authType !== AuthType.OAUTH &&
            data.oauthCheck?.offered === true &&
            data.oauthCheck.endpoint_url === endpointUrl.trim(),
    )
    const canWrite = $derived(writeToolsEnabled && !needsUserSignIn)

    const hasChanges = $derived(
        name !== initialName ||
            endpointUrl !== initialEndpointUrl ||
            authType !== initialAuthType ||
            writeToolsEnabled !== initialWriteToolsEnabled ||
            destructiveToolsEnabled !== initialDestructiveToolsEnabled ||
            Boolean(bearerToken),
    )

    function payload(includeSecret = true) {
        return {
            name: name.trim(),
            sourceType: source.sourceType,
            endpointUrl: endpointUrl.trim(),
            authType: authType || null,
            bearerToken: includeSecret ? bearerToken : undefined,
            sourceId: source.id,
            writeToolsEnabled,
            destructiveToolsEnabled,
        }
    }

    async function testConnection() {
        isTesting = true
        probeSummary = null
        try {
            const response = await fetch('/api/remote-mcp/test', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify(payload(!!bearerToken)),
            })
            const body = await response.json().catch(() => null)
            if (!response.ok || !body?.ok) throw new Error(body?.error || 'Probe failed')
            probeSummary = `${body.toolCount ?? 0} tools · ${body.resourceCount ?? 0} resources`
            toast.success('Tools refreshed')
            // Re-fetch page data to show the Connector Manager's updated manifest
            await invalidateAll()
            probeSummary = null
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Probe failed')
        } finally {
            isTesting = false
        }
    }

    async function save() {
        if (!hasChanges) return
        isSaving = true
        try {
            const response = await fetch(`/api/remote-mcp/${source.id}`, {
                method: 'PUT',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify(payload(!!bearerToken)),
            })
            const body = await response.json().catch(() => null)
            if (!response.ok) throw new Error(body?.message || body?.error || 'Save failed')
            bearerToken = ''
            endpointUrl = body.config.endpoint_url
            toast.success('MCP server updated')
            await invalidateAll()
            probeSummary = null
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Save failed')
        } finally {
            isSaving = false
        }
    }

    async function startOAuth() {
        const returnTo = encodeURIComponent(page.url.pathname)
        void openConnectorOAuth(
            `/api/oauth/start?source_id=${source.id}&flow=org_source&return_to=${returnTo}`,
            (url) => (window.location.href = url),
        )
    }

    async function deleteSource() {
        const response = await fetch(`/api/remote-mcp/${source.id}`, { method: 'DELETE' })
        const body = await response.json().catch(() => null)
        if (!response.ok)
            throw new Error(body?.message || body?.error || "Couldn't delete the server")
        toast.success('MCP server deleted')
        await goto('/admin/settings/integrations?tab=mcp')
    }

    function discard() {
        name = initialName
        endpointUrl = initialEndpointUrl
        authType = initialAuthType
        bearerToken = ''
        writeToolsEnabled = initialWriteToolsEnabled
        destructiveToolsEnabled = initialDestructiveToolsEnabled
    }

    function authOptionLabel(value: string): string {
        if (value === AuthType.BEARER_TOKEN) return 'Shared bearer token'
        if (value === AuthType.OAUTH) return 'Per-user OAuth'
        return 'None'
    }
</script>

<svelte:head><title>{source.name} - MCP servers - Omni</title></svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title={source.name}
        description={probeSummary ??
            `${data.manifest.toolCount} tools · ${data.manifest.resourceCount} resources`}
        backHref="/admin/settings/integrations?tab=mcp"
        backLabel="Sources">
        {#snippet icon()}
            <Server class="text-muted-foreground size-6" aria-hidden="true" />
        {/snippet}
        {#snippet status()}
            {#if !data.manifest.available}
                <StatusBadge tone="warning" label="Can't connect" />
            {/if}
        {/snippet}
        {#snippet actions()}
            <Button variant="outline" loading={isTesting} onclick={testConnection}>
                Refresh tools
            </Button>
        {/snippet}
    </PageHeader>

    <form
        class="space-y-10"
        onsubmit={(event) => {
            event.preventDefault()
            save()
        }}>
        <Section title="Connection">
            <div class="space-y-4">
                <Field label="Name" id="name">
                    {#snippet children({ describedBy })}
                        <Input id="name" bind:value={name} aria-describedby={describedBy} />
                    {/snippet}
                </Field>
                <Field label="Server URL" id="endpoint">
                    {#snippet children({ describedBy })}
                        <Input
                            id="endpoint"
                            bind:value={endpointUrl}
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
                <Field label="Slug" id="slug" help="Can't be changed.">
                    {#snippet children({ describedBy })}
                        <Input
                            id="slug"
                            value={source.sourceType}
                            disabled
                            class="font-mono"
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
                <Field label="Authentication" id="auth">
                    <Select.Root type="single" bind:value={authType}>
                        <Select.Trigger id="auth" class="w-full">
                            {authOptionLabel(authType)}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="">None</Select.Item>
                            <Select.Item value={AuthType.BEARER_TOKEN}
                                >Shared bearer token</Select.Item>
                            <Select.Item value={AuthType.OAUTH}>Per-user OAuth</Select.Item>
                        </Select.Content>
                    </Select.Root>
                </Field>
                {#if authType === AuthType.BEARER_TOKEN}
                    <Field label="Bearer token" id="token">
                        {#snippet children({ describedBy })}
                            <MaskedCredentialInput
                                id="token"
                                bind:value={bearerToken}
                                hasStoredValue={initialAuthType === AuthType.BEARER_TOKEN}
                                autocomplete="off"
                                aria-describedby={describedBy} />
                        {/snippet}
                    </Field>
                {/if}
            </div>
        </Section>

        <Section title="Tools">
            <SettingRows>
                <SettingRow
                    label="Allow write tools"
                    description={needsUserSignIn
                        ? 'To allow write tools, change Authentication to Per-user OAuth.'
                        : 'Omni asks each user before it makes a change.'}>
                    <Switch
                        bind:checked={() => canWrite, (checked) => (writeToolsEnabled = checked)}
                        disabled={needsUserSignIn}
                        aria-label="Allow write tools" />
                </SettingRow>
                <SettingRow
                    label="Destructive tools"
                    description="Includes tools the server marks as destructive, such as delete tools.">
                    <Switch
                        bind:checked={destructiveToolsEnabled}
                        disabled={!canWrite}
                        aria-label="Destructive tools" />
                </SettingRow>
                {#if data.tools}
                    <ToolRows
                        read={data.tools.read}
                        write={data.tools.write}
                        writesAllowed={canWrite} />
                {/if}
            </SettingRows>
        </Section>

        <SaveBar dirty={hasChanges} saving={isSaving} onDiscard={discard} />
    </form>

    <div class="mt-10 space-y-10">
        {#if authType === AuthType.OAUTH}
            <Section
                title="OAuth"
                description="Each user authorizes individually before using protected tools.">
                <SettingRows>
                    <SettingRow
                        label="OAuth app"
                        description={data.oauth.configured
                            ? 'Client credentials are saved.'
                            : 'Add client credentials before anyone can authorize.'}>
                        <Button variant="outline" onclick={() => (oauthDialogOpen = true)}>
                            {data.oauth.configured ? 'Edit' : 'Set up'}
                        </Button>
                        <Button onclick={startOAuth} disabled={!data.oauth.configured}>
                            Authorize admin access
                        </Button>
                    </SettingRow>
                </SettingRows>
            </Section>
        {/if}

        <Section title="Danger zone">
            <SettingRows>
                <SettingRow
                    label="Delete MCP server"
                    description="Removes the connection and its saved credentials.">
                    <Button
                        variant="outline"
                        class="text-danger-foreground"
                        onclick={() => (deleteOpen = true)}>Delete MCP server</Button>
                </SettingRow>
            </SettingRows>
        </Section>
    </div>
</PageContainer>

<ConfirmDialog
    bind:open={deleteOpen}
    title={`Delete MCP server "${source.name}"?`}
    description="This removes the connection and all saved credentials. This cannot be undone."
    confirmLabel="Delete MCP server"
    destructive
    onConfirm={deleteSource} />

<OAuthClientConfigDialog
    open={oauthDialogOpen}
    provider={data.oauth.provider}
    displayName={`${source.name} MCP`}
    configured={data.oauth.configured}
    registrationRequiresInitialAccessToken={data.oauth.registrationRequiresInitialAccessToken}
    config={data.oauth.config}
    onSaved={() => (oauthDialogOpen = false)}
    onCancel={() => (oauthDialogOpen = false)} />
