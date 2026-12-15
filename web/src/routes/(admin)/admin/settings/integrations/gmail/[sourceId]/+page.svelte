<script lang="ts">
    import { enhance } from '$app/forms'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import * as RadioGroup from '$lib/components/ui/radio-group'
    import { Badge } from '$lib/components/ui/badge'
    import { Chip, InlineAlert, SaveBar, Section, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Search, Loader2 } from '@lucide/svelte'
    import GoogleServiceAccountForm from '$lib/components/google-service-account-form.svelte'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import type { GoogleDirectoryUser, SearchUsersResponse } from '$lib/types/search'
    import { AuthType } from '$lib/types'
    import type { ConnectorActionResponse } from '$lib/types'

    let { data }: PageProps = $props()
    const isJwt = data.authType === AuthType.JWT
    const isOAuth = data.authType === AuthType.OAUTH

    let enabled = $state(data.source.isActive)
    let userFilterMode = $state(data.source.userFilterMode || 'all')
    let selectedUsers = $state<string[]>([])

    let serviceAccountJson = $state('')
    let principalEmail = $state(data.principalEmail)
    let domain = $state(data.domain)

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

        if (enabled && userFilterMode === 'whitelist' && selectedUsers.length === 0) {
            formErrors = [...formErrors, 'Whitelist mode requires at least one user']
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

        hasUnsavedChanges =
            enabled !== originalEnabled ||
            userFilterMode !== originalUserFilterMode ||
            usersChanged ||
            principalEmail !== originalPrincipalEmail ||
            domain !== originalDomain ||
            serviceAccountJson.trim().length > 0
    })
</script>

<svelte:head>
    <title>Configure Gmail - {data.source.name}</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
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
    }}>
    {#if formErrors.length > 0}
        <InlineAlert
            tone="danger"
            title="Couldn't save the configuration"
            description={formErrors.join(' ')} />
    {/if}

    <Section title="Sync">
        <SettingRows>
            <SourcePauseRow bind:enabled />
        </SettingRows>
    </Section>

    {#if isOAuth}
        <Section
            title="Connection"
            description="Connected via OAuth{data.principalEmail
                ? ` as ${data.principalEmail}`
                : ''}.">
            <InlineAlert
                tone="info"
                title="Managed by the connecting user"
                description="This source was set up via Google OAuth. To reconnect or change the authenticated account, the owner must manage it from their own integrations settings." />
        </Section>
    {:else if isJwt}
        <Section
            title="Credentials"
            description="Service account credentials used to impersonate Workspace users.">
            <div class="space-y-4">
                <GoogleServiceAccountForm
                    bind:serviceAccountJson
                    bind:principalEmail
                    bind:domain
                    hasStoredKey={data.hasStoredKey} />
                {#if data.driveSiblingId}
                    <InlineAlert
                        tone="info"
                        title="Google Drive uses a separate credential copy"
                        description="Updating the service account key here only rotates it for Gmail. If you want to rotate the key for Google Drive too, open the Drive source settings and replace it there as well." />
                {/if}
            </div>
        </Section>

        <Section
            title="User access"
            description="Control which Workspace users get their email indexed.">
            <div class="space-y-4">
                <RadioGroup.Root
                    bind:value={userFilterMode}
                    name="userFilterMode"
                    disabled={!enabled}>
                    <div class="flex items-start space-x-3">
                        <RadioGroup.Item value="all" id="all" />
                        <Label for="all">
                            <div>
                                <div class="text-sm font-medium">All users</div>
                                <div class="text-muted-foreground text-sm">
                                    Index emails for all Google Workspace users
                                </div>
                            </div>
                        </Label>
                    </div>

                    <div class="flex items-start space-x-3">
                        <RadioGroup.Item value="whitelist" id="whitelist" />
                        <Label for="whitelist">
                            <div>
                                <div class="text-sm font-medium">Specific users</div>
                                <div class="text-muted-foreground text-sm">
                                    Only index emails from selected users
                                </div>
                            </div>
                        </Label>
                    </div>

                    <div class="flex items-start space-x-3">
                        <RadioGroup.Item value="blacklist" id="blacklist" />
                        <Label for="blacklist">
                            <div>
                                <div class="text-sm font-medium">Exclude users</div>
                                <div class="text-muted-foreground text-sm">
                                    Index all users except selected ones
                                </div>
                            </div>
                        </Label>
                    </div>
                </RadioGroup.Root>

                {#if enabled && userFilterMode !== 'all'}
                    <div class="space-y-2">
                        <div class="relative">
                            <Search
                                class="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                            <Input
                                bind:value={searchQuery}
                                oninput={handleSearchInput}
                                placeholder="Search users..."
                                aria-label="Search users"
                                class="px-10 py-1" />
                            {#if isSearching}
                                <Loader2
                                    class="absolute top-1/2 right-3 size-4 -translate-y-1/2 animate-spin" />
                            {/if}
                        </div>

                        {#if searchResults.length > 0}
                            <div class="max-h-32 overflow-y-auto rounded-md border p-1">
                                {#each searchResults.filter((user) => !selectedUsers.includes(user.email)) as user}
                                    <button
                                        type="button"
                                        onclick={() => addUser(user.email)}
                                        class="hover:bg-muted flex w-full items-center justify-between rounded px-2 py-1 text-left text-sm">
                                        <div>
                                            <div class="font-medium">
                                                {user.name}
                                            </div>
                                            <div class="text-muted-foreground">
                                                {user.email}
                                            </div>
                                        </div>
                                        {#if user.isAdmin}
                                            <Badge>Admin</Badge>
                                        {/if}
                                    </button>
                                {/each}
                            </div>
                        {/if}

                        {#if selectedUsers.length > 0}
                            <div class="space-y-2">
                                <div class="text-sm font-medium">
                                    {userFilterMode === 'whitelist'
                                        ? 'Included users'
                                        : 'Excluded users'}
                                </div>
                                <div class="flex flex-wrap gap-2">
                                    {#each selectedUsers as email}
                                        <Chip
                                            onRemove={() => removeUser(email)}
                                            removeLabel="Remove {email}">
                                            {email}
                                        </Chip>
                                    {/each}
                                </div>
                            </div>
                        {/if}
                    </div>
                {/if}

                {#each selectedUsers as email}
                    <input
                        type="hidden"
                        name={userFilterMode === 'whitelist' ? 'userWhitelist' : 'userBlacklist'}
                        value={email} />
                {/each}
            </div>
        </Section>
    {/if}

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            userFilterMode = originalUserFilterMode
            selectedUsers = [...originalSelectedUsers]
            principalEmail = originalPrincipalEmail
            domain = originalDomain
            serviceAccountJson = ''
            formErrors = []
        }} />
</form>
