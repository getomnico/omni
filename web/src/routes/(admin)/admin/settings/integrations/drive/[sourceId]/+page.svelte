<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import { Switch } from '$lib/components/ui/switch'
    import * as RadioGroup from '$lib/components/ui/radio-group'
    import * as Card from '$lib/components/ui/card'
    import * as Alert from '$lib/components/ui/alert'
    import { Badge } from '$lib/components/ui/badge'
    import { Search, X, AlertCircle, Info, Loader2 } from '@lucide/svelte'
    import GoogleServiceAccountForm from '$lib/components/google-service-account-form.svelte'
    import GoogleDriveFolderSelector from '$lib/components/google-drive-folder-selector.svelte'
    import type { FolderPathFilter } from '$lib/components/google-drive-folder-selector.types'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import type { GoogleDirectoryUser, SearchUsersResponse } from '$lib/types/search'
    import { AuthType } from '$lib/types'
    import type { ConnectorActionResponse } from '$lib/types'
    import googleDriveLogo from '$lib/images/icons/google-drive.svg'

    let { data }: PageProps = $props()
    const isJwt = data.authType === AuthType.JWT
    const isOAuth = data.authType === AuthType.OAUTH
    const isSaDirect = data.isSaDirect === true

    // SA-direct access validation state (re-run before Save).
    let saAccessValidation = $state<
        Record<string, { ok: boolean; role: string | null; error: string | null }>
    >({})
    let saValidating = $state(false)

    let enabled = $state(data.source.isActive)
    let userFilterMode = $state(
        data.maxSyncedUsers ? 'whitelist' : data.source.userFilterMode || 'all',
    )
    let selectedUsers = $state<string[]>([])

    let serviceAccountJson = $state('')
    let principalEmail = $state(data.principalEmail)
    let domain = $state(data.domain)

    let folderFilters = $state<FolderPathFilter[]>(
        (Array.isArray(data.folderPathFilters) ? data.folderPathFilters : []) as FolderPathFilter[],
    )
    let folderSelectorRevision = $state(0)
    let folderFiltersBeforeCredentialReplacement = $state<FolderPathFilter[] | null>(null)

    function handleCredentialChange() {
        folderFilters = []
        folderSelectorRevision += 1
    }

    function handleAccountDetailsChange() {
        folderFiltersBeforeCredentialReplacement = null
        handleCredentialChange()
    }

    function handleCredentialReplacementStart() {
        folderFiltersBeforeCredentialReplacement = [...folderFilters]
    }

    function handleCredentialReplacementCancel() {
        if (folderFiltersBeforeCredentialReplacement === null) return
        folderFilters = folderFiltersBeforeCredentialReplacement
        folderFiltersBeforeCredentialReplacement = null
        folderSelectorRevision += 1
    }

    let searchQuery = $state('')
    let searchResults = $state<GoogleDirectoryUser[]>([])
    let isSearching = $state(false)
    let searchDebounceTimer: ReturnType<typeof setTimeout>

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalEnabled = data.source.isActive
    let originalUserFilterMode = data.source.userFilterMode || 'all'
    let originalSelectedUsers: string[] = []
    let originalPrincipalEmail = data.principalEmail
    let originalDomain = data.domain
    let originalFolderFilters = $state<FolderPathFilter[]>([...folderFilters])

    function driveFolderScopeChanged(): boolean {
        return (
            JSON.stringify(folderFilters.map((filter) => filter.id).sort()) !==
            JSON.stringify(originalFolderFilters.map((filter) => filter.id).sort())
        )
    }

    async function searchUsers() {
        if (searchQuery.trim().length < 2) {
            searchResults = []
            return
        }

        isSearching = true
        try {
            const response = await fetch(`/api/sources/${data.source.id}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    action: 'search_users',
                    params: { q: searchQuery, limit: 20 },
                }),
            })
            if (response.ok) {
                const result =
                    (await response.json()) as ConnectorActionResponse<SearchUsersResponse>
                const statusOk = result.status === 'ok' || result.status === 'success'
                if (statusOk && result.result?.users) {
                    searchResults = result.result.users.filter(
                        (user: GoogleDirectoryUser) => !user.suspended,
                    )
                } else {
                    searchResults = []
                }
            } else {
                console.error('Failed to search users')
                searchResults = []
            }
        } catch (error) {
            console.error('Error searching users:', error)
            searchResults = []
        } finally {
            isSearching = false
        }
    }

    function handleSearchInput() {
        clearTimeout(searchDebounceTimer)
        searchDebounceTimer = setTimeout(() => {
            searchUsers()
        }, 300)
    }

    function addUser(email: string) {
        if (!selectedUsers.includes(email)) {
            selectedUsers = [...selectedUsers, email]
        }
        searchQuery = ''
        searchResults = []
    }

    function removeUser(email: string) {
        selectedUsers = selectedUsers.filter((u) => u !== email)
    }

    function validateForm() {
        formErrors = []

        if (!isJwt) {
            return true
        }

        if (isSaDirect) {
            // SA-direct does not impersonate an admin user, but group
            // membership sync still requires the Workspace domain.
            if (!domain.trim()) {
                formErrors = [
                    ...formErrors,
                    'Organization domain is required for SA-direct group membership sync',
                ]
            }
            if (folderFilters.length === 0) {
                formErrors = [...formErrors, 'At least one shared drive is required']
            }
            if (folderFilters.some((f) => f.kind !== 'shared_drive_root')) {
                formErrors = [...formErrors, 'SA-direct supports whole shared drives only']
            }
            if (serviceAccountJson.trim()) {
                try {
                    JSON.parse(serviceAccountJson)
                } catch {
                    formErrors = [...formErrors, 'Service account JSON is not valid JSON']
                }
            }
            return formErrors.length === 0
        }

        if (enabled && userFilterMode === 'whitelist' && selectedUsers.length === 0) {
            formErrors = [...formErrors, 'Whitelist mode requires at least one user']
        }
        if (data.maxSyncedUsers && enabled && selectedUsers.length > data.maxSyncedUsers) {
            formErrors = [...formErrors, `Your plan syncs up to ${data.maxSyncedUsers} users`]
        }

        if (!principalEmail.trim()) {
            formErrors = [...formErrors, 'Admin email is required']
        }
        if (!domain.trim()) {
            formErrors = [...formErrors, 'Organization domain is required']
        }

        if (serviceAccountJson.trim()) {
            try {
                JSON.parse(serviceAccountJson)
            } catch {
                formErrors = [...formErrors, 'Service account JSON is not valid JSON']
            }
        }

        return formErrors.length === 0
    }

    onMount(() => {
        if (data.source.userWhitelist) {
            const whitelist =
                typeof data.source.userWhitelist === 'string'
                    ? JSON.parse(data.source.userWhitelist)
                    : data.source.userWhitelist
            if (userFilterMode === 'whitelist') {
                selectedUsers = Array.isArray(whitelist) ? whitelist : []
                originalSelectedUsers = [...selectedUsers]
            }
        }
        if (data.source.userBlacklist) {
            const blacklist =
                typeof data.source.userBlacklist === 'string'
                    ? JSON.parse(data.source.userBlacklist)
                    : data.source.userBlacklist
            if (userFilterMode === 'blacklist') {
                selectedUsers = Array.isArray(blacklist) ? blacklist : []
                originalSelectedUsers = [...selectedUsers]
            }
        }

        beforeUnloadHandler = (e: BeforeUnloadEvent) => {
            if (hasUnsavedChanges && !skipUnsavedCheck) {
                e.preventDefault()
                e.returnValue = ''
            }
        }

        window.addEventListener('beforeunload', beforeUnloadHandler)

        return () => {
            if (beforeUnloadHandler) {
                window.removeEventListener('beforeunload', beforeUnloadHandler)
            }
        }
    })

    beforeNavigate(({ cancel }) => {
        if (hasUnsavedChanges && !skipUnsavedCheck) {
            const shouldLeave = confirm(
                'You have unsaved changes. Are you sure you want to leave this page?',
            )
            if (!shouldLeave) {
                cancel()
            }
        }
    })

    $effect(() => {
        if (!isJwt) {
            hasUnsavedChanges = enabled !== originalEnabled
            return
        }

        const usersChanged =
            JSON.stringify(selectedUsers.sort()) !== JSON.stringify(originalSelectedUsers.sort())

        const foldersChanged = driveFolderScopeChanged()

        if (isSaDirect) {
            hasUnsavedChanges =
                enabled !== originalEnabled ||
                foldersChanged ||
                serviceAccountJson.trim().length > 0 ||
                domain !== originalDomain
            return
        }

        hasUnsavedChanges =
            enabled !== originalEnabled ||
            userFilterMode !== originalUserFilterMode ||
            usersChanged ||
            foldersChanged ||
            principalEmail !== originalPrincipalEmail ||
            domain !== originalDomain ||
            serviceAccountJson.trim().length > 0
    })
</script>

<svelte:head>
    <title>Configure Google Drive - {data.source.name}</title>
</svelte:head>
{#if formErrors.length > 0}
    <Alert.Root variant="destructive" class="mb-6">
        <AlertCircle class="h-4 w-4" />
        <Alert.Title>Configuration Error</Alert.Title>
        <Alert.Description>
            <ul class="list-inside list-disc">
                {#each formErrors as error}
                    <li>{error}</li>
                {/each}
            </ul>
        </Alert.Description>
    </Alert.Root>
{/if}

<form
    method="POST"
    use:enhance={() => {
        if (!validateForm()) {
            return async () => {}
        }
        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                hasUnsavedChanges = false

                if (beforeUnloadHandler) {
                    window.removeEventListener('beforeunload', beforeUnloadHandler)
                    beforeUnloadHandler = null
                }
            }

            await update()
            isSubmitting = false
        }
    }}
    class="space-y-4">
    <Card.Root class="relative">
        <Card.Header>
            <div class="flex items-start justify-between">
                <div>
                    <Card.Title class="flex items-center gap-2">
                        <img src={googleDriveLogo} alt="Google Drive" class="h-5 w-5" />
                        {data.source.name}
                    </Card.Title>
                    <Card.Description class="mt-1">
                        Index documents, spreadsheets, presentations, and files
                    </Card.Description>
                </div>
                <div class="flex items-center gap-2">
                    <Label for="enabled" class="text-sm">Enabled</Label>
                    <Switch
                        id="enabled"
                        bind:checked={enabled}
                        name="enabled"
                        class="cursor-pointer" />
                </div>
            </div>
        </Card.Header>
        <Card.Content class="space-y-6">
            {#if isOAuth}
                <div class="space-y-2">
                    <h3 class="text-sm font-medium">Connection</h3>
                    <p class="text-muted-foreground text-xs">
                        Connected via OAuth{data.principalEmail
                            ? ` as ${data.principalEmail}`
                            : ''}.
                    </p>
                    <Alert.Root>
                        <Info class="h-4 w-4" />
                        <Alert.Title>Managed by the connecting user</Alert.Title>
                        <Alert.Description>
                            This source was set up via Google OAuth. To reconnect or change the
                            authenticated account, the owner must manage it from their own
                            Integrations settings.
                        </Alert.Description>
                    </Alert.Root>
                    <Alert.Root variant="default" class="mt-2">
                        <Info class="h-4 w-4" />
                        <Alert.Title>Folder-level filtering managed by the owner</Alert.Title>
                        <Alert.Description>
                            This org-source admin screen does not edit OAuth folder scope. Personal
                            OAuth Drive owners can choose folders from their personal Integrations
                            page; this org-wide OAuth source continues to index all accessible
                            files.
                        </Alert.Description>
                    </Alert.Root>
                </div>
            {:else if isJwt}
                {#if isSaDirect}
                    <div class="space-y-4">
                        <Alert.Root variant="default">
                            <Info class="h-4 w-4" />
                            <Alert.Title>Shared drive sync</Alert.Title>
                            <Alert.Description>
                                This source syncs selected shared drives as the service account
                                itself. Permissions come from each drive's members.
                            </Alert.Description>
                        </Alert.Root>

                        <GoogleServiceAccountForm
                            bind:serviceAccountJson
                            bind:domain
                            mode="sa-direct"
                            hasStoredKey={data.hasStoredKey}
                            showSaDirectInfo={false}
                            showDomain
                            onCredentialsChange={handleCredentialChange}
                            onAccountDetailsChange={handleAccountDetailsChange}
                            onCredentialReplacementStart={handleCredentialReplacementStart}
                            onCredentialReplacementCancel={handleCredentialReplacementCancel} />

                        {#key folderSelectorRevision}
                            <GoogleDriveFolderSelector
                                bind:selected={folderFilters}
                                sourceId={data.source.id}
                                {serviceAccountJson}
                                authMode="service_account_direct"
                                label="Shared Drives to Index"
                                description="Select one or more whole shared drives to index."
                                disabled={!enabled} />
                        {/key}
                        <input
                            type="hidden"
                            name="folder_path_filters"
                            value={JSON.stringify(folderFilters)} />
                        {#if driveFolderScopeChanged()}
                            <Alert.Root variant="default">
                                <Info class="h-4 w-4" />
                                <Alert.Title>Folder selection changed</Alert.Title>
                                <Alert.Description>
                                    Saving starts a full sync. Files removed from the selection may
                                    remain searchable until a later cleanup.
                                </Alert.Description>
                            </Alert.Root>
                        {/if}
                    </div>
                {:else}
                    <div class="space-y-4">
                        <GoogleServiceAccountForm
                            bind:serviceAccountJson
                            bind:principalEmail
                            bind:domain
                            hasStoredKey={data.hasStoredKey}
                            onCredentialsChange={handleCredentialChange}
                            onAccountDetailsChange={handleAccountDetailsChange}
                            onCredentialReplacementStart={handleCredentialReplacementStart}
                            onCredentialReplacementCancel={handleCredentialReplacementCancel} />

                        {#if data.gmailSiblingId}
                            <Alert.Root>
                                <Info class="h-4 w-4" />
                                <Alert.Title>Gmail uses a separate credential copy</Alert.Title>
                                <Alert.Description>
                                    Updating the service account key here only rotates it for Google
                                    Drive. If you want to rotate the key for Gmail too, open the
                                    Gmail source settings and replace it there as well.
                                </Alert.Description>
                            </Alert.Root>
                        {/if}
                    </div>

                    <!-- Folder Path Filter (JWT only) -->
                    <div class="space-y-4 border-t pt-6">
                        {#key folderSelectorRevision}
                            <GoogleDriveFolderSelector
                                bind:selected={folderFilters}
                                sourceId={data.source.id}
                                {serviceAccountJson}
                                {principalEmail}
                                {domain}
                                label="Drive Folder Filters"
                                description="Optionally restrict indexing to specific shared drives or any accessible folder. All sub-folders within a selected item are included."
                                disabled={!enabled} />
                        {/key}
                        <!-- Hidden form value to submit folder filters (always present for JWT, even when empty) -->
                        <input
                            type="hidden"
                            name="folder_path_filters"
                            value={JSON.stringify(folderFilters)} />
                        {#if driveFolderScopeChanged()}
                            <Alert.Root variant="default">
                                <Info class="h-4 w-4" />
                                <Alert.Title>Folder selection changed</Alert.Title>
                                <Alert.Description>
                                    Saving starts a full sync. Files removed from the selection may
                                    remain searchable until a later cleanup.
                                </Alert.Description>
                            </Alert.Root>
                        {/if}
                    </div>

                    <div class="space-y-4 border-t pt-6">
                        <div>
                            <h3 class="text-sm font-medium">User Access Control</h3>
                            <p class="text-muted-foreground text-xs">
                                Control which Workspace users get their Drive files indexed.
                            </p>
                        </div>
                        <RadioGroup.Root
                            bind:value={userFilterMode}
                            name="userFilterMode"
                            disabled={!enabled}>
                            {#if !data.maxSyncedUsers}
                                <div class="flex items-start space-x-3">
                                    <RadioGroup.Item value="all" id="all" />
                                    <Label for="all" class="cursor-pointer">
                                        <div>
                                            <div class="text-sm font-medium">All Users</div>
                                            <div class="text-muted-foreground text-xs">
                                                Index Drive files for all Google Workspace users
                                            </div>
                                        </div>
                                    </Label>
                                </div>
                            {/if}

                            <div class="flex items-start space-x-3">
                                <RadioGroup.Item value="whitelist" id="whitelist" />
                                <Label for="whitelist" class="cursor-pointer">
                                    <div>
                                        <div class="text-sm font-medium">Specific Users</div>
                                        <div class="text-muted-foreground text-xs">
                                            Only index Drive files from selected users
                                        </div>
                                    </div>
                                </Label>
                            </div>

                            {#if !data.maxSyncedUsers}
                                <div class="flex items-start space-x-3">
                                    <RadioGroup.Item value="blacklist" id="blacklist" />
                                    <Label for="blacklist" class="cursor-pointer">
                                        <div>
                                            <div class="text-sm font-medium">Exclude Users</div>
                                            <div class="text-muted-foreground text-xs">
                                                Index all users except selected ones
                                            </div>
                                        </div>
                                    </Label>
                                </div>
                            {/if}
                        </RadioGroup.Root>
                        {#if data.maxSyncedUsers}
                            <p class="text-muted-foreground text-xs">
                                Your plan syncs data for up to {data.maxSyncedUsers} users. Pick them
                                below.
                            </p>
                        {/if}

                        {#if enabled && userFilterMode !== 'all'}
                            <div class="space-y-3 border-t pt-4">
                                <div class="space-y-2">
                                    <div class="relative">
                                        <Search
                                            class="text-muted-foreground absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2" />
                                        <Input
                                            bind:value={searchQuery}
                                            oninput={handleSearchInput}
                                            placeholder="Search users..."
                                            class="px-10 py-1" />
                                        {#if isSearching}
                                            <Loader2
                                                class="absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 animate-spin" />
                                        {/if}
                                    </div>

                                    {#if searchResults.length > 0}
                                        <div class="max-h-32 overflow-y-auto rounded-md border p-1">
                                            {#each searchResults.filter((user) => !selectedUsers.includes(user.email)) as user}
                                                <button
                                                    type="button"
                                                    onclick={() => addUser(user.email)}
                                                    class="hover:bg-muted flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs">
                                                    <div>
                                                        <div class="font-medium">
                                                            {user.name}
                                                        </div>
                                                        <div class="text-muted-foreground">
                                                            {user.email}
                                                        </div>
                                                    </div>
                                                    {#if user.isAdmin}
                                                        <Badge variant="secondary" class="text-xs"
                                                            >Admin</Badge>
                                                    {/if}
                                                </button>
                                            {/each}
                                        </div>
                                    {/if}

                                    {#if selectedUsers.length > 0}
                                        <div class="space-y-2">
                                            <Label class="text-xs font-medium">
                                                {userFilterMode === 'whitelist'
                                                    ? 'Included Users'
                                                    : 'Excluded Users'}
                                            </Label>
                                            <div class="flex flex-wrap gap-2">
                                                {#each selectedUsers as email}
                                                    <div
                                                        class="bg-secondary text-secondary-foreground hover:bg-secondary/80 inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors">
                                                        <span>{email}</span>
                                                        <button
                                                            type="button"
                                                            onclick={() => removeUser(email)}
                                                            class="hover:bg-secondary-foreground/20 ml-1 rounded-full p-0.5 transition-colors"
                                                            aria-label="Remove {email}">
                                                            <X class="h-3 w-3" />
                                                        </button>
                                                    </div>
                                                {/each}
                                            </div>
                                        </div>
                                    {/if}
                                </div>
                            </div>
                        {/if}

                        {#each selectedUsers as email}
                            <input
                                type="hidden"
                                name={userFilterMode === 'whitelist'
                                    ? 'userWhitelist'
                                    : 'userBlacklist'}
                                value={email} />
                        {/each}
                    </div>
                {/if}
            {/if}
        </Card.Content>
        <Card.Footer class="flex justify-end">
            <Button
                type="submit"
                disabled={isSubmitting || !hasUnsavedChanges}
                class="cursor-pointer">
                {#if isSubmitting}
                    <Loader2 class="mr-2 h-4 w-4 animate-spin" />
                {/if}
                Save Configuration
            </Button>
        </Card.Footer>
    </Card.Root>
</form>
