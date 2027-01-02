<script lang="ts">
    import { connectorOAuthLinkClick } from '$lib/oauth/connect'
    import { enhance } from '$app/forms'
    import { untrack } from 'svelte'
    import { toast } from 'svelte-sonner'
    import {
        Field,
        InlineAlert,
        SaveBar,
        Section,
        SettingRow,
        SettingRows,
        StatusBadge,
        UnsavedChangesGuard,
    } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Switch } from '$lib/components/ui/switch'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
    let enabled = $state(untrack(() => data.source.isActive))
    let originalEnabled = untrack(() => data.source.isActive)
    let syncEnabled = $state(untrack(() => data.config.syncEnabled))
    let mcpEnabled = $state(untrack(() => data.config.mcpEnabled))
    let includeTags = $state(untrack(() => data.config.includeTags))
    let submitting = $state(false)
    let skipUnsavedCheck = $state(false)
    let accountUrl = $state(untrack(() => data.config.accountUrl))
    let warehouse = $state(untrack(() => data.config.warehouse))
    let role = $state(untrack(() => data.config.role))
    let databases = $state(untrack(() => data.config.databases.join(', ')))
    let schemasAllowlist = $state(untrack(() => data.config.schemasAllowlist.join(', ')))
    let schemasDenylist = $state(untrack(() => data.config.schemasDenylist.join(', ')))
    let includedObjectTypes = $state(untrack(() => data.config.includedObjectTypes.join(', ')))
    let mcpEndpointUrl = $state(untrack(() => data.config.mcpEndpointUrl))
    let hasUnsavedChanges = $derived(
        enabled !== originalEnabled ||
            syncEnabled !== data.config.syncEnabled ||
            mcpEnabled !== data.config.mcpEnabled ||
            includeTags !== data.config.includeTags ||
            accountUrl !== data.config.accountUrl ||
            warehouse !== data.config.warehouse ||
            role !== data.config.role ||
            databases !== data.config.databases.join(', ') ||
            schemasAllowlist !== data.config.schemasAllowlist.join(', ') ||
            schemasDenylist !== data.config.schemasDenylist.join(', ') ||
            includedObjectTypes !== data.config.includedObjectTypes.join(', ') ||
            mcpEndpointUrl !== data.config.mcpEndpointUrl,
    )

    const userReadOAuthUrl = $derived(
        `/api/oauth/start?source_id=${encodeURIComponent(data.source.id)}&flow=user_read&return_to=${encodeURIComponent(`/admin/settings/integrations/snowflake/${data.source.id}`)}`,
    )
</script>

<UnsavedChangesGuard dirty={hasUnsavedChanges} bypass={skipUnsavedCheck} />

<svelte:head><title>{data.source.name} - Sources - Omni</title></svelte:head>

