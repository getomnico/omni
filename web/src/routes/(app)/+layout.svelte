<script lang="ts">
    import '../../app.css'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import {
        SidebarProvider,
        SidebarGroup,
        SidebarGroupContent,
        SidebarGroupLabel,
        SidebarMenu,
        SidebarMenuItem,
        SidebarMenuButton,
        SidebarMenuAction,
        SidebarTrigger,
    } from '$lib/components/ui/sidebar/index.js'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js'
    import * as AlertDialog from '$lib/components/ui/alert-dialog/index.js'
    import * as Dialog from '$lib/components/ui/dialog/index.js'
    import type { LayoutData } from './$types.js'
    import {
        MessageCircle,
        MoreHorizontal,
        Star,
        StarOff,
        Share,
        Check,
        Pencil,
        Trash2,
        BookOpen,
        Clock,
        Folder,
        Search,
    } from '@lucide/svelte'
    import { onMount, tick, untrack, type Component, type Snippet } from 'svelte'
    import { page } from '$app/state'
    import { cn, copyTextToClipboard } from '$lib/utils'
    import { toast } from 'svelte-sonner'
    import { invalidate, invalidateAll, goto, afterNavigate } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { rememberAppPage } from '$lib/utils/last-app-page'
    import { detectShortcutPlatform, shortcutLabel } from '$lib/utils/shortcuts.svelte'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'
    import ChatActivityIndicator from '$lib/components/chat-activity-indicator.svelte'
    import AppSidebar from '$lib/components/app-sidebar.svelte'
    import SidebarCollapsedToggle from '$lib/components/sidebar-collapsed-toggle.svelte'
    import SidebarNavigationClose from '$lib/components/sidebar-navigation-close.svelte'
    import UpdateNotice from '$lib/components/update-notice.svelte'
    import CommandPalette from '$lib/components/command-palette.svelte'
    import { groupChatsByDate, mergeChatPages } from '$lib/utils/chat-groups'
    import type { Chat, Project } from '$lib/server/db/schema'
    import type { ChatSummary } from '$lib/server/db/chats'
    import type { ChatPageRun } from '$lib/types/scheduled-task'
    import { describeRunTime } from '$lib/utils/task-schedule'
    import { chatDisplayTitle } from '$lib/utils/chat-title'

    import { themeStore } from '$lib/themes/store.svelte'
    import ArtifactResizablePane from '$lib/components/artifacts/artifact-resizable-pane.svelte'
    import ArtifactPane from '$lib/components/artifacts/artifact-pane.svelte'
    import CitationPreviewPane from '$lib/components/citation-preview-pane.svelte'
    import ChatFolderMenu from '$lib/components/chat-folder-menu.svelte'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import { folderBridge } from '$lib/desktop/folders'
    import {
        ResizablePaneGroup,
        ResizablePane,
        ResizableHandle,
    } from '$lib/components/ui/resizable'
    import { artifactPaneState, type PaneContent } from '$lib/stores/artifact-pane.svelte'
    import { applyTheme } from '$lib/themes/engine'
    import { MediaQuery } from 'svelte/reactivity'
    import { IsMobile } from '$lib/hooks/is-mobile.svelte'
    import { trackVisualViewportHeight } from '$lib/viewport'
    import { trackViewedChat } from '$lib/notifications/notifier'

    let artifactPaneWidth = $state(50)
    // Closing is derived: once the page turns the pane off, the store still
    // keeps the last content (for the slide-out), so `closing` flips true.
    // The wrapper listens for the flex-grow transition end and calls
    // `onPaneClosed`, which clears the content (unmount).
    let artifactPaneClosing = $derived(
        !artifactPaneState.open && artifactPaneState.content !== null,
    )

    function onPaneClosed() {
        artifactPaneState.closeFinishedHandler?.()
    }

    interface Props {
        data: LayoutData
        children: Snippet
    }

    let { data, children }: Props = $props()

    type SerializedChat = Omit<ChatSummary, 'createdAt' | 'updatedAt'> & {
        createdAt: string
        updatedAt: string
    }
    type ChatHistoryResponse = {
        items: SerializedChat[]
        nextOffset: number | null
        hasMore: boolean
    }
    type PendingChatAction =
        | { type: 'rename'; chat: ChatSummary }
        | { type: 'delete'; chat: ChatSummary }

    const RECENT_CHATS_PAGE_SIZE = 20
    const SIDEBAR_RESIZE_DEBOUNCE_MS = 150

    let additionalRecentChats = $state<ChatSummary[]>([])
    let additionalRecentHasMore = $state<boolean | null>(null)
    let recentLoadingMore = $state(false)
    let recentLoadError = $state('')
    let lastRecentChatSnapshot = ''
    let sidebarContentEl = $state<HTMLElement | null>(null)
    let fillingSidebar = false
    // Running chats the list was already refreshed for, so one beyond its pages
    // doesn't trigger a refresh on every change.
    const seenUnlisted = new Set<string>()

    let deleteTargetChat = $state<ChatSummary | null>(null)
    let deleteTargetTitle = $state('')
    let renameTargetChat = $state<ChatSummary | null>(null)
    let renameValue = $state('')
    let pendingChatAction = $state<PendingChatAction | null>(null)

    let isEditingHeaderTitle = $state(false)
    let headerTitleValue = $state('')
    let headerTitleInputRef: HTMLInputElement | undefined = $state()
    let optimisticTitle = $state<string | null>(null)
    let paletteOpen = $state(false)
    // Only the desktop app shares folders. Known after hydration, so the server render matches.
    let canUseFolders = $state(false)
    onMount(() => {
        canUseFolders = folderBridge() !== undefined
        if (canUseFolders) void chatFolders.refresh()
    })
    const isChatPage = $derived(page.url.pathname === '/' || page.url.pathname.startsWith('/chat'))

    let copiedLink = $state(false)
    let currentChat = $derived(
        page.url.pathname.startsWith('/chat')
            ? ((page.data as { chat?: Chat }).chat ?? null)
            : null,
    )

    async function copyChatLink() {
        try {
            await copyTextToClipboard(window.location.href)
            copiedLink = true
            setTimeout(() => (copiedLink = false), 2000)
        } catch {
            toast.error("Couldn't copy the link")
        }
    }

    let currentRun = $derived(
        page.url.pathname.startsWith('/chat')
            ? ((page.data as { scheduledRun?: ChatPageRun | null }).scheduledRun ?? null)
            : null,
    )
    const scheduledCount = $derived(
        chatActivity.scheduledNeedingAttention(page.params.chatId).length,
    )

    let currentProject = $derived.by(() => {
        const chatData = page.data as { chat?: Chat; projects?: Project[] }
        const projectId = currentChat?.projectId
        if (!projectId) return null
        return chatData.projects?.find((project) => project.id === projectId) ?? null
    })

    let currentChatTitle = $derived(
        optimisticTitle ??
            (page.url.pathname.startsWith('/chat')
                ? (page.data as { chat?: { title?: string | null } }).chat?.title
                : null),
    )
    let recentChats = $derived<ChatSummary[]>(
        mergeChatPages(data.recentChats, additionalRecentChats),
    )
    // Until a title is generated, label the chat the way the sidebar does.
    let headerLabel = $derived.by(() => {
        if (!currentChat) return null
        // A run's chat is named after its task, which the header already shows before it.
        if (currentRun && currentChatTitle === currentRun.taskName) {
            return describeRunTime(currentRun.scheduledFor, currentRun.timezone)
        }
        if (currentChatTitle) return currentChatTitle
        const summary = recentChats.find((chat) => chat.id === currentChat?.id)
        return chatDisplayTitle(null, summary?.firstUserText ?? null)
    })
    let recentHasMore = $derived(additionalRecentHasMore ?? data.recentChatsHasMore)
    const recentGroups = $derived(
        groupChatsByDate(recentChats, new Date(), data.user.configuration.timezone),
    )

    // A chat that finished, or one started elsewhere, needs its title and place
    // in the list refreshed.
    onMount(detectShortcutPlatform)
    onMount(() => chatActivity.onRunFinished(() => void invalidate('app:recent_chats')))
    $effect(() => {
        const running = [...chatActivity.running]
        untrack(() => {
            const listed = new Set([...data.starredChats, ...recentChats].map((chat) => chat.id))
            const unlisted = running.filter((id) => !listed.has(id) && !seenUnlisted.has(id))
            if (unlisted.length === 0) return
            for (const id of unlisted) seenUnlisted.add(id)
            void invalidate('app:recent_chats')
        })
    })

    function activityState(chatId: string): 'running' | 'waiting' | 'unread' | null {
        if (chatActivity.running.has(chatId)) return 'running'
        // Stays on the open chat too: it is blocked until the user responds.
        if (chatActivity.waiting.has(chatId)) return 'waiting'
        // The open chat is being read, even before the server has heard.
        if (chatActivity.unread.has(chatId) && page.params.chatId !== chatId) return 'unread'
        return null
    }

    function deserializeChat(chat: SerializedChat): ChatSummary {
        return {
            ...chat,
            createdAt: new Date(chat.createdAt),
            updatedAt: new Date(chat.updatedAt),
        }
    }

    $effect(() => {
        const chatId = page.params.chatId
        if (chatId) return trackViewedChat(chatId)
    })

    afterNavigate(({ to }) => {
        if (to) rememberAppPage(to.url)
        isEditingHeaderTitle = false
        optimisticTitle = null
    })

    $effect(() => {
        // Reset appended pages when the server-provided first page changes after chat actions.
        const recentChatSnapshot = `${data.recentChats.map((chat) => chat.id).join(',')}:${data.recentChatsHasMore}`
        if (recentChatSnapshot === lastRecentChatSnapshot) return

        lastRecentChatSnapshot = recentChatSnapshot
        additionalRecentChats = []
        additionalRecentHasMore = null
        recentLoadError = ''
        untrack(fillSidebar)
    })

    $effect(() => {
        const el = sidebarContentEl
        if (!el) return

        let timer: ReturnType<typeof setTimeout> | undefined
        const observer = new ResizeObserver(() => {
            clearTimeout(timer)
            timer = setTimeout(fillSidebar, SIDEBAR_RESIZE_DEBOUNCE_MS)
        })
        observer.observe(el)
        return () => {
            clearTimeout(timer)
            observer.disconnect()
        }
    })

    // The first page is a fixed size, so on tall screens keep fetching until the
    // chat list overflows the sidebar; "Load more" takes over from there.
    async function fillSidebar() {
        if (fillingSidebar) return
        fillingSidebar = true
        try {
            while (recentHasMore && !recentLoadError) {
                await tick()
                const el = sidebarContentEl
                if (!el || el.clientHeight === 0 || el.scrollHeight > el.clientHeight) return
                const loaded = await loadMoreRecentChats()
                if (loaded === 0) return
            }
        } finally {
            fillingSidebar = false
        }
    }

    async function loadMoreRecentChats(): Promise<number> {
        if (recentLoadingMore || !recentHasMore) return 0

        recentLoadingMore = true
        recentLoadError = ''

        try {
            const response = await fetch(
                `/api/chat/history?limit=${RECENT_CHATS_PAGE_SIZE}&offset=${recentChats.length}&isStarred=false`,
            )
            if (!response.ok) throw new Error('Failed to load more chats')

            const data = (await response.json()) as ChatHistoryResponse
            additionalRecentChats = [...additionalRecentChats, ...data.items.map(deserializeChat)]
            additionalRecentHasMore = data.hasMore
            return data.items.length
        } catch (error) {
            recentLoadError = error instanceof Error ? error.message : 'Failed to load more chats'
            return 0
        } finally {
            recentLoadingMore = false
        }
    }

    async function saveHeaderTitle() {
        const trimmed = headerTitleValue.trim()
        if (!trimmed || !page.params.chatId || trimmed === currentChatTitle) {
            isEditingHeaderTitle = false
            return
        }
        optimisticTitle = trimmed
        isEditingHeaderTitle = false
        await fetch(`/api/chat/${page.params.chatId}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: trimmed }),
        })
        await invalidateAll()
        optimisticTitle = null
    }

    // logout is handled inside SidebarUserMenu

    async function toggleStar(chat: Chat) {
        await fetch(`/api/chat/${chat.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ isStarred: !chat.isStarred }),
        })
        invalidate('app:recent_chats')
        invalidate(`app:chat:${chat.id}`)
    }

    async function confirmDelete() {
        if (!deleteTargetChat) return
        const chatId = deleteTargetChat.id
        deleteTargetChat = null

        const response = await fetch(`/api/chat/${chatId}`, { method: 'DELETE' })
        if (!response.ok) return
        chatFolders.setFolder(chatId, null)

        if (page.params.chatId === chatId) {
            await goto('/', { invalidateAll: true })
            return
        }

        await invalidate('app:recent_chats')
    }

    async function confirmRename() {
        if (!renameTargetChat || !renameValue.trim()) return
        await fetch(`/api/chat/${renameTargetChat.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title: renameValue.trim() }),
        })
        renameTargetChat = null
        renameValue = ''
        invalidate('app:recent_chats')
    }

    // Chats whose title was never generated still need a readable row.
    const chatLabel = (chat: ChatSummary) => chatDisplayTitle(chat.title, chat.firstUserText)

    function openRenameDialog(chat: ChatSummary) {
        renameTargetChat = chat
        renameValue = chat.title || ''
    }

    function runPendingChatAction() {
        if (!pendingChatAction) return

        const action = pendingChatAction
        pendingChatAction = null

        if (action.type === 'rename') {
            openRenameDialog(action.chat)
            return
        }

        deleteTargetChat = action.chat
        deleteTargetTitle = chatLabel(action.chat)
    }

    async function saveDetectedTimezoneIfMissing() {
        if (data.user.configuration.timezone) return

        const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone
        if (!timezone) return

        const sessionKey = `omni-timezone-detected:${data.user.id}:${timezone}`
        if (sessionStorage.getItem(sessionKey) === 'attempted') return
        sessionStorage.setItem(sessionKey, 'attempted')

        const response = await fetch('/api/user/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ timezone }),
        })

        if (response.ok) {
            await invalidateAll()
        }
    }

    onMount(() => {
        saveDetectedTimezoneIfMissing().catch(() => {
            // Timezone auto-detection is best-effort; users can still set it manually.
        })
        return trackVisualViewportHeight()
    })

    function startHeaderTitleEdit() {
        isEditingHeaderTitle = true
        headerTitleValue = currentChatTitle || ''
        requestAnimationFrame(() => headerTitleInputRef?.focus())
    }

    // On touch the title sits right next to the menu button, so a single tap
    // that misses the button must not open the editor.
    const coarsePointer = new MediaQuery('pointer: coarse')
    const isMobile = new IsMobile()

    // The overlay has no slide-out, so the pane can unmount as soon as it closes.
    $effect(() => {
        if (isMobile.current && artifactPaneClosing) onPaneClosed()
    })

    $effect(() => {
        applyTheme(themeStore.current)
    })
</script>

<!-- Delete confirmation dialog -->
<AlertDialog.Root
    open={deleteTargetChat !== null}
    onOpenChange={(open) => {
        if (!open) deleteTargetChat = null
    }}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>Delete chat</AlertDialog.Title>
            <AlertDialog.Description>
                This will permanently delete "{deleteTargetTitle}". This action cannot be undone.
            </AlertDialog.Description>
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
            <AlertDialog.Action onclick={confirmDelete}>Delete</AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>

<!-- Rename dialog -->
<Dialog.Root
    open={renameTargetChat !== null}
    onOpenChange={(open) => {
        if (!open) renameTargetChat = null
    }}>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>Rename chat</Dialog.Title>
            <Dialog.Description>Enter a new title for this chat.</Dialog.Description>
        </Dialog.Header>
        <form
            onsubmit={(e) => {
                e.preventDefault()
                confirmRename()
            }}>
            <Input bind:value={renameValue} placeholder="Chat title" class="mb-4" />
            <Dialog.Footer>
                <Button
                    variant="outline"
                    onclick={() => {
                        renameTargetChat = null
                    }}>Cancel</Button>
                <Button type="submit">Save</Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<!-- One fixed-height shell whose panes scroll inside it: a page taller than the
     viewport would scroll the document too, and drag the header and the composer
     out of view. -->
<SidebarProvider class="h-app min-h-0 overflow-hidden">
    <SidebarNavigationClose />
    <CommandPalette
        bind:open={paletteOpen}
        {recentChats}
        isAdmin={data.user.role === 'admin'}
        timeZone={data.user.configuration.timezone} />
    <AppSidebar
        email={data.user.email}
        isAdmin={data.user.role === 'admin'}
        bind:contentRef={sidebarContentEl}>
        {#snippet notice()}
            <UpdateNotice notice={data.updateNotice} />
        {/snippet}

        {#snippet header()}
            <a href="/" class="flex items-center gap-2">
                <img
                    src={themeStore.current.omniLogoLight}
                    alt="Omni logo"
                    class="omni-logo-light size-5 rounded-sm" />
                <img
                    src={themeStore.current.omniLogoDark}
                    alt="Omni logo"
                    class="omni-logo-dark size-5 rounded-sm" />
                <span class="text-lg font-semibold tracking-tight"
                    >{themeStore.current.omniName}</span>
            </a>
        {/snippet}

        <SidebarGroup class="p-0">
            <SidebarGroupContent>
                <SidebarMenu>
                    <SidebarMenuItem>
                        <SidebarMenuButton>
                            {#snippet child({ props })}
                                <a href="/" {...props}>
                                    <MessageCircle />
                                    <span class="flex-1">New chat</span>
                                    <span class="text-faint-foreground text-xs"
                                        >{shortcutLabel('O', { shift: true })}</span>
                                </a>
                            {/snippet}
                        </SidebarMenuButton>
                    </SidebarMenuItem>
                    <SidebarMenuItem>
                        <SidebarMenuButton onclick={() => (paletteOpen = true)}>
                            <Search />
                            <span class="flex-1">Search</span>
                            <span class="text-faint-foreground text-xs">{shortcutLabel('K')}</span>
                        </SidebarMenuButton>
                    </SidebarMenuItem>
                </SidebarMenu>
            </SidebarGroupContent>
        </SidebarGroup>

        <SidebarGroup class="mt-3 p-0">
            <SidebarGroupContent>
                <SidebarMenu>
                    {#if data.scheduledTasksEnabled}
                        {@render navItem('/scheduled', 'Scheduled', Clock, scheduledCount)}
                    {/if}
                    {@render navItem('/projects', 'Projects', Folder)}
                    {@render navItem('/skills', 'Skills', BookOpen)}
                </SidebarMenu>
            </SidebarGroupContent>
        </SidebarGroup>

        {#if data.starredChats.length > 0}
            <SidebarGroup class="p-0">
                <SidebarGroupLabel class="mt-4 mb-1 h-auto py-0">Starred</SidebarGroupLabel>
                <SidebarGroupContent>
                    <SidebarMenu>
                        {#each data.starredChats as chat (chat.id)}
                            {@render chatItem(chat)}
                        {/each}
                    </SidebarMenu>
                </SidebarGroupContent>
            </SidebarGroup>
        {/if}

        {#each recentGroups as group (group.label)}
            <SidebarGroup class="p-0">
                <SidebarGroupLabel class="mt-4 mb-1 h-auto py-0">{group.label}</SidebarGroupLabel>
                <SidebarGroupContent>
                    <SidebarMenu>
                        {#each group.chats as chat (chat.id)}
                            {@render chatItem(chat)}
                        {/each}
                    </SidebarMenu>
                </SidebarGroupContent>
            </SidebarGroup>
        {/each}

        {#if recentChats.length === 0 && data.starredChats.length === 0}
            <p class="text-muted-foreground px-2 py-6 text-center text-sm">No chats yet</p>
        {/if}

        {#if recentHasMore}
            <Button
                variant="ghost"
                size="sm"
                class="mt-2 w-full cursor-pointer text-xs"
                disabled={recentLoadingMore}
                onclick={() => loadMoreRecentChats()}>
                {recentLoadingMore ? 'Loading...' : 'Load more'}
            </Button>
        {/if}
        {#if recentLoadError}
            <p class="text-destructive px-3 py-1 text-xs">{recentLoadError}</p>
        {/if}
    </AppSidebar>

    <!-- Main content area -->
    <div class="relative flex h-full min-h-0 w-full min-w-0 flex-1">
        <ResizablePaneGroup
            direction="horizontal"
            class="artifact-pane-group min-h-0 min-w-0 flex-1">
            <ResizablePane class="relative flex min-w-0 flex-col">
                {#if isChatPage}
                    <header class="bg-background sticky top-0 z-40 shrink-0">
                        <div
                            class="flex h-14 w-full items-center justify-between gap-4 px-3 sm:px-6">
                            <div class="flex min-w-0 flex-1 items-center gap-2">
                                <SidebarTrigger
                                    class="mr-1 size-11 shrink-0 cursor-pointer md:hidden" />
                                <SidebarCollapsedToggle inline />
                                <div
                                    class="flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden text-sm font-medium">
                                    {#if headerLabel}
                                        {#if currentRun}
                                            <a
                                                href={resolve(`/scheduled/${currentRun.taskId}`)}
                                                class="text-muted-foreground hover:text-foreground max-w-48 shrink-0 truncate transition-colors duration-150">
                                                {currentRun.taskName}
                                            </a>
                                            <span
                                                class="text-muted-foreground shrink-0"
                                                aria-hidden="true">/</span>
                                        {:else if currentProject}
                                            <a
                                                href={resolve(`/projects/${currentProject.id}`)}
                                                class="text-muted-foreground hover:text-foreground max-w-48 shrink-0 truncate transition-colors duration-150">
                                                {currentProject.name}
                                            </a>
                                            <span
                                                class="text-muted-foreground shrink-0"
                                                aria-hidden="true">/</span>
                                        {/if}
                                        {#if isEditingHeaderTitle}
                                            <!-- 16px on phones: iOS zooms into smaller inputs -->
                                            <input
                                                bind:this={headerTitleInputRef}
                                                bind:value={headerTitleValue}
                                                class="text-foreground border-border min-w-0 flex-1 border-b bg-transparent text-base outline-none sm:text-sm"
                                                onkeydown={(e) => {
                                                    if (e.key === 'Enter') saveHeaderTitle()
                                                    if (e.key === 'Escape') {
                                                        isEditingHeaderTitle = false
                                                    }
                                                }}
                                                onblur={() => saveHeaderTitle()} />
                                        {:else}
                                            <button
                                                class="text-foreground min-w-0 cursor-pointer touch-manipulation truncate text-left transition-opacity hover:opacity-70"
                                                title={coarsePointer.current
                                                    ? 'Double-tap to rename'
                                                    : 'Rename chat'}
                                                onclick={() => {
                                                    if (!coarsePointer.current)
                                                        startHeaderTitleEdit()
                                                }}
                                                ondblclick={() => {
                                                    if (coarsePointer.current)
                                                        startHeaderTitleEdit()
                                                }}>
                                                {headerLabel}
                                            </button>
                                        {/if}
                                        {#if currentChat && canUseFolders}
                                            {@const chatId = currentChat.id}
                                            <span
                                                class="bg-border mx-1 h-4 w-px shrink-0"
                                                aria-hidden="true"></span>
                                            <ChatFolderMenu
                                                class="max-w-64 shrink"
                                                folder={chatFolders.folderOf(chatId)}
                                                emptyLabel="Add folder"
                                                onChoose={(folder) =>
                                                    chatFolders.setFolder(chatId, folder)} />
                                        {/if}
                                    {/if}
                                </div>
                            </div>
                            {#if page.url.pathname.startsWith('/chat') && currentChat}
                                <div class="flex shrink-0 items-center gap-1">
                                    <Button
                                        variant="ghost"
                                        size="icon-sm"
                                        class="cursor-pointer pointer-coarse:size-10"
                                        aria-label={currentChat.isStarred
                                            ? 'Unstar chat'
                                            : 'Star chat'}
                                        onclick={() => toggleStar(currentChat)}>
                                        {#if currentChat.isStarred}
                                            <StarOff class="size-4" />
                                        {:else}
                                            <Star class="size-4" />
                                        {/if}
                                    </Button>
                                    <Button
                                        variant="ghost"
                                        size="icon-sm"
                                        class="cursor-pointer pointer-coarse:size-10"
                                        aria-label="Copy link to chat"
                                        onclick={copyChatLink}>
                                        {#if copiedLink}
                                            <Check class="text-success-foreground size-4" />
                                        {:else}
                                            <Share class="size-4" />
                                        {/if}
                                    </Button>
                                </div>
                            {/if}
                        </div>
                    </header>
                {:else}
                    <!-- An in-flow bar, so the trigger never sits on top of the page title -->
                    <div class="flex h-14 shrink-0 items-center px-2 md:hidden">
                        <SidebarTrigger class="size-11 cursor-pointer" />
                    </div>
                    <SidebarCollapsedToggle />
                {/if}

                <!-- Main content -->
                <main class="min-h-0 flex-1 overflow-y-auto">
                    {@render children()}
                </main>
            </ResizablePane>
            {#if artifactPaneState.content && !isMobile.current}
                {@const content = artifactPaneState.content}
                <ResizableHandle withHandle />
                <ArtifactResizablePane
                    initialWidth={artifactPaneWidth}
                    closing={artifactPaneClosing}
                    onWidthChange={(size) => (artifactPaneWidth = size)}
                    onClosed={onPaneClosed}>
                    {@render paneContent(content)}
                </ArtifactResizablePane>
            {/if}
        </ResizablePaneGroup>
    </div>
    <!-- A phone has no room for a side pane, so the viewer covers the chat instead. -->
    {#if artifactPaneState.content && artifactPaneState.open && isMobile.current}
        <div class="bg-background h-app fixed inset-x-0 top-0 z-50">
            {@render paneContent(artifactPaneState.content)}
        </div>
    {/if}
</SidebarProvider>

{#snippet paneContent(content: PaneContent)}
    {#if content.kind === 'artifact'}
        <ArtifactPane
            artifact={content.artifact}
            onClose={() => artifactPaneState.closeHandler?.()} />
    {:else}
        <CitationPreviewPane
            citation={content.citation}
            userConfiguration={data.user.configuration}
            onClose={() => artifactPaneState.closeHandler?.()} />
    {/if}
{/snippet}

{#snippet navItem(href: string, label: string, Icon: Component, count = 0)}
    <SidebarMenuItem>
        <SidebarMenuButton isActive={page.url.pathname.startsWith(href)}>
            {#snippet child({ props })}
                <a
                    {href}
                    {...props}
                    aria-current={page.url.pathname.startsWith(href) ? 'page' : undefined}>
                    <Icon />
                    <span class="flex-1">{label}</span>
                    {#if count > 0}
                        <span class="text-muted-foreground text-xs tabular-nums">
                            {count}
                            <span class="sr-only">to look at</span>
                        </span>
                    {/if}
                </a>
            {/snippet}
        </SidebarMenuButton>
    </SidebarMenuItem>
{/snippet}

{#snippet chatItem(chat: ChatSummary)}
    {@const activity = activityState(chat.id)}
    <SidebarMenuItem>
        <SidebarMenuButton isActive={page.params.chatId === chat.id}>
            {#snippet child({ props })}
                <a
                    href="/chat/{chat.id}"
                    {...props}
                    class={cn(
                        props.class as string,
                        activity && 'no-hover:group-has-data-[sidebar=menu-action]/menu-item:pr-16',
                        activity === 'unread' && 'text-foreground font-medium',
                    )}
                    title={chatLabel(chat)}
                    aria-current={page.params.chatId === chat.id ? 'page' : undefined}>
                    <span class="truncate">{chatLabel(chat)}</span>
                </a>
            {/snippet}
        </SidebarMenuButton>
        {#if activity}
            <ChatActivityIndicator state={activity} />
        {/if}
        <DropdownMenu.Root
            onOpenChangeComplete={(open) => {
                if (!open) runPendingChatAction()
            }}>
            <DropdownMenu.Trigger>
                {#snippet child({ props })}
                    <SidebarMenuAction
                        {...props}
                        showOnHover
                        class="cursor-pointer"
                        aria-label="Chat actions">
                        <MoreHorizontal />
                    </SidebarMenuAction>
                {/snippet}
            </DropdownMenu.Trigger>
            <DropdownMenu.Content side="right" align="start">
                <DropdownMenu.Item onclick={() => toggleStar(chat)} class="cursor-pointer">
                    {#if chat.isStarred}
                        <StarOff class="size-4" />
                        <span>Unstar</span>
                    {:else}
                        <Star class="size-4" />
                        <span>Star</span>
                    {/if}
                </DropdownMenu.Item>
                <DropdownMenu.Item
                    onSelect={() => {
                        pendingChatAction = { type: 'rename', chat }
                    }}
                    class="cursor-pointer">
                    <Pencil class="size-4" />
                    <span>Rename</span>
                </DropdownMenu.Item>
                <DropdownMenu.Separator />
                <DropdownMenu.Item
                    variant="destructive"
                    onSelect={() => {
                        pendingChatAction = { type: 'delete', chat }
                    }}>
                    <Trash2 class="size-4" />
                    <span>Delete</span>
                </DropdownMenu.Item>
            </DropdownMenu.Content>
        </DropdownMenu.Root>
    </SidebarMenuItem>
{/snippet}

<style>
    /* Both panes transition their flex-grow (chat shrinks/grows while the pane
       grows/shrinks, in tandem). Scoped to groups with the second pane mounted
       so a lone chat pane never picks up the transition after unmount. */
    :global(.artifact-pane-group:has([data-pane]:nth-child(3)) [data-pane]) {
        transition: flex-grow 500ms cubic-bezier(0.4, 0, 0.2, 1);
    }

    /* The slide-in runs slower than the slide-out so the two feel matched:
       the open starts from an invisible 0-width pane, so without a longer
       duration it reads as quicker than collapsing back to 0. */
    :global(
        .artifact-pane-group:has([data-pane]:nth-child(3)):has(.artifact-anim-open) [data-pane]
    ) {
        transition: flex-grow 700ms cubic-bezier(0.4, 0, 0.2, 1);
    }

    /* For one frame after the pane mounts, force the closed layout (chat 100%,
       pane 0%). `!important` overrides paneforge's inline sizes; removing the
       class below lets the transition animate both panes together. */
    :global(.artifact-pane-group:has(.artifact-opening) [data-pane]:first-child) {
        flex-grow: 100 !important;
    }
    :global(.artifact-pane-group:has(.artifact-opening) [data-pane]:last-child) {
        flex-grow: 0 !important;
    }

    /* Closing: reverse animation (chat expands, pane collapses), then the
       pane unmounts after the transition. Same !important-override trick. */
    :global(.artifact-pane-group:has(.artifact-closing) [data-pane]:first-child) {
        flex-grow: 100 !important;
    }
    :global(.artifact-pane-group:has(.artifact-closing) [data-pane]:last-child) {
        flex-grow: 0 !important;
    }

    /* Dragging must not fight the transition. */
    :global(.artifact-pane-group:has([data-pane-resizer][data-active]) [data-pane]) {
        transition-duration: 0ms !important;
    }
</style>
