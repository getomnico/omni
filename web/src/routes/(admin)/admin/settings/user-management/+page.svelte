<script lang="ts">
    import { enhance } from '$app/forms'
    import { deserialize } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import * as Select from '$lib/components/ui/select'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import * as Avatar from '$lib/components/ui/avatar'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import {
        ConfirmDialog,
        DataTable,
        EmptyState,
        PageContainer,
        PageHeader,
        StatusBadge,
        type DataTableColumn,
        type DataTableSort,
    } from '$lib/components/app'
    import { copyTextToClipboard } from '$lib/utils'
    import { formatDate, formatDateTime, formatRelativeDate } from '$lib/utils/datetime'
    import { toast } from 'svelte-sonner'
    import { MoreHorizontal, Plus, Search, Users } from '@lucide/svelte'
    import type { PageData, ActionData } from './$types'

    let { data, form }: { data: PageData; form: ActionData } = $props()

    type Role = 'admin' | 'user' | 'viewer'
    type UserRow = PageData['users'][number]
    type RoleFilter = 'all' | Role

    const PAGE_SIZE = 25

    const roleOptions: { value: Role; label: string }[] = [
        { value: 'viewer', label: 'Viewer' },
        { value: 'user', label: 'Member' },
        { value: 'admin', label: 'Admin' },
    ]

    const roleLabels: Record<Role, string> = {
        viewer: 'Viewer',
        user: 'Member',
        admin: 'Admin',
    }

    function parseRole(value: string): Role {
        const role = roleOptions.find((option) => option.value === value)
        if (!role) throw new Error(`Unknown user role: ${value}`)
        return role.value
    }

    const filterLabels: Record<RoleFilter, string> = {
        all: 'All roles',
        admin: 'Admins',
        user: 'Members',
        viewer: 'Viewers',
    }

    const columns: DataTableColumn[] = [
        { key: 'email', label: 'User' },
        { key: 'role', label: 'Role' },
        { key: 'status', label: 'Status' },
        { key: 'createdAt', label: 'Created', sortable: true },
        { key: 'lastActiveAt', label: 'Last active', sortable: true },
    ]

    let showCreateDialog = $state(false)
    let showEditDialog = $state(false)
    let showDeleteDialog = $state(false)
    let showPasswordDialog = $state(false)
    let isSubmitting = $state(false)
    const searchQuery = $derived(data.searchQuery)
    let roleFilter = $state<RoleFilter>('all')
    let sort = $state<DataTableSort>({ key: 'lastActiveAt', direction: 'desc' })
    let pageIndex = $state(0)

    let generatedPassword = $state('')
    let passwordUserEmail = $state('')

    let createForm = $state({ email: '', role: 'user' as Role })
    let editForm = $state({ userId: '', email: '', role: 'user' as Role })
    let deleteTarget = $state<UserRow | null>(null)
    let twoFactorTarget = $state<UserRow | null>(null)
    let showTwoFactorDialog = $state(false)

    const filtered = $derived(
        data.users.filter((user) => roleFilter === 'all' || user.role === roleFilter),
    )

    const sorted = $derived.by(() => {
        const key = sort.key === 'lastActiveAt' ? 'lastActiveAt' : 'createdAt'
        const direction = sort.direction === 'asc' ? 1 : -1
        return [...filtered].sort((a, b) => {
            const left = a[key] ? new Date(a[key]).getTime() : 0
            const right = b[key] ? new Date(b[key]).getTime() : 0
            return (left - right) * direction
        })
    })

    $effect(() => {
        const last = Math.max(0, Math.ceil(sorted.length / PAGE_SIZE) - 1)
        if (pageIndex > last) pageIndex = last
    })

    const pageRows = $derived(sorted.slice(pageIndex * PAGE_SIZE, (pageIndex + 1) * PAGE_SIZE))

    const pagination = $derived(
        sorted.length > PAGE_SIZE
            ? {
                  from: pageIndex * PAGE_SIZE + 1,
                  to: Math.min((pageIndex + 1) * PAGE_SIZE, sorted.length),
                  total: sorted.length,
                  onPrevious: () => (pageIndex -= 1),
                  onNext: () => (pageIndex += 1),
              }
            : undefined,
    )

    function onSort(key: string) {
        sort =
            sort.key === key
                ? { key, direction: sort.direction === 'asc' ? 'desc' : 'asc' }
                : { key, direction: 'desc' }
        pageIndex = 0
    }

    function initials(email: string): string {
        return email.slice(0, 2).toUpperCase()
    }

    function openCreateDialog() {
        createForm = { email: '', role: 'user' }
        showCreateDialog = true
    }

    function openEditDialog(user: UserRow) {
        editForm = { userId: user.id, email: user.email, role: parseRole(user.role) }
        showEditDialog = true
    }

    function openDeleteDialog(user: UserRow) {
        deleteTarget = user
        showDeleteDialog = true
    }

    async function copyPassword() {
        try {
            await copyTextToClipboard(generatedPassword)
            toast.success('Password copied')
        } catch {
            toast.error("Couldn't copy the password")
        }
    }

    async function postAction(action: string, userId: string): Promise<ActionData> {
        const body = new FormData()
        body.set('userId', userId)
        const response = await fetch(`?/${action}`, {
            method: 'POST',
            body,
            headers: { 'x-sveltekit-action': 'true' },
        })
        const result = deserialize(await response.text())
        if (result.type === 'error') throw new Error(result.error?.message ?? 'Request failed')
        if (result.type === 'failure') {
            throw new Error(String(result.data?.error ?? 'Request failed'))
        }
        await invalidateAll()
        return result.type === 'success' ? (result.data as ActionData) : null
    }

    async function resetPassword(user: UserRow) {
        try {
            const result = await postAction('resetPassword', user.id)
            if (result?.password) {
                generatedPassword = result.password
                passwordUserEmail = user.email
                showPasswordDialog = true
            }
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "Couldn't reset the password")
        }
    }

    async function resendInvite(user: UserRow) {
        try {
            await postAction('resendInvite', user.id)
            toast.success(`Invite sent to ${user.email}`)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "Couldn't send the invite")
        }
    }

    async function toggleActive(user: UserRow) {
        try {
            await postAction('toggleActive', user.id)
            toast.success(user.isActive ? 'User deactivated' : 'User activated')
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "Couldn't update the user")
        }
    }

    async function resetTwoFactor() {
        if (!twoFactorTarget) return
        await postAction('resetTwoFactor', twoFactorTarget.id)
        toast.success('Two-step verification reset')
    }

    async function deleteUser() {
        if (!deleteTarget) return
        await postAction('deleteUser', deleteTarget.id)
        toast.success('User deleted')
    }

    $effect(() => {
        if (form?.success) {
            isSubmitting = false
            if (form.action === 'createUser' && form.invited) {
                showCreateDialog = false
                toast.success(`Invite sent to ${form.email}`)
            } else if (form.action === 'createUser' && form.password) {
                showCreateDialog = false
                generatedPassword = form.password
                passwordUserEmail = form.email
                showPasswordDialog = true
                if (form.inviteFailed) {
                    toast.error("User added, but the invite email couldn't be sent")
                } else {
                    toast.success('User added')
                }
            } else if (form.action === 'updateUser') {
                showEditDialog = false
                toast.success('User updated')
            }
            invalidateAll()
        } else if (form?.error) {
            isSubmitting = false
            toast.error(form.error)
        }
    })
