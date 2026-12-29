<script lang="ts">
    import { shortcutLabel } from '$lib/utils/shortcuts.svelte'
    import { goto } from '$app/navigation'
    import * as Command from '$lib/components/ui/command'
    import { Skeleton } from '$lib/components/ui/skeleton'
    import { Delayed } from '$lib/components/app'
    import type { ChatSummary } from '$lib/server/db/chats'
    import { chatDisplayTitle } from '$lib/utils/chat-title'
    import { formatChatTimestamp } from '$lib/utils/datetime'
    import { BookOpen, Cable, Folder, MessageCircle, Plus, Search, Settings } from '@lucide/svelte'
    import type { Component } from 'svelte'

    interface Props {
        open: boolean
        /** Layouts that already have the user's recent chats pass them; others leave it to the palette. */
        recentChats?: ChatSummary[]
        isAdmin: boolean
        timeZone?: string | null
    }

    interface ChatHit {
        chat: {
            id: string
            title: string | null
            firstUserText: string | null
            updatedAt: string | Date
        }
    }

    interface ProjectItem {
        id: string
        name: string
    }

    interface SkillItem {
        id: string
        name: string
    }

    interface PaletteAction {
        label: string
        href: string
        icon: Component
        hint?: string
    }

    const RECENT_LIMIT = 5

    let { open = $bindable(), recentChats, isAdmin, timeZone }: Props = $props()

    let fetchedRecentChats = $state<ChatHit['chat'][]>([])

    let query = $state('')
    let chatHits = $state<ChatHit[]>([])
    let projects = $state<ProjectItem[]>([])
    let skills = $state<SkillItem[]>([])
    let loading = $state(false)
    let catalogFailed = $state(false)
    let searchFailed = $state(false)
    const failed = $derived(catalogFailed || searchFailed)
    let controller: AbortController | null = null

    const trimmed = $derived(query.trim())
    const needle = $derived(trimmed.toLowerCase())

    const actions = $derived<PaletteAction[]>([
        {
            label: 'New chat',
            href: '/',
            icon: MessageCircle,
            hint: shortcutLabel('O', { shift: true }),
        },
        { label: 'New project', href: '/projects', icon: Plus },
        {
            label: 'Settings',
            href: isAdmin ? '/admin/settings' : '/settings/profile',
            icon: Settings,
        },
        ...(isAdmin
            ? [{ label: 'Add source', href: '/admin/settings/integrations', icon: Cable }]
            : []),
    ])
    const visibleActions = $derived(
        needle ? actions.filter((a) => a.label.toLowerCase().includes(needle)) : actions,
    )
    const visibleProjects = $derived(
        needle ? projects.filter((p) => p.name.toLowerCase().includes(needle)).slice(0, 5) : [],
    )
    const visibleSkills = $derived(
        needle ? skills.filter((s) => s.name.toLowerCase().includes(needle)).slice(0, 5) : [],
    )
    const visibleChats = $derived<ChatHit[]>(
        needle
            ? chatHits
            : (recentChats ?? fetchedRecentChats).slice(0, RECENT_LIMIT).map((chat) => ({ chat })),
    )
    const hasMatches = $derived(
        visibleActions.length +
            visibleChats.length +
            visibleProjects.length +
            visibleSkills.length >
            0,
    )

    function reset() {
        controller?.abort()
        query = ''
        chatHits = []
        loading = false
        catalogFailed = false
        searchFailed = false
    }

    async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
        const response = await fetch(url, { signal })
        if (!response.ok) throw new Error(`Request failed: ${response.status}`)
        return (await response.json()) as T
    }

    async function loadCatalog() {
        try {
            const [p, s] = await Promise.all([
                fetchJson<{ projects: ProjectItem[] }>('/api/projects?includeArchived=false'),
                fetchJson<{ skills: SkillItem[] }>('/api/skills'),
            ])
            projects = p.projects
            skills = s.skills
            if (recentChats === undefined) {
                const history = await fetchJson<{ items: ChatHit['chat'][] }>(
                    `/api/chat/history?limit=${RECENT_LIMIT}&isStarred=false`,
                )
                fetchedRecentChats = history.items
            }
            catalogFailed = false
        } catch {
            catalogFailed = true
        }
    }

    async function searchChats(current: string) {
        controller?.abort()
        controller = new AbortController()
        loading = true
        searchFailed = false
        try {
            chatHits = await fetchJson<ChatHit[]>(
                `/api/chat/search?q=${encodeURIComponent(current)}`,
                controller.signal,
            )
            loading = false
        } catch (error) {
            if (error instanceof DOMException && error.name === 'AbortError') return
            searchFailed = true
            loading = false
        }
    }

    function retry() {
        catalogFailed = false
        searchFailed = false
        loadCatalog()
        if (trimmed) searchChats(trimmed)
    }

    $effect(() => {
        if (open) {
            loadCatalog()
        } else {
            reset()
        }
    })

    $effect(() => {
        const current = trimmed
        if (!open || !current) {
            controller?.abort()
            chatHits = []
            loading = false
            return
        }
        const timeout = setTimeout(() => searchChats(current), 200)
        return () => {
            clearTimeout(timeout)
            controller?.abort()
        }
    })

    async function go(href: string) {
        open = false
        await goto(href)
    }

    function toggleOnShortcut(event: KeyboardEvent) {
        if (!(event.metaKey || event.ctrlKey)) return
        const key = event.key.toLowerCase()
        if (key === 'k') {
            event.preventDefault()
            open = !open
        } else if (key === 'o' && event.shiftKey) {
            event.preventDefault()
            go('/')
        }
    }
