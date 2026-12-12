<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import { Switch } from '$lib/components/ui/switch'
    import * as AlertDialog from '$lib/components/ui/alert-dialog'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import type { PageProps } from './$types'
    import googleLogo from '$lib/images/icons/google.svg'
    import { Ellipsis, Globe, HardDrive, Mail, Plug } from '@lucide/svelte'
    import GoogleOAuthSetup from '$lib/components/google-oauth-setup.svelte'
    import WindshiftConnectorSetup from '$lib/components/windshift-connector-setup.svelte'
    import GoogleDriveFolderSelector from '$lib/components/google-drive-folder-selector.svelte'
    import type { FolderPathFilter } from '$lib/components/google-drive-folder-selector.types'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { formatDate, getSourceNoun } from '$lib/utils/sources'
    import { SourceType } from '$lib/types'
    import { invalidateAll } from '$app/navigation'
    import { deserialize, enhance } from '$app/forms'
    import { toast } from 'svelte-sonner'
    import { onMount, onDestroy } from 'svelte'
    import type { SyncRun } from '$lib/server/db/schema'

    let { data }: PageProps = $props()

    type UserSource = (typeof data.userSources)[number]
    type GoogleIndexScope = 'all' | 'selected' | 'pending'

    interface GoogleDriveSourceConfig {
        auth_mode?: 'domain_wide_delegation' | 'service_account_direct'
        index_scope?: GoogleIndexScope
        folder_path_filters?: FolderPathFilter[]
    }

    let sourceToDisconnect = $state<UserSource | null>(null)
    let togglingSourceId = $state<string | null>(null)

    type SourceId = string
    type SyncStatusPayload = {
        overall?: {
            latestSyncRuns?: SyncRun[]
            documentCounts?: Record<SourceId, number>
        }
    }

    let latestSyncRuns = $state<Map<SourceId, SyncRun>>(data.latestSyncRuns)
    let documentCounts = $state<Record<SourceId, number>>(data.documentCounts)
    let eventSource = $state<EventSource | null>(null)

    $effect(() => {
        latestSyncRuns = data.latestSyncRuns
    })

    onMount(() => {
        const pendingDrive = data.userSources.find((source) => {
            if (source.sourceType !== 'google_drive') return false
            const config = source.config as GoogleDriveSourceConfig
            return config.index_scope === 'pending'
        })
        if (pendingDrive) openDriveScope(pendingDrive)

        eventSource = new EventSource('/api/indexing/status?scope=user')
        eventSource.onmessage = (event) => {
            try {
                const statusData = JSON.parse(event.data) as SyncStatusPayload
                if (statusData.overall?.latestSyncRuns) {
                    const updated = new Map(latestSyncRuns)
                    for (const sync of statusData.overall.latestSyncRuns) {
                        updated.set(sync.sourceId, sync)
                    }
                    latestSyncRuns = updated
                }
                if (statusData.overall?.documentCounts) {
                    documentCounts = statusData.overall.documentCounts
                }
            } catch {
                // Silently ignore — SSE is best-effort and user already has initial load data
            }
        }

        eventSource.onerror = () => {
            // Silently ignore — SSE is best-effort
        }
    })

    onDestroy(() => {
        if (eventSource) {
            eventSource.close()
        }
    })

    async function toggleSource(source: UserSource, nextActive: boolean) {
        togglingSourceId = source.id
        try {
            const formData = new FormData()
            formData.append('sourceId', source.id)
            const response = await fetch(`?/${nextActive ? 'enable' : 'disable'}`, {
                method: 'POST',
                body: formData,
                headers: { 'x-sveltekit-action': 'true' },
            })
            if (!response.ok) {
                throw new Error('Failed to update source')
            }
            await invalidateAll()
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'Failed to update source')
        } finally {
            togglingSourceId = null
        }
    }

    async function confirmDisconnect() {
        const source = sourceToDisconnect
        if (!source) return
        sourceToDisconnect = null
        try {
            const response = await fetch(`/api/sources/${source.id}`, {
                method: 'DELETE',
            })
            if (!response.ok) {
                const body = await response.json().catch(() => null)
                throw new Error(body?.message || 'Failed to disconnect source')
            }
            toast.success(`${source.name} has been disconnected`)
            await invalidateAll()
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'Failed to disconnect source')
        }
    }

    let showGoogleOAuthSetup = $state(false)
    let showWindshiftSetup = $state(false)
    let driveToConfigure = $state<UserSource | null>(null)
    let driveScopeMode = $state<'all' | 'selected'>('all')
    let driveFolderFilters = $state<FolderPathFilter[]>([])
    let originalDriveScopeMode = $state<'all' | 'selected'>('all')
    let originalDriveFolderIds = $state<string[]>([])
    let originalDriveScopeConfigured = $state(false)
    let showDriveScopeWarning = $state(false)
    let isSavingDriveScope = $state(false)

    function folderFilterIds(filters: FolderPathFilter[]): string[] {
        return filters.map((filter) => filter.id).sort()
    }

    function driveScopeChanged(): boolean {
        return (
            driveScopeMode !== originalDriveScopeMode ||
            JSON.stringify(folderFilterIds(driveFolderFilters)) !==
                JSON.stringify(originalDriveFolderIds)
        )
    }

    function openDriveScope(source: UserSource) {
        const config = source.config as GoogleDriveSourceConfig
        driveToConfigure = source
        driveScopeMode = config.index_scope === 'selected' ? 'selected' : 'all'
        driveFolderFilters = config.folder_path_filters ?? []
        originalDriveScopeMode = driveScopeMode
        originalDriveFolderIds = folderFilterIds(driveFolderFilters)
        originalDriveScopeConfigured = config.index_scope !== 'pending'
        showDriveScopeWarning = false
    }

    async function saveDriveScope() {
        const source = driveToConfigure
        if (!source) return
        if (driveScopeMode === 'selected' && driveFolderFilters.length === 0) {
            toast.error('Select at least one Drive folder')
            return
        }

        if (originalDriveScopeConfigured && driveScopeChanged()) {
            showDriveScopeWarning = true
            return
        }

        await submitDriveScope()
    }

    async function submitDriveScope() {
        const source = driveToConfigure
        if (!source) return

        showDriveScopeWarning = false
        isSavingDriveScope = true
        try {
            const formData = new FormData()
            formData.set('sourceId', source.id)
            formData.set('indexScope', driveScopeMode)
            formData.set('folder_path_filters', JSON.stringify(driveFolderFilters))
            const response = await fetch('?/configureDrive', {
                method: 'POST',
                body: formData,
                headers: { 'x-sveltekit-action': 'true' },
            })
            const actionResult = deserialize<
                { success: true; sourceId: string },
                { error?: string; sourceId?: string }
            >(await response.text())
            if (actionResult.type !== 'success') {
                const failureData = actionResult.type === 'failure' ? actionResult.data : undefined
                if (failureData?.sourceId) {
                    driveToConfigure = null
                    await invalidateAll()
                }
                const message =
                    failureData?.error ||
                    (actionResult.type === 'error' ? actionResult.error.message : undefined) ||
                    `Failed to save Drive scope (${response.status})`
                throw new Error(message)
            }
            driveToConfigure = null
            toast.success('Google Drive indexing scope saved')
            await invalidateAll()
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'Failed to save Drive scope')
        } finally {
            isSavingDriveScope = false
        }
    }

    type AvailableConnector = (typeof data.availableToConnect)[number]

    function startConnect(connector: AvailableConnector) {
        if (connector.id === 'google') {
            showGoogleOAuthSetup = true
        } else if (connector.id === 'windshift') {
            showWindshiftSetup = true
        } else {
            const types = connector.connectableSourceTypes.join(',')
            window.location.href = `/api/oauth/start?source_types=${types}&return_to=${encodeURIComponent('/settings/integrations?success=connected')}`
        }
    }

    function handleGoogleOAuthSetupSuccess() {
        showGoogleOAuthSetup = false
        invalidateAll()
    }
