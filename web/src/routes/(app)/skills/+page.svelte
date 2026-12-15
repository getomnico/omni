<script lang="ts">
    import { responseErrorMessage } from '$lib/utils/response-error'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js'
    import {
        ConfirmDialog,
        EmptyState,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        SettingsTabs,
    } from '$lib/components/app'
    import { BookOpen, MoreHorizontal, Pencil, Plus, Search, Trash2 } from '@lucide/svelte'
    import { page } from '$app/state'
    import { resolve } from '$app/paths'
    import { goto, invalidateAll } from '$app/navigation'
    import { toast } from 'svelte-sonner'
    import { formatRelativeDate } from '$lib/utils/datetime'
    import type { PageData } from './$types.js'
    import type { Skill } from '$lib/server/db/schema.js'

    let { data }: { data: PageData } = $props()

    let showLibrary = $derived(page.url.searchParams.get('tab') === 'library')
    let filterQuery = $state('')
    let showDeleteConfirm = $state(false)
    let deletingSkill = $state<Skill | null>(null)

    let cloningIds = $state<string[]>([])

    function matchesFilter(skill: Skill) {
        const query = filterQuery.trim().toLocaleLowerCase()
        if (!query) return true
        return (
            skill.name.toLocaleLowerCase().includes(query) ||
            skill.description.toLocaleLowerCase().includes(query) ||
            skill.instructions.toLocaleLowerCase().includes(query) ||
            `library:${skill.id}`.toLocaleLowerCase().includes(query)
        )
    }

    let mySkills = $derived(
        data.skills.filter((skill) => skill.ownerId === data.user.id && matchesFilter(skill)),
    )
    let publicSkills = $derived(
        data.skills.filter(
            (skill) =>
                skill.visibility === 'public' &&
                skill.ownerId !== data.user.id &&
                matchesFilter(skill),
        ),
    )

    async function confirmDelete() {
        if (!deletingSkill) return
        const res = await fetch(`/api/skills/${deletingSkill.id}`, { method: 'DELETE' })
        if (!res.ok) {
            throw new Error(await responseErrorMessage(res, "Couldn't delete the skill."))
        }
        toast.success('Skill deleted')
        await invalidateAll()
    }

    function mineMeta(skill: Skill): string {
        const visibility = skill.visibility === 'public' ? 'Public' : 'Private'
        return `${visibility} · ${skill.description} · Updated ${formatRelativeDate(skill.updatedAt, data.user.configuration)}`
    }

    async function handleClone(skillId: string) {
        cloningIds = [...cloningIds, skillId]
        try {
            const res = await fetch(`/api/skills/${skillId}/clone`, { method: 'POST' })
            if (res.ok) {
                toast.success('Skill cloned as a private copy')
                await goto(resolve('/skills'), { invalidateAll: true })
                return
            }
            toast.error(await responseErrorMessage(res, "Couldn't clone the skill"))
        } catch {
            toast.error("Couldn't clone the skill")
        } finally {
            cloningIds = cloningIds.filter((id) => id !== skillId)
        }
    }
</script>

<svelte:head><title>Skills · Omni</title></svelte:head>

<PageContainer>
    <PageHeader
        title="Skills"
        description="Reusable instructions Omni follows for common tasks. Public skills are visible to everyone.">
        {#snippet actions()}
            <Button href={resolve('/skills/new')}><Plus /> New skill</Button>
        {/snippet}
        {#snippet tabs()}
            <SettingsTabs
                label="Skills"
                tabs={[
                    {
                        label: 'My skills',
                        href: resolve('/skills'),
                        count: mySkills.length,
                        active: !showLibrary,
                    },
                    {
                        label: 'Public library',
                        href: `${resolve('/skills')}?tab=library`,
                        count: publicSkills.length,
                        active: showLibrary,
                    },
                ]} />
        {/snippet}
    </PageHeader>

    {#if data.skills.length === 0}
        <EmptyState
            icon={BookOpen}
            title="Teach Omni how you work"
            description="Skills are reusable instructions for tasks you repeat, like weekly reports or ticket triage.">
            {#snippet action()}
                <Button variant="outline" href={resolve('/skills/new')}><Plus /> New skill</Button>
            {/snippet}
        </EmptyState>
    {:else}
        <div class="relative">
            <Search
                class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
            <Input
                bind:value={filterQuery}
                aria-label="Search skills"
                placeholder="Search skills"
                class="w-full pl-9 sm:w-80" />
        </div>

        {#if filterQuery.trim() && (showLibrary ? publicSkills : mySkills).length === 0}
            <EmptyState size="inline" title={`No results for "${filterQuery.trim()}"`}>
                {#snippet action()}
                    <Button variant="link" onclick={() => (filterQuery = '')}>Clear search</Button>
                {/snippet}
            </EmptyState>
        {:else if showLibrary}
            {#if publicSkills.length === 0}
                <EmptyState
                    size="inline"
                    title="No public skills yet"
                    description="Skills that other people share with everyone appear here. Clone one to make it your own." />
            {:else}
                <List label="Public library" class="mt-4">
                    {#each publicSkills as skill (skill.id)}
                        <ListRow
                            title={skill.name}
                            meta={`${skill.description} · library:${skill.id} · Updated ${formatRelativeDate(skill.updatedAt, data.user.configuration)}`}>
                            {#snippet icon()}
                                <BookOpen class="text-muted-foreground size-5" />
                            {/snippet}
                            {#snippet trailing()}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    aria-label={`Clone ${skill.name}`}
                                    loading={cloningIds.includes(skill.id)}
                                    onclick={() => handleClone(skill.id)}>Clone</Button>
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
            {/if}
        {:else if mySkills.length === 0}
            <EmptyState
                size="inline"
                title="No skills of your own yet"
                description="Create a skill, or clone one from the public library.">
                {#snippet action()}
                    <Button variant="outline" size="sm" href={resolve('/skills/new')}>
                        <Plus /> New skill
                    </Button>
                {/snippet}
            </EmptyState>
        {:else}
            <List label="My skills" class="mt-4">
                {#each mySkills as skill (skill.id)}
                    <ListRow
                        title={skill.name}
                        meta={mineMeta(skill)}
                        href={resolve(`/skills/${skill.id}`)}>
                        {#snippet icon()}
                            <BookOpen class="text-muted-foreground size-5" />
                        {/snippet}
                        {#snippet trailing()}
                            <DropdownMenu.Root>
                                <DropdownMenu.Trigger>
                                    {#snippet child({ props })}
                                        <Button
                                            variant="ghost"
                                            size="icon-sm"
                                            aria-label="Skill actions"
                                            {...props}>
                                            <MoreHorizontal />
                                        </Button>
                                    {/snippet}
                                </DropdownMenu.Trigger>
                                <DropdownMenu.Content align="end">
                                    <DropdownMenu.Item
                                        onclick={() => goto(resolve(`/skills/${skill.id}`))}>
                                        <Pencil /> Edit
                                    </DropdownMenu.Item>
                                    <DropdownMenu.Item
                                        class="text-danger-foreground"
                                        onclick={() => {
                                            deletingSkill = skill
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

<ConfirmDialog
    bind:open={showDeleteConfirm}
    title={`Delete skill "${deletingSkill?.name ?? ''}"?`}
    description="This permanently deletes the skill. This can't be undone."
    confirmLabel="Delete skill"
    errorTitle="Couldn't delete the skill"
    destructive
    onConfirm={confirmDelete} />
