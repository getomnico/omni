<script lang="ts">
    import {
        ConfirmDialog,
        EmptyState,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SourceLogo,
        StatusBadge,
        InlineAlert,
    } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { Switch } from '$lib/components/ui/switch'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import type { PageProps } from './$types'
    import googleLogo from '$lib/images/icons/google.svg'
    import { Globe, HardDrive, Mail, MoreHorizontal, Plug } from '@lucide/svelte'
    import type { Component } from 'svelte'
    import OAuthAppPrompt from '$lib/components/oauth-integrations/oauth-app-prompt.svelte'
    import GoogleOAuthSetup from '$lib/components/google-oauth-setup.svelte'
    import WindshiftConnectorSetup from '$lib/components/windshift-connector-setup.svelte'
    import GoogleDriveFolderSelector from '$lib/components/google-drive-folder-selector.svelte'
    import type { FolderPathFilter } from '$lib/components/google-drive-folder-selector.types'
    import ConnectorNotEnabledDialog from '$lib/components/connectors/connector-not-enabled-dialog.svelte'
    import UserLoginDialog from '$lib/components/connectors/user-login-dialog.svelte'
    import { changeLoginLabel, hasUserLogin, type UserLoginForm } from '$lib/user-login'
    import { needsEnabling } from '$lib/connector-enablement'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { getSourceNoun } from '$lib/utils/sources'
    import { sourceRowState } from '$lib/utils/source-status'
    import { SourceType } from '$lib/types'
    import { toolCountText, type OrgConnectionRow } from '$lib/types/source-tools'
    import { connectorOAuthLinkClick } from '$lib/oauth/connect'
    import { invalidateAll } from '$app/navigation'
    import { postFormAction } from '$lib/utils/form-action'
    import { deserialize } from '$app/forms'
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
    let removingActionId = $state<string | null>(null)

    async function removeAlwaysAllowed(id: string) {
        removingActionId = id
        const outcome = await postFormAction('removeAlwaysAllowed', { id })
        removingActionId = null
        if (outcome.ok) toast.success('Omni will ask before this again')
        else toast.error(outcome.error)
    }

    type SourceId = string
    // Sources that have never synced come back from the status stream with every run field null.
    type NeverSyncedEntry = { id: null; sourceId: SourceId }
    type SyncStatusPayload = {
        overall?: {
            latestSyncRuns?: (SyncRun | NeverSyncedEntry)[]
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
                        if (sync.id === null) continue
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
        const response = await fetch(`/api/sources/${source.id}`, {
            method: 'DELETE',
        })
        if (!response.ok) {
            const body = await response.json().catch(() => null)
            throw new Error(body?.message || 'Failed to disconnect source')
        }
        toast.success(`${source.name} disconnected`)
        await invalidateAll()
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

    let activeLogin = $state<{ form: UserLoginForm; sourceId: string | null } | null>(null)

    async function loginDone() {
        toast.success(activeLogin?.sourceId ? 'Saved' : `${activeLogin?.form.name} connected`)
        activeLogin = null
        await invalidateAll()
    }

    let notEnabled = $state<{ id: string; name: string } | null>(null)

    function startConnect(connector: AvailableConnector) {
        if (data.connectorDeployment && needsEnabling(connector, data.connectorDeployment)) {
            notEnabled = connector
            return
        }
        if (connector.userLogin) {
            activeLogin = { form: connector.userLogin, sourceId: null }
        } else if (connector.id === 'google') {
            showGoogleOAuthSetup = true
        } else if (connector.id === 'windshift') {
            showWindshiftSetup = true
        } else {
            const types = connector.connectableSourceTypes.join(',')
            window.location.href = `/api/oauth/start?source_types=${types}&return_to=${encodeURIComponent('/settings/integrations?success=connected')}`
        }
    }

    const needsSignIn = $derived(
        data.orgRows.filter(
            (row) => row.signIn && !row.signIn.signedIn && row.oauthApp?.state !== 'missing',
        ),
    )

    // One warning for each app, and none for an app that "Available" already warns about.
    const orgMissingApps = $derived.by(() => {
        const listed = new Set(
            data.missingOAuthApps.flatMap((app) =>
                app.state === 'missing' ? [app.displayName] : [],
            ),
        )
        return data.orgRows.flatMap((row) => {
            const app = row.oauthApp
            if (app?.state !== 'missing' || listed.has(app.displayName)) return []
            listed.add(app.displayName)
            return [app]
        })
    })

    const appNames = new Intl.ListFormat('en')

    function orgRowMeta(row: OrgConnectionRow): string | undefined {
        const parts = [
            row.signIn?.signedIn
                ? `Signed in${row.signIn.account ? ` as ${row.signIn.account}` : ''}`
                : null,
            row.signIn?.writeAccessUrl ? 'Read access only' : null,
            row.toolCount > 0 ? toolCountText(row.toolCount) : null,
        ].filter((part) => part !== null)
        return parts.length > 0 ? parts.join(' · ') : row.description
    }

    function signInUrl(url: string): string {
        return `${url}&return_to=${encodeURIComponent('/settings/integrations?success=connected')}`
    }

    function handleGoogleOAuthSetupSuccess() {
        showGoogleOAuthSetup = false
        invalidateAll()
    }
</script>

<svelte:head>
    <title>Connections - Settings - Omni</title>
</svelte:head>

{#snippet connectorLogo(iconPath: string | null, fallback: Component<{ class?: string }>)}
    {#if iconPath}
        <SourceLogo src={iconPath} size={5} />
    {:else}
        {@const Fallback = fallback}
        <Fallback class="text-muted-foreground size-5" />
    {/if}
{/snippet}

<PageContainer width="narrow">
    <PageHeader
        title="Connections"
        description="Your own accounts in other apps. Omni uses them to act as you." />

    <div class="space-y-10">
        {#if needsSignIn.length > 0 || orgMissingApps.length > 0}
            <div class="space-y-3">
                {#each orgMissingApps as app (app.displayName)}
                    <OAuthAppPrompt status={app} isAdmin={data.user.role === 'admin'} />
                {/each}
                {#if needsSignIn.length === 1 && needsSignIn[0].signIn}
                    {@const url = signInUrl(needsSignIn[0].signIn.url)}
                    {#snippet action()}
                        <Button
                            variant="outline"
                            size="sm"
                            class="cursor-pointer"
                            href={url}
                            onclick={(event: MouseEvent) => connectorOAuthLinkClick(event, url)}>
                            Sign in
                        </Button>
                    {/snippet}
                    <InlineAlert
                        tone="warning"
                        title={`Sign in to ${needsSignIn[0].name}`}
                        description={`Omni cannot use ${needsSignIn[0].name} for you until you sign in.`}
                        {action} />
                {:else if needsSignIn.length > 1}
                    <InlineAlert
                        tone="warning"
                        title="Sign in to your apps"
                        description={`Omni cannot use ${appNames.format(needsSignIn.map((row) => row.name))} for you until you sign in.`} />
                {/if}
            </div>
        {/if}

        <Section title="Your connections">
            {#if data.userSources.length > 0}
                <List label="Your connections">
                    {#each data.userSources as source (source.id)}
                        {@const noun = getSourceNoun(source.sourceType as SourceType)}
                        {@const sync = latestSyncRuns.get(source.id) ?? null}
                        {@const isDrivePending =
                            source.sourceType === 'google_drive' &&
                            (source.config as GoogleDriveSourceConfig).index_scope === 'pending'}
                        {@const loginForm = hasUserLogin(source)
                            ? data.userLoginForms[source.sourceType]
                            : undefined}
                        {@const isDuplicate = data.duplicateSourceIds.includes(source.id)}
                        {@const state = sourceRowState({
                            isActive: source.isActive,
                            isRevoked: false,
                            syncDisabled: false,
                            health: undefined,
                            sync,
                            documentCount: documentCounts[source.id] ?? null,
                            noun,
                            connectorStopped:
                                data.connectorRunState?.stoppedSourceTypes.includes(
                                    source.sourceType,
                                ) ?? false,
                            startsOnDemand: data.connectorRunState?.startsOnDemand ?? false,
                            createdAt: source.createdAt,
                        })}
                        <ListRow
                            title={source.name}
                            muted={state.muted}
                            meta={isDrivePending
                                ? 'Choose which folders to index.'
                                : isDuplicate
                                  ? `Your organization now provides ${data.connectorNameBySourceType[source.sourceType] ?? source.name}. Disconnect this one to avoid duplicates.`
                                  : state.meta}>
                            {#snippet icon()}
                                {@render connectorLogo(
                                    getSourceIconPath(source.sourceType),
                                    source.sourceType === 'web'
                                        ? Globe
                                        : source.sourceType === 'local_files'
                                          ? HardDrive
                                          : source.sourceType === 'imap'
                                            ? Mail
                                            : Plug,
                                )}
                            {/snippet}
                            {#snippet status()}
                                {#if isDrivePending}
                                    <StatusBadge tone="warning" label="Needs setup" />
                                {:else if isDuplicate}
                                    <StatusBadge tone="warning" label="Duplicate" />
                                {:else if state.badge}
                                    <StatusBadge
                                        tone={state.badge.tone}
                                        label={state.badge.label}
                                        tooltip={state.badge.tooltip}
                                        spinning={state.badge.spinning} />
                                {/if}
                            {/snippet}
                            {#snippet trailing()}
                                <Switch
                                    checked={source.isActive}
                                    disabled={togglingSourceId === source.id || isDrivePending}
                                    onCheckedChange={(next) => toggleSource(source, next)}
                                    aria-label={`Sync ${source.name}`} />
                                <DropdownMenu.Root>
                                    <DropdownMenu.Trigger>
                                        {#snippet child({ props })}
                                            <Button
                                                {...props}
                                                size="icon-sm"
                                                variant="ghost"
                                                aria-label={`More actions for ${source.name}`}>
                                                <MoreHorizontal />
                                            </Button>
                                        {/snippet}
                                    </DropdownMenu.Trigger>
                                    <DropdownMenu.Content align="end">
                                        {#if source.sourceType === 'google_drive'}
                                            <DropdownMenu.Item
                                                onSelect={() => openDriveScope(source)}>
                                                {isDrivePending
                                                    ? 'Choose folders'
                                                    : 'Manage folders'}
                                            </DropdownMenu.Item>
                                            <DropdownMenu.Separator />
                                        {/if}
                                        {#if loginForm}
                                            <DropdownMenu.Item
                                                onSelect={() =>
                                                    (activeLogin = {
                                                        form: loginForm,
                                                        sourceId: source.id,
                                                    })}>
                                                {changeLoginLabel(loginForm.fields)}
                                            </DropdownMenu.Item>
                                            <DropdownMenu.Separator />
                                        {/if}
                                        <DropdownMenu.Item
                                            variant="destructive"
                                            onSelect={() => (sourceToDisconnect = source)}>
                                            Disconnect
                                        </DropdownMenu.Item>
                                    </DropdownMenu.Content>
                                </DropdownMenu.Root>
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
            {:else}
                <div class="border-border border-y">
                    <EmptyState
                        size="inline"
                        title="No connections yet"
                        description="Connect an app below and Omni can search and act as you in it." />
                </div>
            {/if}
        </Section>

        <Section title="Available">
            {#if data.availableToConnect.length > 0}
                <List label="Available connections">
                    {#each data.availableToConnect as connector (connector.id)}
                        <ListRow title={connector.name} meta={connector.description}>
                            {#snippet icon()}
                                {@render connectorLogo(
                                    (connector.id === 'google' ? googleLogo : null) ??
                                        getSourceIconPath(connector.connectableSourceTypes[0]),
                                    Plug,
                                )}
                            {/snippet}
                            {#snippet trailing()}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    aria-label={`Connect ${connector.name}`}
                                    onclick={() => startConnect(connector)}>Connect</Button>
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
            {:else if data.missingOAuthApps.length === 0}
                <div class="border-border border-y">
                    <EmptyState
                        size="inline"
                        title="No apps to connect"
                        description="There are no more apps that you can connect yourself." />
                </div>
            {/if}
            {#each data.missingOAuthApps as app, index (index)}
                <div class="mt-4 first:mt-0">
                    <OAuthAppPrompt status={app} isAdmin={data.user.role === 'admin'} />
                </div>
            {/each}
        </Section>

        {#if data.orgRows.length > 0}
            <Section
                title="From your organization"
                description="Connected by your admin and already available to you.">
                <List label="Provided by your organization">
                    {#each data.orgRows as row (row.id)}
                        <ListRow title={row.name} meta={orgRowMeta(row)}>
                            {#snippet icon()}
                                {@render connectorLogo(
                                    (row.id === 'google' ? googleLogo : null) ??
                                        getSourceIconPath(row.sourceType),
                                    Plug,
                                )}
                            {/snippet}
                            {#snippet status()}
                                {#if row.signIn && !row.signIn.signedIn}
                                    <StatusBadge tone="warning" label="Not signed in" />
                                {/if}
                            {/snippet}
                            {#snippet trailing()}
                                {#if row.oauthApp?.state === 'missing'}
                                    <!-- The warning at the top of the page covers this. -->
                                {:else if row.signIn && !row.signIn.signedIn}
                                    {@const url = signInUrl(row.signIn.url)}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        class="cursor-pointer"
                                        aria-label={`Sign in to ${row.name}`}
                                        href={url}
                                        onclick={(event: MouseEvent) =>
                                            connectorOAuthLinkClick(event, url)}>Sign in</Button>
                                {:else if row.signIn?.writeAccessUrl}
                                    {@const url = signInUrl(row.signIn.writeAccessUrl)}
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        class="cursor-pointer"
                                        aria-label={`Allow write access to ${row.name}`}
                                        href={url}
                                        onclick={(event: MouseEvent) =>
                                            connectorOAuthLinkClick(event, url)}>
                                        Allow write access
                                    </Button>
                                {/if}
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
            </Section>
        {/if}

        {#if data.alwaysAllowedActions.length > 0}
            <Section
                title="Actions you always allow"
                description={data.skipApprovalsEnabled
                    ? "Omni doesn't ask before it does the same kind of action as these."
                    : 'Your admin has turned this off, so Omni asks before these for now.'}>
                <List label="Actions you always allow">
                    {#each data.alwaysAllowedActions as action (action.id)}
                        <ListRow
                            title={action.title}
                            meta={action.example}
                            muted={!data.skipApprovalsEnabled}>
                            {#snippet icon()}
                                {@render connectorLogo(getSourceIconPath(action.sourceType), Plug)}
                            {/snippet}
                            {#snippet trailing()}
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    class="cursor-pointer"
                                    aria-label={`Remove ${action.title}`}
                                    disabled={removingActionId !== null}
                                    onclick={() => removeAlwaysAllowed(action.id)}>Remove</Button>
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
            </Section>
        {/if}
    </div>
</PageContainer>

<Dialog.Root
    open={driveToConfigure !== null}
    onOpenChange={(open) => {
        if (!open && !isSavingDriveScope) driveToConfigure = null
    }}>
    <Dialog.Content class="sm:max-w-2xl">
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
                disabled={isSavingDriveScope}
                onclick={() => (driveToConfigure = null)}>Cancel</Button>
            <Button loading={isSavingDriveScope} onclick={saveDriveScope}>
                Save and start indexing
            </Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

{#if data.connectorDeployment}
    <ConnectorNotEnabledDialog
        connector={notEnabled}
        deployment={data.connectorDeployment}
        isAdmin={data.user.role === 'admin'}
        onClose={() => (notEnabled = null)} />
{/if}

{#if activeLogin}
    <UserLoginDialog
        form={activeLogin.form}
        sourceId={activeLogin.sourceId}
        onDone={loginDone}
        onClose={() => (activeLogin = null)} />
{/if}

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

<ConfirmDialog
    bind:open={showDriveScopeWarning}
    title="Change Google Drive folders?"
    description="Omni starts a full sync with the new selection. New files are added, and files you removed may stay searchable until a later cleanup."
    confirmLabel="Save and start indexing"
    onConfirm={submitDriveScope}
    onCancel={() => (showDriveScopeWarning = false)} />

<ConfirmDialog
    bind:open={
        () => sourceToDisconnect !== null,
        (value) => {
            if (!value) sourceToDisconnect = null
        }
    }
    title={`Disconnect ${sourceToDisconnect?.name ?? ''}?`}
    description="Omni stops syncing this account. You can connect it again at any time. Indexed data is removed."
    confirmLabel="Disconnect"
    destructive
    onConfirm={confirmDisconnect}
    onCancel={() => (sourceToDisconnect = null)} />