</script>

<svelte:head>
    <title>Users - Settings - Omni</title>
</svelte:head>

<PageContainer>
    <PageHeader title="Users" description="People with an Omni account.">
        {#snippet actions()}
            <Button onclick={openCreateDialog}>
                <Plus />
                Add user
            </Button>
        {/snippet}
    </PageHeader>

    <DataTable
        label="Users"
        {columns}
        rows={pageRows}
        rowKey={(user) => user.id}
        {sort}
        {onSort}
        {pagination}>
        {#snippet toolbar()}
            <form method="GET" class="relative w-full max-w-xs">
                <Search
                    class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                <Input
                    type="search"
                    name="search"
                    aria-label="Search users"
                    placeholder="Search users"
                    value={searchQuery}
                    class="pl-9" />
            </form>
            <Select.Root
                type="single"
                bind:value={roleFilter}
                onValueChange={() => (pageIndex = 0)}>
                <Select.Trigger class="min-w-40 cursor-pointer" aria-label="Filter by role">
                    {filterLabels[roleFilter]}
                </Select.Trigger>
                <Select.Content>
                    {#each Object.entries(filterLabels) as [value, label] (value)}
                        <Select.Item {value} {label} class="cursor-pointer">{label}</Select.Item>
                    {/each}
                </Select.Content>
            </Select.Root>
        {/snippet}

        {#snippet cell(user, column)}
            {#if column.key === 'email'}
                <span class="flex items-center gap-2 font-medium">
                    <Avatar.Root class="size-6">
                        <Avatar.Fallback
                            class="bg-accent text-muted-foreground text-xs font-medium">
                            {initials(user.email)}
                        </Avatar.Fallback>
                    </Avatar.Root>
                    <span class="max-w-xs truncate" title={user.email}>{user.email}</span>
                </span>
            {:else if column.key === 'role'}
                {roleLabels[parseRole(user.role)]}
            {:else if column.key === 'status'}
                {#if !user.isActive}
                    <StatusBadge tone="neutral" label="Deactivated" />
                {:else if !user.lastActiveAt}
                    <StatusBadge tone="neutral" label="Invited" />
                {:else if user.mustChangePassword}
                    <StatusBadge tone="neutral" label="Must change password" />
                {/if}
            {:else if column.key === 'createdAt'}
                <span class="text-muted-foreground">
                    {formatDate(user.createdAt, data.user.configuration)}
                </span>
            {:else if column.key === 'lastActiveAt'}
                <span class="text-muted-foreground">
                    {#if user.lastActiveAt}
                        <Tooltip.Provider delayDuration={300}>
                            <Tooltip.Root>
                                <Tooltip.Trigger class="cursor-default">
                                    {formatRelativeDate(user.lastActiveAt, data.user.configuration)}
                                </Tooltip.Trigger>
                                <Tooltip.Content>
                                    {formatDateTime(user.lastActiveAt, data.user.configuration)}
                                </Tooltip.Content>
                            </Tooltip.Root>
                        </Tooltip.Provider>
                    {:else}
                        Never
                    {/if}
                </span>
            {/if}
        {/snippet}

        {#snippet rowMenu(user)}
            <DropdownMenu.Root>
                <DropdownMenu.Trigger>
                    {#snippet child({ props })}
                        <Button
                            {...props}
                            variant="ghost"
                            size="icon-sm"
                            aria-label="Actions for {user.email}">
                            <MoreHorizontal />
                        </Button>
                    {/snippet}
                </DropdownMenu.Trigger>
                <DropdownMenu.Content align="end">
                    <DropdownMenu.Item onSelect={() => openEditDialog(user)}>
                        Edit user
                    </DropdownMenu.Item>
                    {#if user.id !== data.user.id}
                        {#if data.emailEnabled && user.isActive && !user.lastActiveAt}
                            <DropdownMenu.Item onSelect={() => resendInvite(user)}>
                                Resend invite
                            </DropdownMenu.Item>
                        {/if}
                        <DropdownMenu.Item onSelect={() => resetPassword(user)}>
                            Reset password
                        </DropdownMenu.Item>
                        {#if user.twoFactor}
                            <DropdownMenu.Item
                                onSelect={() => {
                                    twoFactorTarget = user
                                    showTwoFactorDialog = true
                                }}>
                                Reset two-step verification
                            </DropdownMenu.Item>
                        {/if}
                        <DropdownMenu.Item onSelect={() => toggleActive(user)}>
                            {user.isActive ? 'Deactivate' : 'Activate'}
                        </DropdownMenu.Item>
                        <DropdownMenu.Separator />
                        <DropdownMenu.Item
                            variant="destructive"
                            onSelect={() => openDeleteDialog(user)}>
                            Delete user
                        </DropdownMenu.Item>
                    {/if}
                </DropdownMenu.Content>
            </DropdownMenu.Root>
        {/snippet}

        {#snippet empty()}
            {#if data.searchQuery}
                <EmptyState
                    size="inline"
                    title={`No results for "${data.searchQuery}"`}
                    description="Check the spelling or try a shorter search.">
                    {#snippet action()}
                        <Button variant="outline" size="sm" href="?">Clear search</Button>
                    {/snippet}
                </EmptyState>
            {:else if roleFilter !== 'all'}
                <EmptyState
                    size="inline"
                    icon={Users}
                    title={`No ${filterLabels[roleFilter].toLowerCase()}`}
                    description="Choose another role to see more people." />
            {/if}
        {/snippet}
    </DataTable>
</PageContainer>

<ConfirmDialog
    bind:open={showTwoFactorDialog}
    title={`Reset two-step verification for ${twoFactorTarget?.email ?? ''}?`}
    description="Removes their authenticator app, passkeys and recovery codes, and signs them out everywhere. Do this only after you've confirmed who's asking."
    confirmLabel="Reset two-step verification"
    destructive
    errorTitle="Couldn't reset two-step verification"
    onConfirm={resetTwoFactor} />

<ConfirmDialog
    bind:open={showDeleteDialog}
    destructive
    typeToConfirm={deleteTarget?.email}
    title={`Delete user "${deleteTarget?.email ?? ''}"?`}
    description="Deletes the user's account, chats and own connections, with all their content. This cannot be undone."
    confirmLabel="Delete user"
    errorTitle="Couldn't delete the user"
    onConfirm={deleteUser} />

<Dialog.Root bind:open={showCreateDialog}>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>Add user</Dialog.Title>
            <Dialog.Description>
                {#if data.emailEnabled}
                    We'll email them a link to choose a password. The link expires in 7 days.
                {:else}
                    They get a temporary password, which they change when they first sign in.
                {/if}
            </Dialog.Description>
        </Dialog.Header>
        <form
            method="POST"
            action="?/createUser"
            use:enhance={() => {
                isSubmitting = true
                return async ({ update }) => {
                    await update()
                }
            }}>
            <div class="space-y-4 py-4">
                <div class="space-y-2">
                    <Label for="email">Email</Label>
                    <Input
                        id="email"
                        name="email"
                        type="email"
                        required
                        bind:value={createForm.email}
                        placeholder="user@example.com" />
                </div>
                <div class="space-y-2">
                    <Label for="role">Role</Label>
                    <Select.Root type="single" name="role" bind:value={createForm.role}>
                        <Select.Trigger id="role" class="w-full cursor-pointer">
                            {roleLabels[createForm.role]}
                        </Select.Trigger>
                        <Select.Content>
                            {#each roleOptions as option (option.value)}
                                <Select.Item
                                    value={option.value}
                                    label={option.label}
                                    class="cursor-pointer">
                                    {option.label}
                                </Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </div>
            </div>
            <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (showCreateDialog = false)}>
                    Cancel
                </Button>
                <Button type="submit" disabled={isSubmitting}>
                    {isSubmitting ? 'Adding...' : 'Add user'}
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={showEditDialog}>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>Edit user</Dialog.Title>
            <Dialog.Description>Update user information and role</Dialog.Description>
        </Dialog.Header>
        <form
            method="POST"
            action="?/updateUser"
            use:enhance={() => {
                isSubmitting = true
                return async ({ update }) => {
                    await update()
                }
            }}>
            <input type="hidden" name="userId" value={editForm.userId} />
            <div class="space-y-4 py-4">
                <div class="space-y-2">
                    <Label for="edit-email">Email</Label>
                    <Input
                        id="edit-email"
                        name="email"
                        type="email"
                        required
                        bind:value={editForm.email} />
                </div>
                <div class="space-y-2">
                    <Label for="edit-role">Role</Label>
                    <Select.Root type="single" name="role" bind:value={editForm.role}>
                        <Select.Trigger id="edit-role" class="w-full cursor-pointer">
                            {roleLabels[editForm.role]}
                        </Select.Trigger>
                        <Select.Content>
                            {#each roleOptions as option (option.value)}
                                <Select.Item
                                    value={option.value}
                                    label={option.label}
                                    class="cursor-pointer">
                                    {option.label}
                                </Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </div>
            </div>
            <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (showEditDialog = false)}>
                    Cancel
                </Button>
                <Button type="submit" disabled={isSubmitting}>
                    {isSubmitting ? 'Saving...' : 'Save changes'}
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={showPasswordDialog}>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>Temporary password</Dialog.Title>
            <Dialog.Description>
                Share this temporary password with <strong>{passwordUserEmail}</strong>. They will
                be required to change it on first sign-in.
            </Dialog.Description>
        </Dialog.Header>
        <div class="space-y-4 py-4">
            <div class="space-y-2">
                <Label>Password</Label>
                <div class="bg-muted flex items-center gap-2 rounded-md p-3">
                    <code class="text-foreground flex-1 font-mono text-sm">
                        {generatedPassword}
                    </code>
                    <Button type="button" size="sm" variant="outline" onclick={copyPassword}>
                        Copy
                    </Button>
                </div>
            </div>
            <div class="bg-muted/50 rounded-md border p-3 text-sm">
                <p class="text-muted-foreground">
                    <strong>Important:</strong> Make sure to copy and share this password securely. It
                    will not be shown again.
                </p>
            </div>
        </div>
        <Dialog.Footer>
            <Button type="button" onclick={() => (showPasswordDialog = false)}>Done</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>