</script>

<svelte:head>
    <title>Integrations - Settings</title>
</svelte:head>

<div class="h-full overflow-y-auto p-6 py-8 pb-24">
    <div class="mx-auto max-w-screen-lg space-y-8">
        <div>
            <h1 class="text-3xl font-bold tracking-tight">Integrations</h1>
            <p class="text-muted-foreground mt-2">
                Manage the accounts you have connected to Omni.
            </p>
        </div>

        {#if data.userSources.length > 0}
            <div class="space-y-4">
                <div>
                    <h2 class="text-xl font-semibold">Your connections</h2>
                    <p class="text-muted-foreground text-sm">Accounts you connected yourself.</p>
                </div>
                <div class="space-y-2">
                    {#each data.userSources as source (source.id)}
                        {@const noun = getSourceNoun(source.sourceType as SourceType)}
                        {@const sync = latestSyncRuns.get(source.id)}
                        {@const indexedCount = documentCounts[source.id] ?? 0}
                        {@const isRunning = source.isActive && sync?.status === 'running'}
                        {@const isFailed = source.isActive && sync?.status === 'failed'}
                        {@const isDrivePending =
                            source.sourceType === 'google_drive' &&
                            (source.config as GoogleDriveSourceConfig).index_scope === 'pending'}
                        {@const isDuplicate = data.duplicateSourceIds.includes(source.id)}
                        <div
                            class="bg-card group flex items-center gap-3 rounded-lg border px-4 py-3">
                            <div
                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm dark:border-white/10 dark:shadow-none">
                                {#if getSourceIconPath(source.sourceType)}
                                    <img
                                        src={getSourceIconPath(source.sourceType)}
                                        alt=""
                                        class="h-6 w-6 object-contain" />
                                {:else if source.sourceType === 'web'}
                                    <Globe class="h-6 w-6 text-slate-700" />
                                {:else if source.sourceType === 'local_files'}
                                    <HardDrive class="h-6 w-6 text-slate-700" />
                                {:else if source.sourceType === 'imap'}
                                    <Mail class="h-6 w-6 text-slate-700" />
                                {/if}
                            </div>
                            <div class="min-w-0 flex-1">
                                <div class="truncate text-sm font-medium">{source.name}</div>
                                <div class="text-muted-foreground truncate text-xs">
                                    {#if isDrivePending}
                                        Needs setup. Choose which folders to index.
                                    {:else if !source.isActive}
                                        Sync is paused
                                    {:else if isRunning}
                                        Syncing now{indexedCount > 0
                                            ? ` · ${indexedCount.toLocaleString()} ${noun}`
                                            : ''}
                                    {:else if isFailed}
                                        <span class="text-destructive">
                                            {sync?.errorMessage ?? 'Last sync failed'}
                                        </span>
                                    {:else}
                                        Last sync: {formatDate(
                                            sync?.completedAt ?? null,
                                            data.user.configuration,
                                        )} · {indexedCount > 0
                                            ? `${indexedCount.toLocaleString()} ${noun}`
                                            : `No ${noun} yet`}
                                    {/if}
                                </div>
                                {#if isDuplicate}
                                    <div class="mt-1 text-xs text-amber-700 dark:text-amber-300">
                                        Your organization now provides {data
                                            .connectorNameBySourceType[source.sourceType] ??
                                            source.name}. Disconnect this one to avoid duplicates.
                                    </div>
                                {/if}
                            </div>
                            <Switch
                                checked={source.isActive}
                                disabled={togglingSourceId === source.id || isDrivePending}
                                onCheckedChange={(next) => toggleSource(source, next)}
                                aria-label="Toggle sync for {source.name}"
                                class="cursor-pointer" />
                            <DropdownMenu.Root>
                                <DropdownMenu.Trigger>
                                    {#snippet child({ props })}
                                        <Button
                                            {...props}
                                            size="icon"
                                            variant="ghost"
                                            class="text-muted-foreground size-8 cursor-pointer md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100 md:data-[state=open]:opacity-100"
                                            aria-label="More actions for {source.name}">
                                            <Ellipsis class="h-4 w-4" />
                                        </Button>
                                    {/snippet}
                                </DropdownMenu.Trigger>
                                <DropdownMenu.Content align="end" class="w-44">
                                    {#if source.sourceType === 'google_drive'}
                                        <DropdownMenu.Item
                                            class="cursor-pointer"
                                            onSelect={() => openDriveScope(source)}>
                                            {isDrivePending ? 'Choose folders' : 'Manage folders'}
                                        </DropdownMenu.Item>
                                        <DropdownMenu.Separator />
                                    {/if}
                                    <DropdownMenu.Item
                                        class="text-destructive cursor-pointer"
                                        onSelect={() => (sourceToDisconnect = source)}>
                                        Disconnect
                                    </DropdownMenu.Item>
                                </DropdownMenu.Content>
                            </DropdownMenu.Root>
                        </div>
                    {/each}
                </div>
            </div>
        {/if}

        {#if data.availableToConnect.length > 0}
            <div class="space-y-4">
                <div>
                    <h2 class="text-xl font-semibold">Available to connect</h2>
                    <p class="text-muted-foreground text-sm">
                        Apps you can connect with your own account.
                    </p>
                </div>
                <div class="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                    {#each data.availableToConnect as connector (connector.id)}
                        {@const icon =
                            (connector.id === 'google' ? googleLogo : null) ??
                            getSourceIconPath(connector.connectableSourceTypes[0])}
                        <div class="bg-card flex items-center gap-3 rounded-xl border p-4">
                            <div
                                class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm dark:border-white/10 dark:shadow-none">
                                {#if icon}
                                    <img src={icon} alt="" class="h-6 w-6 object-contain" />
                                {:else}
                                    <Plug class="h-6 w-6 text-slate-700" />
                                {/if}
                            </div>
                            <div class="min-w-0 flex-1 font-medium">{connector.name}</div>
                            <Button
                                size="sm"
                                variant="outline"
                                class="cursor-pointer"
                                onclick={() => startConnect(connector)}>
                                Connect
                            </Button>
                        </div>
                    {/each}
                </div>
            </div>
        {/if}

        {#if data.providedByOrg.length > 0}
            <div class="space-y-4">
                <div>
                    <h2 class="text-xl font-semibold">From your organization</h2>
                    <p class="text-muted-foreground text-sm">
                        Connected by your admin and already available to you. Where an app offers
                        it, connect your own account so that changes made from chat run as you.
                    </p>
                </div>
                <div class="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                    {#each data.providedByOrg as connector (connector.id)}
                        {@const icon =
                            (connector.id === 'google' ? googleLogo : null) ??
                            getSourceIconPath(connector.sourceType)}
                        <div class="bg-card rounded-xl border p-4">
                            <div class="flex items-center gap-3">
                                <div
                                    class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm dark:border-white/10 dark:shadow-none">
                                    {#if icon}
                                        <img src={icon} alt="" class="h-6 w-6 object-contain" />
                                    {:else}
                                        <Plug class="h-6 w-6 text-slate-700" />
                                    {/if}
                                </div>
                                <div class="min-w-0 truncate font-medium">{connector.name}</div>
                            </div>
                            {#if connector.accounts.length > 0}
                                <div class="mt-3 space-y-2 border-t pt-3">
                                    {#each connector.accounts as account (account.sourceId)}
                                        {@render accountRow(account, connector.accounts.length > 1)}
                                    {/each}
                                </div>
                            {/if}
                        </div>
                    {/each}
                </div>
            </div>
        {/if}

        {#if data.userSources.length === 0 && data.availableToConnect.length === 0 && data.providedByOrg.length === 0}
            <div class="py-12 text-center">
                <p class="text-muted-foreground text-sm">
                    Nothing is available to connect yet. Contact your administrator.
                </p>
            </div>
        {/if}
    </div>
</div>

<Dialog.Root
    open={driveToConfigure !== null}
    onOpenChange={(open) => {
        if (!open && !isSavingDriveScope) driveToConfigure = null
    }}>
    <Dialog.Content class="max-w-2xl">
        <Dialog.Header>
            <Dialog.Title>Choose Google Drive folders</Dialog.Title>
            <Dialog.Description>
                Omni will only index files inside the folders you select. Google still grants the
                read-only Drive permission required to browse your account.
            </Dialog.Description>
        </Dialog.Header>

        <div class="space-y-4 py-2">
            <div class="grid gap-2 sm:grid-cols-2">
                <button
                    type="button"
                    class={`cursor-pointer rounded-lg border p-3 text-left ${driveScopeMode === 'all' ? 'border-primary bg-primary/5' : ''}`}
                    onclick={() => (driveScopeMode = 'all')}>
                    <div class="font-medium">Entire Drive</div>
                    <div class="text-muted-foreground text-xs">
                        Index all files accessible to this Google account.
                    </div>
                </button>
                <button
                    type="button"
                    class={`cursor-pointer rounded-lg border p-3 text-left ${driveScopeMode === 'selected' ? 'border-primary bg-primary/5' : ''}`}
                    onclick={() => (driveScopeMode = 'selected')}>
                    <div class="font-medium">Selected folders</div>
                    <div class="text-muted-foreground text-xs">
                        Include all files and subfolders beneath your selections.
                    </div>
                </button>
            </div>

            {#if driveScopeMode === 'selected'}
                {#key driveToConfigure?.id ?? ''}
                    <GoogleDriveFolderSelector
                        bind:selected={driveFolderFilters}
                        sourceId={driveToConfigure?.id ?? ''}
                        label="Folders to index"
                        description="Search My Drive and shared drives by name prefix."
                        authMode="domain_wide_delegation"
                        action="discover_personal_folders" />
                {/key}
            {/if}
        </div>

        <Dialog.Footer>
            <Button
                variant="outline"
                class="cursor-pointer"
                disabled={isSavingDriveScope}
                onclick={() => (driveToConfigure = null)}>Cancel</Button>
            <Button class="cursor-pointer" disabled={isSavingDriveScope} onclick={saveDriveScope}>
                {isSavingDriveScope ? 'Saving…' : 'Save and start indexing'}
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<GoogleOAuthSetup
    open={showGoogleOAuthSetup}
    connectedSourceTypes={data.userSources.map((s) => s.sourceType)}
    coveredSourceTypes={data.availableToConnect.find((c) => c.id === 'google')
        ?.coveredSourceTypes ?? []}
    onSuccess={handleGoogleOAuthSetupSuccess}
    onCancel={() => (showGoogleOAuthSetup = false)} />

<WindshiftConnectorSetup
    open={showWindshiftSetup}
    baseUrl={data.windshiftBaseUrl}
    onCancel={() => (showWindshiftSetup = false)} />

<AlertDialog.Root
    open={showDriveScopeWarning}
    onOpenChange={(open) => {
        if (!open && !isSavingDriveScope) showDriveScopeWarning = false
    }}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>Change Google Drive folders?</AlertDialog.Title>
            <AlertDialog.Description>
                This will start a full sync using the new folder selection. Newly selected files
                will be added, but files removed from the selection may remain searchable until a
                later cleanup.
            </AlertDialog.Description>
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel class="cursor-pointer">Keep editing</AlertDialog.Cancel>
            <AlertDialog.Action class="cursor-pointer" onclick={submitDriveScope}
                >Save and start indexing</AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>

<AlertDialog.Root
    open={sourceToDisconnect !== null}
    onOpenChange={(open) => {
        if (!open) sourceToDisconnect = null
    }}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>Disconnect {sourceToDisconnect?.name}?</AlertDialog.Title>
            <AlertDialog.Description>
                This will stop syncing this personal source. You can reconnect at any time.
            </AlertDialog.Description>
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
            <AlertDialog.Action onclick={confirmDisconnect}>Disconnect</AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>

{#snippet accountRow(
    account: (typeof data.providedByOrg)[number]['accounts'][number],
    named: boolean,
)}
    <div class="flex items-center gap-2">
        <div class="min-w-0 flex-1 text-sm leading-tight">
            {#if named}<div class="font-medium">{account.sourceName}</div>{/if}
            <div class="text-muted-foreground truncate text-xs">
                {account.connected
                    ? `Connected as ${account.principalEmail ?? 'you'}`
                    : 'Your account isn’t connected'}
            </div>
        </div>
        {#if account.connected}
            <form
                method="POST"
                action="?/disconnectAccount"
                use:enhance={() =>
                    async ({ result, update }) => {
                        if (result.type === 'success') {
                            toast.success(`Disconnected your ${account.sourceName} account`)
                        } else {
                            toast.error(`Couldn't disconnect your ${account.sourceName} account`)
                        }
                        await update()
                    }}>
                <input type="hidden" name="sourceId" value={account.sourceId} />
                <Button
                    type="submit"
                    size="sm"
                    variant="ghost"
                    class="h-7 cursor-pointer px-2 text-xs">
                    Disconnect
                </Button>
            </form>
        {:else}
            <Button
                size="sm"
                variant="outline"
                class="h-7 cursor-pointer px-2.5 text-xs"
                href={`/api/oauth/start?${new URLSearchParams({
                    source_id: account.sourceId,
                    flow: 'user_write',
                    return_to: '/settings/integrations',
                })}`}>
                Connect
            </Button>
        {/if}
    </div>
{/snippet}