</script>

<svelte:window onkeydown={toggleOnShortcut} />

<Command.Dialog
    bind:open
    shouldFilter={false}
    title="Search"
    description="Search chats, projects and skills">
    <Command.Input bind:value={query} placeholder="Search chats, projects and skills" />
    <Command.List>
        {#if failed}
            <div class="text-muted-foreground flex items-center gap-2 px-2 py-1.5 text-sm">
                Couldn't load results
                <button
                    type="button"
                    class="text-link cursor-pointer hover:underline"
                    onclick={retry}>Retry</button>
            </div>
        {/if}

        {#if visibleActions.length}
            <Command.Group heading="Actions">
                {#each visibleActions as action (action.href)}
                    <Command.Item value={action.label} onSelect={() => go(action.href)}>
                        <action.icon />
                        {action.label}
                        {#if action.hint}
                            <Command.Shortcut class="text-muted-foreground shrink-0"
                                >{action.hint}</Command.Shortcut>
                        {/if}
                    </Command.Item>
                {/each}
            </Command.Group>
        {/if}

        {#if loading && !searchFailed}
            <Delayed>
                <div class="flex flex-col gap-1 p-1" role="status" aria-label="Loading">
                    {#each [0, 1, 2] as i (i)}
                        <Skeleton class="h-8 w-full" />
                    {/each}
                </div>
            </Delayed>
        {:else}
            {#if visibleChats.length}
                <Command.Group heading="Chats">
                    {#each visibleChats as hit (hit.chat.id)}
                        <Command.Item
                            value={`chat-${hit.chat.id}`}
                            onSelect={() => go(`/chat/${hit.chat.id}`)}>
                            <MessageCircle />
                            <span class="truncate"
                                >{chatDisplayTitle(hit.chat.title, hit.chat.firstUserText)}</span>
                            <Command.Shortcut class="text-muted-foreground shrink-0">
                                {formatChatTimestamp(hit.chat.updatedAt, timeZone)}
                            </Command.Shortcut>
                        </Command.Item>
                    {/each}
                </Command.Group>
            {/if}
            {#if visibleProjects.length}
                <Command.Group heading="Projects">
                    {#each visibleProjects as project (project.id)}
                        <Command.Item
                            value={`project-${project.id}`}
                            onSelect={() => go(`/projects/${project.id}`)}>
                            <Folder />
                            <span class="truncate">{project.name}</span>
                        </Command.Item>
                    {/each}
                </Command.Group>
            {/if}
            {#if visibleSkills.length}
                <Command.Group heading="Skills">
                    {#each visibleSkills as skill (skill.id)}
                        <Command.Item value={`skill-${skill.id}`} onSelect={() => go('/skills')}>
                            <BookOpen />
                            <span class="truncate">{skill.name}</span>
                        </Command.Item>
                    {/each}
                </Command.Group>
            {/if}
        {/if}

        {#if trimmed}
            {#if !loading && !failed && !hasMatches}
                <div class="text-muted-foreground py-6 text-center text-sm">No matches</div>
            {/if}
            <Command.Item
                value="search-everything"
                onSelect={() => go(`/search?q=${encodeURIComponent(trimmed)}`)}>
                <Search />
                <span class="truncate">Search everything for "{trimmed}"</span>
            </Command.Item>
        {/if}
    </Command.List>
</Command.Dialog>
