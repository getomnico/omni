<script lang="ts">
    import { responseErrorMessage } from '$lib/utils/response-error'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import { Textarea } from '$lib/components/ui/textarea/index.js'
    import * as Dialog from '$lib/components/ui/dialog/index.js'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js'
    import {
        ConfirmDialog,
        EmptyState,
        Field,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        SettingsTabs,
    } from '$lib/components/app'
    import {
        Plus,
        Folder,
        Pencil,
        Trash2,
        Archive,
        ArchiveRestore,
        MoreHorizontal,
        Search,
    } from '@lucide/svelte'
    import { invalidateAll } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { toast } from 'svelte-sonner'
    import { page } from '$app/state'
    import { formatRelativeDate } from '$lib/utils/datetime'
    import type { PageData } from './$types.js'
    import type { Project } from '$lib/server/db/schema.js'

    let { data }: { data: PageData } = $props()

    let showNewForm = $state(false)
    let newName = $state('')
    let newDescription = $state('')
    let newInstructions = $state('')
    let saving = $state(false)
    let newSubmitted = $state(false)
    const NAME_REQUIRED = 'Enter a name for the project.'
    const newNameError = $derived(newSubmitted && !newName.trim() ? NAME_REQUIRED : undefined)

    let showEditForm = $state(false)
    let editingProject = $state<Project | null>(null)
    let editName = $state('')
    let editDescription = $state('')
    let editInstructions = $state('')
    let editSubmitted = $state(false)
    const editNameError = $derived(editSubmitted && !editName.trim() ? NAME_REQUIRED : undefined)

    let showDeleteConfirm = $state(false)
    let deletingProject = $state<Project | null>(null)

    let showArchived = $derived(page.url.searchParams.get('tab') === 'archived')
    let query = $state('')

    let visibleProjects = $derived(
        data.projects.filter(
            (project) =>
                project.isArchived === showArchived &&
                `${project.name} ${project.description ?? ''}`
                    .toLowerCase()
                    .includes(query.trim().toLowerCase()),
        ),
    )
    let archivedCount = $derived(data.projects.filter((p) => p.isArchived).length)
    let activeCount = $derived(data.projects.filter((p) => !p.isArchived).length)

    function openNewForm() {
        newSubmitted = false
        showNewForm = true
    }

    function resetNewForm() {
        newSubmitted = false
        newName = ''
        newDescription = ''
        newInstructions = ''
    }

    function openEdit(project: Project) {
        editingProject = project
        editSubmitted = false
        editName = project.name
        editDescription = project.description ?? ''
        editInstructions = project.instructions ?? ''
        showEditForm = true
    }

    async function handleCreate() {
        newSubmitted = true
        if (newNameError) return
        saving = true
        try {
            const res = await fetch('/api/projects', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: newName.trim(),
                    description: newDescription.trim() || null,
                    instructions: newInstructions.trim() || null,
                }),
            })
            if (res.ok) {
                showNewForm = false
                resetNewForm()
                toast.success('Project created')
                invalidateAll()
            } else {
                toast.error(await responseErrorMessage(res, "Couldn't create the project"))
            }
        } catch {
            toast.error("Couldn't create the project")
        } finally {
            saving = false
        }
    }

    async function handleUpdate() {
        if (!editingProject) return
        editSubmitted = true
        if (editNameError) return
        saving = true
        try {
            const res = await fetch(`/api/projects/${editingProject.id}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: editName.trim(),
                    description: editDescription.trim() || null,
                    instructions: editInstructions.trim() || null,
                }),
            })
            if (res.ok) {
                showEditForm = false
                editingProject = null
                toast.success('Project updated')
                invalidateAll()
            } else {
                toast.error(await responseErrorMessage(res, "Couldn't update the project"))
            }
        } catch {
            toast.error("Couldn't update the project")
        } finally {
            saving = false
        }
    }

    async function toggleArchive(project: Project) {
        const res = await fetch(`/api/projects/${project.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ isArchived: !project.isArchived }),
        })
        if (res.ok) {
            toast.success(project.isArchived ? 'Project unarchived' : 'Project archived')
            invalidateAll()
        } else {
            toast.error(await responseErrorMessage(res, "Couldn't update the project"))
        }
    }

    async function handleDelete() {
        if (!deletingProject) return
        const res = await fetch(`/api/projects/${deletingProject.id}`, { method: 'DELETE' })
        if (!res.ok) {
            throw new Error(await responseErrorMessage(res, "Couldn't delete the project."))
        }
        toast.success('Project deleted')
        await invalidateAll()
    }

    function projectMeta(project: Project & { chatCount: number }): string {
        const chats = `${project.chatCount} ${project.chatCount === 1 ? 'chat' : 'chats'}`
        return `${chats} · Updated ${formatRelativeDate(project.updatedAt, data.user.configuration?.timezone)}`
    }
</script>

<svelte:head><title>Projects · Omni</title></svelte:head>

