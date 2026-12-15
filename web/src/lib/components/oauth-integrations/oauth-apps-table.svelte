<script lang="ts" module>
    export interface OAuthAppRow {
        provider: string
        displayName: string
        configured: boolean
        updatedAt: Date | string | null
        config: Record<string, unknown>
    }
</script>

<script lang="ts" generics="T extends OAuthAppRow">
    import { KeyRound } from '@lucide/svelte'
    import {
        CopyField,
        DataTable,
        EmptyState,
        Section,
        StatusBadge,
        type DataTableColumn,
    } from '$lib/components/app'
    import { formatDate } from '$lib/utils/datetime'
    import type { UserConfiguration } from '$lib/types/configuration'

    interface Props {
        apps: T[]
        redirectUri: string
        userConfiguration: UserConfiguration | undefined
        /** The logo URL for a provider, if it has one. */
        iconFor: (provider: string) => string | undefined
        onEdit: (app: T) => void
    }

    let { apps, redirectUri, userConfiguration, iconFor, onEdit }: Props = $props()

    const columns: DataTableColumn[] = [
        { key: 'app', label: 'App' },
        { key: 'clientId', label: 'Client ID' },
        { key: 'status', label: 'Status' },
        { key: 'updatedAt', label: 'Updated' },
    ]

    function clientId(app: T): string | null {
        const value = app.config.oauth_client_id
        return typeof value === 'string' && value.length > 0 ? value : null
    }
</script>

<div class="space-y-10">
    <Section
        title="OAuth apps"
        description="Client credentials that let people connect their own accounts.">
        <DataTable
            label="OAuth apps"
            {columns}
            rows={apps}
            rowKey={(app) => app.provider}
            rowLabel={(app) => `Edit ${app.displayName}`}
            onRowClick={onEdit}>
            {#snippet cell(app, column)}
                {#if column.key === 'app'}
                    <span class="flex items-center gap-2 font-medium">
                        {#if iconFor(app.provider.split(':')[0])}
                            <img
                                src={iconFor(app.provider.split(':')[0])}
                                alt=""
                                class="size-5 shrink-0 object-contain" />
                        {:else}
                            <KeyRound class="text-muted-foreground size-5 shrink-0" />
                        {/if}
                        {app.displayName}
                    </span>
                {:else if column.key === 'clientId'}
                    {@const id = clientId(app)}
                    {#if id}
                        <span
                            class="text-muted-foreground block max-w-xs truncate font-mono text-xs"
                            title={id}>
                            {id}
                        </span>
                    {/if}
                {:else if column.key === 'status'}
                    {#if !app.configured}
                        <StatusBadge tone="neutral" label="Not configured" />
                    {/if}
                {:else if column.key === 'updatedAt'}
                    <span class="text-muted-foreground">
                        {app.updatedAt ? formatDate(app.updatedAt, userConfiguration) : ''}
                    </span>
                {/if}
            {/snippet}
            {#snippet empty()}
                <EmptyState
                    size="inline"
                    title="No OAuth apps"
                    description="Connectors that support OAuth show up here once they are available." />
            {/snippet}
        </DataTable>
    </Section>

    <Section
        title="Redirect URI"
        description="Use this callback URL when registering an app with its provider.">
        <CopyField label="redirect URI" value={redirectUri} />
    </Section>
</div>