<div class="space-y-10">
    <form
        method="POST"
        class="space-y-10"
        use:enhance={() => {
            submitting = true
            return async ({ result, update }) => {
                if (result.type === 'failure') {
                    const message = result.data?.message
                    toast.error(
                        typeof message === 'string' ? message : 'Failed to save Snowflake settings',
                    )
                }
                if (result.type === 'redirect') {
                    skipUnsavedCheck = true
                }
                await update()
                submitting = false
            }
        }}>
        <Section title="Sync">
            <SettingRows>
                <SourcePauseRow bind:enabled />
            </SettingRows>
        </Section>

        <Section
            title="Metadata indexing"
            description="Only metadata is indexed. Warehouse rows and query results remain live-only.">
            <div class="space-y-4">
                <Field
                    label="Snowflake account URL"
                    id="accountUrl"
                    help="The account is fixed to the credentials and OAuth authorizations already bound to this source. Create a new source to connect another account.">
                    {#snippet children({ describedBy, invalid })}
                        <Input
                            id="accountUrl"
                            name="accountUrl"
                            bind:value={accountUrl}
                            readonly
                            required
                            aria-describedby={describedBy}
                            aria-invalid={invalid} />
                    {/snippet}
                </Field>
                <SettingRows>
                    <SettingRow label="Sync metadata" for="syncEnabled">
                        <Switch id="syncEnabled" name="syncEnabled" bind:checked={syncEnabled} />
                    </SettingRow>
                </SettingRows>
                {#if syncEnabled}
                    <div class="grid gap-4 md:grid-cols-2">
                        <Field label="Metadata warehouse" id="warehouse">
                            {#snippet children({ describedBy, invalid })}
                                <Input
                                    id="warehouse"
                                    name="warehouse"
                                    bind:value={warehouse}
                                    required
                                    aria-describedby={describedBy}
                                    aria-invalid={invalid} />
                            {/snippet}
                        </Field>
                        <Field label="Metadata role" id="role">
                            {#snippet children({ describedBy, invalid })}
                                <Input
                                    id="role"
                                    name="role"
                                    bind:value={role}
                                    required
                                    aria-describedby={describedBy}
                                    aria-invalid={invalid} />
                            {/snippet}
                        </Field>
                        <Field label="Databases" id="databases" help="Comma-separated.">
                            {#snippet children({ describedBy, invalid })}
                                <Input
                                    id="databases"
                                    name="databases"
                                    bind:value={databases}
                                    required
                                    aria-describedby={describedBy}
                                    aria-invalid={invalid} />
                            {/snippet}
                        </Field>
                        <Field label="Schema allowlist" id="schemasAllowlist" optional>
                            {#snippet children({ describedBy, invalid })}
                                <Input
                                    id="schemasAllowlist"
                                    name="schemasAllowlist"
                                    bind:value={schemasAllowlist}
                                    aria-describedby={describedBy}
                                    aria-invalid={invalid} />
                            {/snippet}
                        </Field>
                        <Field label="Schema denylist" id="schemasDenylist" optional>
                            {#snippet children({ describedBy, invalid })}
                                <Input
                                    id="schemasDenylist"
                                    name="schemasDenylist"
                                    bind:value={schemasDenylist}
                                    aria-describedby={describedBy}
                                    aria-invalid={invalid} />
                            {/snippet}
                        </Field>
                        <Field label="Included object types" id="includedObjectTypes">
                            {#snippet children({ describedBy, invalid })}
                                <Input
                                    id="includedObjectTypes"
                                    name="includedObjectTypes"
                                    bind:value={includedObjectTypes}
                                    aria-describedby={describedBy}
                                    aria-invalid={invalid} />
                            {/snippet}
                        </Field>
                    </div>
                    <SettingRows>
                        <SettingRow label="Include tags in metadata" for="includeTags">
                            <Switch
                                id="includeTags"
                                name="includeTags"
                                bind:checked={includeTags} />
                        </SettingRow>
                    </SettingRows>
                {:else}
                    <p class="text-muted-foreground text-sm">
                        Metadata sync is off. MCP actions can still use live Snowflake access.
                    </p>
                    {#if !data.config.hasOrgJwtCredentials}
                        <InlineAlert
                            tone="warning"
                            title="Metadata credentials required"
                            description="Turning on metadata sync requires organization Snowflake JWT credentials. Credential setup or rotation isn't available here. Create a new source with metadata credentials first." />
                    {/if}
                    <input type="hidden" name="warehouse" value={warehouse} />
                    <input type="hidden" name="role" value={role} />
                    <input type="hidden" name="databases" value={databases} />
                    <input type="hidden" name="schemasAllowlist" value={schemasAllowlist} />
                    <input type="hidden" name="schemasDenylist" value={schemasDenylist} />
                    <input type="hidden" name="includedObjectTypes" value={includedObjectTypes} />
                    <input
                        type="hidden"
                        name="includeTags"
                        value={includeTags ? 'true' : 'false'} />
                {/if}
            </div>
        </Section>

        <Section
            title="Managed MCP actions"
            description="Live actions use per-user Snowflake OAuth and don't sync or index query results.">
            <div class="space-y-4">
                <SettingRows>
                    <SettingRow label="Enable managed MCP tools" for="mcpEnabled">
                        <Switch id="mcpEnabled" name="mcpEnabled" bind:checked={mcpEnabled} />
                    </SettingRow>
                </SettingRows>
                {#if mcpEnabled}
                    <Field
                        label="Managed MCP endpoint"
                        id="mcpEndpointUrl"
                        help={data.config.canChangeMcpEndpoint
                            ? undefined
                            : 'This endpoint is locked because the source has account-bound authorization. Create a new source to connect a different endpoint.'}>
                        {#snippet children({ describedBy, invalid })}
                            <Input
                                id="mcpEndpointUrl"
                                name="mcpEndpointUrl"
                                bind:value={mcpEndpointUrl}
                                readonly={!data.config.canChangeMcpEndpoint}
                                required
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                {:else}
                    <input type="hidden" name="mcpEndpointUrl" value={mcpEndpointUrl} />
                {/if}
            </div>
        </Section>

        <SaveBar
            dirty={hasUnsavedChanges}
            saving={submitting}
            onDiscard={() => {
                enabled = originalEnabled
                syncEnabled = data.config.syncEnabled
                mcpEnabled = data.config.mcpEnabled
                includeTags = data.config.includeTags
                accountUrl = data.config.accountUrl
                warehouse = data.config.warehouse
                role = data.config.role
                databases = data.config.databases.join(', ')
                schemasAllowlist = data.config.schemasAllowlist.join(', ')
                schemasDenylist = data.config.schemasDenylist.join(', ')
                includedObjectTypes = data.config.includedObjectTypes.join(', ')
                mcpEndpointUrl = data.config.mcpEndpointUrl
            }} />
    </form>

    {#if data.oauthApp}
        <Section
            title="MCP user OAuth"
            description="OAuth client configuration is scoped to this Snowflake source. Client secrets are write-only and are never shown here.">
            {#snippet action()}
                {#if data.oauthApp?.state === 'ready'}
                    <div class="flex flex-wrap items-center gap-2">
                        <Button variant="outline" href={data.oauthApp.settingsHref}
                            >Edit OAuth app</Button>
                        <Button
                            variant="outline"
                            href={userReadOAuthUrl}
                            onclick={(e: MouseEvent) =>
                                connectorOAuthLinkClick(e, userReadOAuthUrl)}>
                            {data.actionAuth.authorized
                                ? 'Re-authorize Snowflake'
                                : 'Authorize Snowflake'}
                        </Button>
                    </div>
                {/if}
            {/snippet}

            <div class="space-y-3">
                {#if data.actionAuth.authorized}
                    <StatusBadge
                        tone="neutral"
                        label={`Authorized${
                            data.actionAuth.principalEmail
                                ? ` as ${data.actionAuth.principalEmail}`
                                : ''
                        }`} />
                {:else}
                    <StatusBadge tone="neutral" label="Not authorized for your account" />
                {/if}
                {#if data.actionAuth.grantedScopes.length}
                    <p class="text-muted-foreground text-sm">
                        Scopes: {data.actionAuth.grantedScopes.join(', ')}
                    </p>
                {/if}
            </div>
        </Section>
    {/if}
</div>