<PageContainer>
    <PageHeader
        title="Projects"
        description="Pick up where you left off, with everything in one place.">
        {#snippet actions()}
            <Button onclick={openNewForm}>
                <Plus /> New project
            </Button>
        {/snippet}
        {#snippet tabs()}
            <SettingsTabs
                label="Project status"
                tabs={[
                    {
                        label: 'Active',
                        href: resolve('/projects'),
                        count: activeCount,
                        active: !showArchived,
                    },
                    {
                        label: 'Archived',
                        href: `${resolve('/projects')}?tab=archived`,
                        count: archivedCount,
                        active: showArchived,
                    },
                ]} />
        {/snippet}
    </PageHeader>

    {#if data.projects.length === 0}
        <EmptyState
            icon={Folder}
            title="Give your work a home"
            description="Bring related chats, instructions and key documents together in your first project.">
            {#snippet action()}
                <Button variant="outline" onclick={openNewForm}><Plus /> New project</Button>
            {/snippet}
        </EmptyState>
    {:else}
        <div class="relative">
            <Search
                class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
            <Input
                bind:value={query}
                aria-label="Search projects"
                placeholder="Search projects"
                class="w-full pl-9 sm:w-80" />
        </div>

        {#if visibleProjects.length === 0}
            <EmptyState
                size="inline"
                title={query.trim()
                    ? `No results for "${query.trim()}"`
                    : showArchived
                      ? 'No archived projects'
                      : 'No active projects'}
                description={query.trim()
                    ? undefined
                    : showArchived
                      ? 'Projects you archive will appear here.'
                      : 'Unarchive a project or create a new one.'}>
                {#snippet action()}
                    {#if query.trim()}
                        <Button variant="link" onclick={() => (query = '')}>Clear search</Button>
                    {/if}
                {/snippet}
            </EmptyState>
        {:else}
            <List label="Projects" class="mt-4">
                {#each visibleProjects as project (project.id)}
                    <ListRow
                        title={project.name}
                        meta={projectMeta(project)}
                        href={resolve(`/projects/${project.id}`)}>
                        {#snippet icon()}
                            <Folder class="text-muted-foreground size-5" />
                        {/snippet}
                        {#snippet trailing()}
                            <DropdownMenu.Root>
                                <DropdownMenu.Trigger>
                                    {#snippet child({ props })}
                                        <Button
                                            variant="ghost"
                                            size="icon-sm"
                                            aria-label="Project actions"
                                            {...props}>
                                            <MoreHorizontal />
                                        </Button>
                                    {/snippet}
                                </DropdownMenu.Trigger>
                                <DropdownMenu.Content align="end">
                                    <DropdownMenu.Item onclick={() => openEdit(project)}>
                                        <Pencil /> Edit
                                    </DropdownMenu.Item>
                                    <DropdownMenu.Item onclick={() => toggleArchive(project)}>
                                        {#if project.isArchived}
                                            <ArchiveRestore /> Unarchive
                                        {:else}
                                            <Archive /> Archive
                                        {/if}
                                    </DropdownMenu.Item>
                                    <DropdownMenu.Item
                                        class="text-danger-foreground"
                                        onclick={() => {
                                            deletingProject = project
                                            showDeleteConfirm = true
                                        }}>
                                        <Trash2 /> Delete
                                    </DropdownMenu.Item>
                                </DropdownMenu.Content>
                            </DropdownMenu.Root>
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        {/if}
    {/if}
</PageContainer>

<Dialog.Root bind:open={showNewForm}>
    <Dialog.Content class="sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title>New project</Dialog.Title>
            <Dialog.Description>
                Group chats, standing instructions, and context documents.
            </Dialog.Description>
        </Dialog.Header>
        <div class="flex flex-col gap-4">
            <Field label="Name" id="project-name" error={newNameError}>
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="project-name"
                        bind:value={newName}
                        placeholder="Q3 launch"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field label="Description" id="project-description" optional>
                <Input
                    id="project-description"
                    bind:value={newDescription}
                    placeholder="What is this project about?" />
            </Field>
            <Field label="Instructions" id="project-instructions" optional>
                <Textarea
                    id="project-instructions"
                    bind:value={newInstructions}
                    placeholder="Standing instructions applied to every chat in this project"
                    rows={4} />
            </Field>
        </div>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (showNewForm = false)}>Cancel</Button>
            <Button onclick={handleCreate} loading={saving}>Create project</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={showEditForm}>
    <Dialog.Content class="sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title>Edit project</Dialog.Title>
        </Dialog.Header>
        <div class="flex flex-col gap-4">
            <Field label="Name" id="edit-project-name" error={editNameError}>
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="edit-project-name"
                        bind:value={editName}
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field label="Description" id="edit-project-description" optional>
                <Input id="edit-project-description" bind:value={editDescription} />
            </Field>
            <Field label="Instructions" id="edit-project-instructions" optional>
                <Textarea
                    id="edit-project-instructions"
                    bind:value={editInstructions}
                    placeholder="Standing instructions applied to every chat in this project"
                    rows={4} />
            </Field>
        </div>
        <Dialog.Footer>
            <Button variant="outline" onclick={() => (showEditForm = false)}>Cancel</Button>
            <Button onclick={handleUpdate} loading={saving}>Save changes</Button>
        </Dialog.Footer>
    </Dialog.Content>
</Dialog.Root>

<ConfirmDialog
    bind:open={showDeleteConfirm}
    title={`Delete project "${deletingProject?.name ?? ''}"?`}
    description="This permanently deletes the project, its instructions and its attachments. Its chats are kept and moved out of the project. This can't be undone."
    confirmLabel="Delete project"
    errorTitle="Couldn't delete the project"
    destructive
    onConfirm={handleDelete} />
