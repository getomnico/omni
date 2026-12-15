<script lang="ts">
    import { enhance } from '$app/forms'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import * as RadioGroup from '$lib/components/ui/radio-group'
    import * as Popover from '$lib/components/ui/popover'
    import { Chip, InlineAlert, SaveBar, Section, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Search, Loader2 } from '@lucide/svelte'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()

    let enabled = $state(data.source.isActive)
    let userFilterMode = $state(data.source.userFilterMode || 'all')
    let selectedUsers = $state<string[]>([])

    let searchQuery = $state('')
    let searchResults = $state<
        Array<{
            id: string
            displayName: string
            mail: string | null
            userPrincipalName: string
        }>
    >([])
    let isSearching = $state(false)
    let searchDebounceTimer: ReturnType<typeof setTimeout>

    let popoverOpen = $state(false)

    let filteredResults = $derived(
        searchResults.filter((user) => !selectedUsers.includes(getUserEmail(user).toLowerCase())),
    )

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalEnabled = data.source.isActive
    let originalUserFilterMode = data.source.userFilterMode || 'all'
    let originalSelectedUsers: string[] = []

    function getUserEmail(user: { mail: string | null; userPrincipalName: string }): string {
        return user.mail || user.userPrincipalName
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
                    params: { query: searchQuery.trim() },
                }),
            })
            if (response.ok) {
                const result = await response.json()
                if (result.status === 'success' && result.result?.users) {
                    searchResults = result.result.users
                    popoverOpen = searchResults.length > 0
                } else {
                    searchResults = []
                    popoverOpen = false
                }
            } else {
                console.error('Failed to search users')
                searchResults = []
                popoverOpen = false
            }
        } catch (error) {
            console.error('Error searching users:', error)
            searchResults = []
            popoverOpen = false
        } finally {
            isSearching = false
        }
    }

    function handleSearchInput() {
        clearTimeout(searchDebounceTimer)
        if (searchQuery.trim().length < 2) {
            searchResults = []
            popoverOpen = false
            return
        }
        searchDebounceTimer = setTimeout(() => {
            searchUsers()
        }, 300)
    }

    function handleSearchKeydown(e: KeyboardEvent) {
        if (e.key === 'Enter') {
            e.preventDefault()
            const query = searchQuery.trim().toLowerCase()
            if (query.includes('@') && !selectedUsers.includes(query)) {
                selectedUsers = [...selectedUsers, query]
                searchQuery = ''
                searchResults = []
                popoverOpen = false
            }
        }
    }

    function addUser(email: string) {
        const normalized = email.toLowerCase()
        if (!selectedUsers.includes(normalized)) {
            selectedUsers = [...selectedUsers, normalized]
        }
        searchQuery = ''
        searchResults = []
        popoverOpen = false
    }

    function removeUser(email: string) {
        selectedUsers = selectedUsers.filter((u) => u !== email)
    }

    function validateForm() {
        formErrors = []

        if (enabled && userFilterMode === 'whitelist' && selectedUsers.length === 0) {
            formErrors = [...formErrors, 'Whitelist mode requires at least one user']
            return false
        }

        return true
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
        const usersChanged =
            JSON.stringify(selectedUsers.sort()) !== JSON.stringify(originalSelectedUsers.sort())

        hasUnsavedChanges =
            enabled !== originalEnabled || userFilterMode !== originalUserFilterMode || usersChanged
    })
</script>

<svelte:head>
    <title>Configure {data.source.name} - Microsoft 365</title>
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

    <Section
        title="User access"
        description="Control which Microsoft 365 users get their data indexed.">
        <div class="space-y-4">
            <RadioGroup.Root bind:value={userFilterMode} name="userFilterMode" disabled={!enabled}>
                <div class="flex items-start space-x-3">
                    <RadioGroup.Item value="all" id="all" />
                    <Label for="all">
                        <div>
                            <div class="text-sm font-medium">All users</div>
                            <div class="text-muted-foreground text-sm">
                                Index data for all Microsoft 365 users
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
                                Only index data from selected users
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
                    <Popover.Root bind:open={popoverOpen} onOpenChange={() => {}}>
                        <Popover.Trigger
                            class="w-full"
                            onclick={(e: MouseEvent) => e.preventDefault()}>
                            <div class="relative">
                                <Search
                                    class="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                                <Input
                                    bind:value={searchQuery}
                                    oninput={handleSearchInput}
                                    onkeydown={handleSearchKeydown}
                                    placeholder="Search users by name or email..."
                                    aria-label="Search users"
                                    class="px-10 py-1" />
                                {#if isSearching}
                                    <Loader2
                                        class="absolute top-1/2 right-3 size-4 -translate-y-1/2 animate-spin" />
                                {/if}
                            </div>
                        </Popover.Trigger>
                        <Popover.Content
                            align="start"
                            sideOffset={4}
                            class="max-h-48 w-[var(--bits-popover-anchor-width)] overflow-y-auto p-1"
                            onOpenAutoFocus={(e) => e.preventDefault()}>
                            {#each filteredResults as user}
                                <button
                                    type="button"
                                    onclick={() => addUser(getUserEmail(user))}
                                    class="hover:bg-muted flex w-full items-center rounded px-2 py-1.5 text-left text-sm">
                                    <div>
                                        <div class="font-medium">
                                            {user.displayName}
                                        </div>
                                        <div class="text-muted-foreground">
                                            {getUserEmail(user)}
                                        </div>
                                    </div>
                                </button>
                            {/each}
                        </Popover.Content>
                    </Popover.Root>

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

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            userFilterMode = originalUserFilterMode
            selectedUsers = [...originalSelectedUsers]
            searchQuery = ''
            formErrors = []
        }} />
</form>
