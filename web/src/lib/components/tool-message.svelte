<script lang="ts">
    import { safeHref } from '$lib/markdown/marked'
    import * as Accordion from '$lib/components/ui/accordion'
    import {
        Search,
        FileText,
        TextSearch,
        Play,
        FileCode,
        Terminal,
        Pencil,
        FilePen,
        Image,
        Users,
        BookOpen,
        Clock,
        Mail,
        PackageSearch,
        ToolCase,
        Globe,
        Folder,
        History,
        Settings,
    } from '@lucide/svelte'
    import type { ToolMessageContent, ToolName } from '$lib/types/message'
    import { ToolApprovalStatus } from '$lib/types/message'
    import OAuthRequiredCard from '$lib/components/oauth-integrations/oauth-required-card.svelte'
    import { AUTOMATIC_APPROVAL_LABELS } from '$lib/types/approvals'
    import { cn } from '$lib/utils'
    import { connectorActionTitle } from '$lib/utils/approval-display'
    import {
        groupedToolSummary,
        isToolCallComplete,
        isToolCallFailed,
        toolInputKey as inputKeyForTool,
    } from '$lib/utils/tool-call-display'
    import {
        getIconFromSearchResult,
        getSourceIconPath,
        getSourceDisplayName,
    } from '$lib/utils/icons'
    import ArtifactChip from '$lib/components/artifacts/artifact-chip.svelte'
    import ArtifactInline from '$lib/components/artifacts/artifact-inline.svelte'
    import { artifactDisplayMode, artifactFromToolCall } from '$lib/utils/artifacts'
    import { SourceType } from '$lib/types'
    import LocalEditDiff from '$lib/components/local-edit-diff.svelte'
    import { isLocalEditTool } from '$lib/utils/local-edit'
    import { themeStore } from '$lib/themes/store.svelte'

    type Props = {
        messages: ToolMessageContent[]
        groupKey?: string
        isStreaming?: boolean
        isAdmin?: boolean
        onOAuthComplete?: () => void
        showOAuthCard?: boolean
        // Key of the artifact currently displayed in the side pane.
        activeArtifactKey?: string | null
        // Key of the artifact to briefly emphasize (freshly presented).
        emphasizeArtifactKey?: string | null
        onOpenArtifact?: (artifact: ArtifactData) => void
    }

    type SearchResult = NonNullable<ToolMessageContent['toolResult']>['content'][number]

    type ArtifactData = import('$lib/utils/artifacts').ArtifactData

    const ToolIndicators: Record<string, { loading: string; loaded: string }> = {
        search: { loading: 'Searching', loaded: 'Searched' },
        search_documents: { loading: 'Searching', loaded: 'Searched' },
        web_search: { loading: 'Searching web', loaded: 'Searched web' },
        fetch_web_page: { loading: 'Fetching web page', loaded: 'Fetched web page' },
        read_document: { loading: 'Reading', loaded: 'Read' },
        write_file: { loading: 'Writing', loaded: 'Wrote' },
        edit_file: { loading: 'Editing', loaded: 'Edited' },
        read_file: { loading: 'Reading', loaded: 'Read' },
        run_bash: { loading: 'Running', loaded: 'Ran' },
        run_python: { loading: 'Running', loaded: 'Ran' },
        present_artifact: { loading: 'Presenting', loaded: 'Presented' },
        render_widget: { loading: 'Building widget', loaded: 'Built widget' },
        search_people: { loading: 'Searching people', loaded: 'Searched people' },
        search_chats: { loading: 'Searching chats', loaded: 'Searched chats' },
        list_chats: { loading: 'Listing chats', loaded: 'Listed chats' },
        read_chat: { loading: 'Reading chat', loaded: 'Read chat' },
        tool_search: { loading: 'Searching tools', loaded: 'Searched tools' },
        load_tool: { loading: 'Loading tool', loaded: 'Loaded tool' },
        load_tool_set: { loading: 'Loading tool set', loaded: 'Loaded tool set' },
        skill_search: { loading: 'Searching skills', loaded: 'Searched skills' },
        load_skill: { loading: 'Loading skill', loaded: 'Loaded skill' },
        send_email: { loading: 'Sending email', loaded: 'Sent email' },
        get_settings: { loading: 'Checking settings', loaded: 'Checked settings' },
        get_sync_history: {
            loading: 'Checking sync history',
            loaded: 'Checked sync history',
        },
        change_setting: { loading: 'Changing setting', loaded: 'Changed setting' },
        list_scheduled_tasks: {
            loading: 'Checking scheduled tasks',
            loaded: 'Checked scheduled tasks',
        },
        create_scheduled_task: { loading: 'Scheduling task', loaded: 'Scheduled task' },
        update_scheduled_task: {
            loading: 'Changing scheduled task',
            loaded: 'Changed scheduled task',
        },
        pause_scheduled_task: {
            loading: 'Pausing scheduled task',
            loaded: 'Paused scheduled task',
        },
        resume_scheduled_task: {
            loading: 'Resuming scheduled task',
            loaded: 'Resumed scheduled task',
        },
        run_scheduled_task: {
            loading: 'Starting scheduled task',
            loaded: 'Started scheduled task',
        },
        delete_scheduled_task: {
            loading: 'Deleting scheduled task',
            loaded: 'Deleted scheduled task',
        },
        local_read_file: { loading: 'Reading', loaded: 'Read' },
        local_list_dir: { loading: 'Listing', loaded: 'Listed' },
        local_glob: { loading: 'Finding files', loaded: 'Found files' },
        local_grep: { loading: 'Searching', loaded: 'Searched' },
        local_edit_file: { loading: 'Editing', loaded: 'Edited' },
        local_write_file: { loading: 'Writing', loaded: 'Wrote' },
        local_run_command: { loading: 'Running', loaded: 'Ran' },
    }

    const ToolApprovalColors: Record<ToolApprovalStatus, string> = {
        [ToolApprovalStatus.Pending]: 'text-warning-foreground',
        [ToolApprovalStatus.Approved]: 'text-success-foreground',
        [ToolApprovalStatus.Denied]: 'text-destructive',
    }

    let {
        messages,
        groupKey,
        isStreaming = false,
        isAdmin = false,
        onOAuthComplete = () => {},
        showOAuthCard = true,
        activeArtifactKey = null,
        emphasizeArtifactKey = null,
        onOpenArtifact,
    }: Props = $props()

    let primaryMessage = $derived(messages[0])
    let toolName = $derived(primaryMessage.toolUse.name as ToolName)
    let accordionKey = $derived(groupKey ?? `tool:${primaryMessage.toolUse.id}`)
    let selectedItem = $state<string>()
    let isComplete = $derived(messages.every(isToolCallComplete))
    let hasError = $derived(messages.some(isToolCallFailed))
    let isDenied = $derived(
        hasError &&
            messages.every(
                (message) =>
                    !isToolCallFailed(message) ||
                    message.approval?.status === ToolApprovalStatus.Denied,
            ),
    )
    // Named only when it covers the whole row, so a mixed group doesn't claim too much.
    let automaticLabel = $derived.by(() => {
        const labels = new Set(
            messages.map((message) =>
                message.automaticApproval
                    ? AUTOMATIC_APPROVAL_LABELS[message.automaticApproval.source]
                    : null,
            ),
        )
        const [only] = labels
        return labels.size === 1 ? only : null
    })
    let needsAuth = $derived(messages.some((message) => Boolean(message.oauthRequired)))
    let needsApproval = $derived(
        !isComplete &&
            messages.some((message) => message.approval?.status === ToolApprovalStatus.Pending),
    )
    let isRunning = $derived(
        isStreaming && !needsAuth && !needsApproval && !hasError && !isComplete,
    )
    // Stopping a response persists the tool call without a result, so it never completes.
    let isStopped = $derived(
        !isStreaming && !needsAuth && !needsApproval && !hasError && !isComplete,
    )
    let isSearch = $derived(
        toolName === 'search' || toolName === 'search_documents' || toolName === 'web_search',
    )
    let isPeopleSearch = $derived(toolName === 'search_people')
    let isScript = $derived(toolName === 'run_python' || toolName === 'run_bash')
    let isConnectorAction = $derived(toolName.includes('__'))
    let isLocalTool = $derived(toolName.startsWith('local_'))
    let isLocalEdit = $derived(isLocalEditTool(toolName))
    let isMetaTool = $derived(['tool_search', 'load_tool', 'load_tool_set'].includes(toolName))
    let isSkillTool = $derived(['skill_search', 'load_skill'].includes(toolName))
    let connectorSourceType = $derived(isConnectorAction ? toolName.split('__')[0] : null)
    let connectorIconPath = $derived(
        connectorSourceType ? getSourceIconPath(connectorSourceType) : null,
    )
    let connectorDisplayName = $derived(
        isConnectorAction ? connectorActionTitle(toolName) : toolName,
    )
    let toolInputKey = $derived(inputKeyForTool(toolName))

    function inputRecord(message: ToolMessageContent): Record<string, unknown> {
        const input: unknown = message.toolUse.input
        if (typeof input !== 'object' || input === null || Array.isArray(input)) return {}
        return input as Record<string, unknown>
    }

    function inputValue(message: ToolMessageContent, key: string | null): unknown {
        if (!key) return null
        return inputRecord(message)[key]
    }

    function stringInput(message: ToolMessageContent, key: string | null): string | null {
        const value = inputValue(message, key)
        return typeof value === 'string' ? value : null
    }

    function summarizeValue(value: unknown, maxLength = 80): string | null {
        if (value === null || value === undefined) return null
        const encoded = typeof value === 'string' ? value : JSON.stringify(value)
        const text = encoded ?? String(value)
        return text.length > maxLength ? `${text.substring(0, maxLength)}...` : text
    }

    function inputSummary(message: ToolMessageContent): string | null {
        if (toolName === 'load_tool_set') {
            return summarizeValue(inputValue(message, 'source_type'))
        }
        // Its only input is an id, which says nothing to the user.
        if (toolName === 'get_sync_history') return null
        if (toolName === 'change_setting') {
            return stringInput(message, 'setting')?.replaceAll('_', ' ') ?? null
        }
        const directValue = summarizeValue(inputValue(message, toolInputKey))
        if (directValue) return directValue

        const params = Object.entries(inputRecord(message))
        if (params.length === 0) return null
        return params
            .slice(0, 2)
            .map(([key, value]) => `${key}: ${summarizeValue(value, 40) ?? 'missing'}`)
            .join(', ')
    }

    const MAX_VISIBLE_RESULT_SOURCES = 3
    let resultSources = $derived(
        Array.from(
            new Set(
                messages.flatMap((message) =>
                    (message.toolResult?.content ?? [])
                        .map((result) => result.source_type)
                        .filter((source): source is string => Boolean(source)),
                ),
            ),
        ).slice(0, MAX_VISIBLE_RESULT_SOURCES),
    )
    let resultCount = $derived(
        messages.reduce((count, message) => count + (message.toolResult?.content.length ?? 0), 0),
    )
    const MAX_VISIBLE_SEARCH_RESULTS = 5
    let statusIndicator = $derived(
        needsAuth
            ? 'Needs auth'
            : needsApproval
              ? 'Needs approval'
              : isDenied
                ? 'Declined'
                : hasError
                  ? 'Failed'
                  : isStopped
                    ? 'Stopped'
                    : isComplete
                      ? ToolIndicators[toolName]?.loaded || 'Completed'
                      : ToolIndicators[toolName]?.loading || 'Running',
    )

    function localToolSummary(message: ToolMessageContent): string {
        const indicator = ToolIndicators[toolName]
        // "Wrote oats.md (declined)" would say it happened.
        const verb = isStopped
            ? 'Stopped'
            : isComplete && !hasError
              ? indicator.loaded
              : indicator.loading
        const value = stringInput(message, toolInputKey)
        const detail =
            value === null
                ? ''
                : toolName === 'local_glob'
                  ? ` matching '${value}'`
                  : toolName === 'local_grep'
                    ? ` for '${value}'`
                    : ` ${value}`
        const state = needsApproval
            ? ' (needs approval)'
            : isDenied
              ? ' (declined)'
              : hasError
                ? ' (failed)'
                : ''
        return `${verb}${detail}${state}`
    }

    let summary = $derived.by(() => {
        if (isLocalTool && toolName in ToolIndicators) return localToolSummary(primaryMessage)
        if (toolName === 'run_python') {
            if (hasError) return 'Failed to run script'
            if (isStopped) return 'Stopped script'
            if (messages.length > 1) {
                return `${isComplete ? 'Wrote' : 'Writing'} ${messages.length} scripts`
            }
            return isComplete ? 'Wrote script' : 'Writing script'
        }
        if (toolName === 'run_bash') {
            if (hasError) return 'Failed to run command'
            if (isStopped) return 'Stopped command'
            if (messages.length > 1) {
                return `${isComplete ? 'Ran' : 'Running'} ${messages.length} commands`
            }
            return isComplete ? 'Ran command' : 'Running command'
        }

        if (isSearch) {
            const verb = hasError
                ? 'Failed'
                : isStopped
                  ? 'Stopped'
                  : isComplete
                    ? toolName === 'web_search'
                        ? 'Searched web'
                        : 'Searched'
                    : toolName === 'web_search'
                      ? 'Searching web'
                      : 'Searching'
            if (messages.length > 1) {
                if (hasError) return `Failed after ${messages.length} searches`
                if (isStopped) return `Stopped after ${messages.length} searches`
                if (isComplete && resultCount > 0) return `Ran ${messages.length} searches ·`
                if (isComplete) return `Ran ${messages.length} searches`
                return `Running ${messages.length} searches`
            }
            return `${verb}: ${stringInput(primaryMessage, 'query') ?? 'missing query'}`
        }

        if (messages.length > 1) {
            const count = messages.length
            if (isConnectorAction) return `${statusIndicator}: ${connectorDisplayName} ×${count}`
            const blocked =
                needsAuth || needsApproval || hasError || isStopped ? statusIndicator : null
            return groupedToolSummary(toolName, count, isComplete, blocked, statusIndicator)
        }

        const detail = isConnectorAction ? connectorDisplayName : inputSummary(primaryMessage)
        if (!detail) return statusIndicator
        if (isConnectorAction) return `${statusIndicator}: ${detail}`
        // File-oriented tools: always show the file name, no need to expand.
        if (toolName === 'read_document' || toolName === 'write_file' || toolName === 'read_file') {
            return `${statusIndicator}: ${detail}`
        }
        return selectedItem === accordionKey ? `${statusIndicator} (${detail})` : statusIndicator
    })

    function scriptText(message: ToolMessageContent): string | null {
        return stringInput(message, toolName === 'run_python' ? 'code' : 'command')
    }

    function getSearchResultIconPath(result: SearchResult): string | null {
        if (result.source_type) {
            return getSourceIconPath(result.source_type) ?? getIconFromSearchResult(result.source)
        }
        return getIconFromSearchResult(result.source)
    }

    function searchResultLabel(result: SearchResult): string {
        if (toolName === 'web_search') {
            try {
                return new URL(result.source).hostname
            } catch {
                return result.title
            }
        }
        return result.title
    }

    let artifactData = $derived(
        messages
            .map(artifactFromToolCall)
            .filter((artifact): artifact is ArtifactData => artifact !== null),
    )

    let isArtifact = $derived(toolName === 'present_artifact' && artifactData.length > 0)
</script>

{#if isArtifact}
    {#each artifactData as artifact (artifact.key)}
        <div class="mt-2">
            {#if artifactDisplayMode(artifact.content_type, artifact.url, artifact.display_mode) === 'inline'}
                <ArtifactInline {artifact} />
            {:else}
                <ArtifactChip
                    {artifact}
                    isActive={activeArtifactKey !== null && artifact.key === activeArtifactKey}
                    emphasize={artifact.key === emphasizeArtifactKey}
                    onOpen={onOpenArtifact} />
            {/if}
        </div>
    {/each}
{:else}
    <Accordion.Root type="single" bind:value={selectedItem} class="tool-message-accordion">
        <Accordion.Item value={accordionKey} class="border-0 [&>h3]:m-0">
            <Accordion.Trigger
                class="text-muted-foreground hover:text-foreground inline-flex !h-8 !w-fit max-w-full flex-none cursor-pointer !items-center justify-start !gap-1.5 border-0 px-0 !py-1.5 text-sm font-normal whitespace-nowrap hover:no-underline [&:hover>svg]:opacity-100 [&>svg]:opacity-0{isRunning
                    ? ' text-shimmer'
                    : ''}">
                <div class="flex min-w-0 flex-1 items-center gap-2">
                    {#if isSearch && toolName === 'web_search'}
                        <Globe class="size-4 shrink-0" />
                    {:else if isSearch && resultSources.length > 0}
                        <div class="flex shrink-0 items-center gap-1">
                            {#each resultSources as source (source)}
                                {@const sourceIcon = getSourceIconPath(source)}
                                {#if sourceIcon}
                                    <img
                                        src={sourceIcon}
                                        alt={getSourceDisplayName(source as SourceType) || source}
                                        title={getSourceDisplayName(source as SourceType) || source}
                                        class="!m-0 size-4 shrink-0" />
                                {/if}
                            {/each}
                        </div>
                    {:else if isSearch && (toolName === 'search' || toolName === 'search_documents')}
                        <img
                            src={themeStore.current.omniLogoLight}
                            alt="Omni"
                            class="omni-logo-light !m-0 size-4 shrink-0 rounded-sm" />
                        <img
                            src={themeStore.current.omniLogoDark}
                            alt="Omni"
                            class="omni-logo-dark !m-0 size-4 shrink-0 rounded-sm" />
                    {:else if isSearch}
                        <Search class="size-4 shrink-0" />
                    {:else if toolName === 'search_chats' || toolName === 'list_chats'}
                        <Search class="size-4 shrink-0" />
                    {:else if toolName === 'run_python'}
                        <FileCode class="size-4 shrink-0" />
                    {:else if toolName === 'run_bash'}
                        <Terminal class="size-4 shrink-0" />
                    {:else if toolName === 'read_document'}
                        <TextSearch class="size-4 shrink-0" />
                    {:else if toolName === 'read_chat'}
                        <BookOpen class="size-4 shrink-0" />
                    {:else if toolName === 'search_people'}
                        <Users class="size-4 shrink-0" />
                    {:else if toolName === 'local_list_dir'}
                        <Folder class="size-4 shrink-0" />
                    {:else if toolName === 'local_glob' || toolName === 'local_grep'}
                        <Search class="size-4 shrink-0" />
                    {:else if toolName === 'local_run_command'}
                        <Terminal class="size-4 shrink-0" />
                    {:else if toolName === 'local_write_file'}
                        <Pencil class="size-4 shrink-0" />
                    {:else if toolName === 'local_edit_file'}
                        <FilePen class="size-4 shrink-0" />
                    {:else if toolName === 'write_file'}
                        <Pencil class="size-4 shrink-0" />
                    {:else if toolName === 'edit_file'}
                        <FilePen class="size-4 shrink-0" />
                    {:else if toolName === 'present_artifact'}
                        <Image class="size-4 shrink-0" />
                    {:else if isSkillTool}
                        <BookOpen class="size-4 shrink-0" />
                    {:else if toolName.endsWith('_scheduled_task') || toolName === 'list_scheduled_tasks'}
                        <Clock class="size-4 shrink-0" />
                    {:else if toolName === 'get_settings' || toolName === 'change_setting'}
                        <Settings class="size-4 shrink-0" />
                    {:else if toolName === 'get_sync_history'}
                        <History class="size-4 shrink-0" />
                    {:else if toolName === 'send_email'}
                        <Mail class="size-4 shrink-0" />
                    {:else if toolName === 'tool_search'}
                        <PackageSearch class="size-4 shrink-0" />
                    {:else if isMetaTool}
                        <ToolCase class="size-4 shrink-0" />
                    {:else if isConnectorAction}
                        {#if connectorIconPath}
                            <img
                                src={connectorIconPath}
                                alt={connectorSourceType}
                                class="!m-0 size-4 shrink-0" />
                        {:else}
                            <Play class="size-4 shrink-0" />
                        {/if}
                    {:else}
                        <FileText class="size-4 shrink-0" />
                    {/if}
                    <span class="min-w-0 truncate text-left">{summary}</span>
                    {#if isSearch && resultCount > 0}
                        <span class="text-muted-foreground shrink-0 text-xs">
                            {resultCount}
                            {resultCount === 1 ? 'result' : 'results'}
                        </span>
                    {/if}
                    {#if automaticLabel}
                        <span class="text-muted-foreground shrink-0 text-xs">{automaticLabel}</span>
                    {/if}
                </div>
            </Accordion.Trigger>
            <Accordion.Content class={cn('border-0 px-0', isSearch && 'pt-2')}>
                {#if isScript}
                    <div class="space-y-3 pl-6">
                        {#each messages as message (message.toolUse.id)}
                            <div class="space-y-1">
                                {#if messages.length > 1}
                                    <div class="text-muted-foreground text-xs">
                                        {toolName === 'run_python'
                                            ? 'Python script'
                                            : 'Bash command'}
                                    </div>
                                {/if}
                                <pre
                                    class="bg-muted max-h-64 overflow-auto rounded-lg p-3 font-mono text-xs leading-relaxed"><code
                                        >{scriptText(message) ??
                                            'Missing script input.'}</code></pre>
                                {#if message.actionResult}
                                    <pre
                                        class={cn(
                                            'text-foreground max-h-48 overflow-auto rounded-lg p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap',
                                            isToolCallFailed(message)
                                                ? 'bg-danger text-danger-foreground'
                                                : 'bg-muted',
                                        )}>{message.actionResult.text}</pre>
                                {/if}
                            </div>
                        {/each}
                    </div>
                {:else if isSearch}
                    <div class="space-y-3 pl-6">
                        {#each messages as message (message.toolUse.id)}
                            <div class="space-y-2">
                                {#if messages.length > 1}
                                    <div class="text-muted-foreground text-xs">
                                        {stringInput(message, 'query') ?? 'Missing query.'}
                                    </div>
                                {/if}
                                {#if message.toolResult && message.toolResult.content.length > 0}
                                    {@const results = message.toolResult.content}
                                    {@const visibleResults = results.slice(
                                        0,
                                        MAX_VISIBLE_SEARCH_RESULTS,
                                    )}
                                    <div class="flex flex-wrap gap-1.5">
                                        {#each visibleResults as result, resultIndex (`${message.toolUse.id}:${resultIndex}`)}
                                            {@const resultIcon = getSearchResultIconPath(result)}
                                            {@const resultLabel = searchResultLabel(result)}
                                            {#if result.source.startsWith('http://') || result.source.startsWith('https://')}
                                                <a
                                                    href={safeHref(result.source.split('#')[0])}
                                                    target="_blank"
                                                    rel="external noopener noreferrer"
                                                    title={result.title}
                                                    class="bg-muted hover:bg-accent text-muted-foreground inline-flex h-5 max-w-56 items-center gap-1 rounded-sm px-1.5 text-xs no-underline transition-colors">
                                                    {#if resultIcon}
                                                        <img
                                                            src={resultIcon}
                                                            alt=""
                                                            class="!m-0 size-3.5 shrink-0 rounded-full" />
                                                    {/if}
                                                    <span class="truncate">{resultLabel}</span>
                                                </a>
                                            {:else}
                                                <span
                                                    title={result.title}
                                                    class="bg-muted text-muted-foreground inline-flex h-5 max-w-56 items-center gap-1 rounded-sm px-1.5 text-xs">
                                                    {#if resultIcon}
                                                        <img
                                                            src={resultIcon}
                                                            alt=""
                                                            class="!m-0 size-3.5 shrink-0 rounded-full" />
                                                    {/if}
                                                    <span class="truncate">{resultLabel}</span>
                                                </span>
                                            {/if}
                                        {/each}
                                        {#if results.length > visibleResults.length}
                                            <span
                                                class="bg-muted text-muted-foreground inline-flex h-5 items-center rounded-sm px-1.5 text-xs">
                                                and {results.length - visibleResults.length} more
                                            </span>
                                        {/if}
                                    </div>
                                {:else if isToolCallFailed(message)}
                                    <div class="text-danger-foreground text-xs">
                                        {message.actionResult?.text ?? 'Search failed.'}
                                    </div>
                                {:else if isToolCallComplete(message)}
                                    <div class="text-muted-foreground text-xs">
                                        No results found
                                    </div>
                                {:else}
                                    <div class="text-muted-foreground text-xs">
                                        Waiting for results...
                                    </div>
                                {/if}
                            </div>
                        {/each}
                    </div>
                {:else if isPeopleSearch}
                    <div class="space-y-3 pl-6">
                        {#each messages as message (message.toolUse.id)}
                            <div class="space-y-1 text-sm">
                                {#if message.actionResult}
                                    <pre
                                        class={cn(
                                            'text-foreground max-h-48 overflow-auto rounded-lg p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap',
                                            isToolCallFailed(message)
                                                ? 'bg-danger text-danger-foreground'
                                                : 'bg-muted',
                                        )}>{message.actionResult.text}</pre>
                                {:else if isToolCallFailed(message)}
                                    <div class="text-danger-foreground text-xs">
                                        People search failed.
                                    </div>
                                {:else if isToolCallComplete(message)}
                                    <div class="text-muted-foreground text-xs">
                                        No people found matching the query.
                                    </div>
                                {:else}
                                    <div class="text-muted-foreground text-xs">
                                        Waiting for results...
                                    </div>
                                {/if}
                            </div>
                        {/each}
                    </div>
                {:else}
                    <div class="space-y-3 pl-6">
                        {#each messages as message (message.toolUse.id)}
                            <div class="space-y-1 text-sm">
                                {#if isLocalEdit}
                                    <LocalEditDiff {toolName} input={inputRecord(message)} />
                                {/if}
                                {#if message.actionResult && !(isLocalEdit && !isToolCallFailed(message))}
                                    <pre
                                        class={cn(
                                            'text-foreground max-h-48 overflow-auto rounded-lg p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap',
                                            isToolCallFailed(message)
                                                ? 'bg-danger text-danger-foreground'
                                                : 'bg-muted',
                                        )}>{message.actionResult.text}</pre>
                                {/if}
                                {#if message.automaticApproval}
                                    <div class="text-muted-foreground text-xs">
                                        {AUTOMATIC_APPROVAL_LABELS[
                                            message.automaticApproval.source
                                        ]}{message.automaticApproval.reason
                                            ? `: ${message.automaticApproval.reason}`
                                            : ''}
                                    </div>
                                {/if}
                                {#if message.approval}
                                    <div
                                        class={cn(
                                            'text-xs font-medium',
                                            ToolApprovalColors[message.approval.status],
                                        )}>
                                        {message.approval.status}
                                    </div>
                                {/if}
                            </div>
                        {/each}
                    </div>
                {/if}
            </Accordion.Content>
        </Accordion.Item>
    </Accordion.Root>
{/if}

{#if showOAuthCard}
    {#each messages as message (message.toolUse.id)}
        {#if message.oauthRequired}
            <div class="mt-2">
                <OAuthRequiredCard
                    oauthRequired={message.oauthRequired}
                    {toolName}
                    {isAdmin}
                    onComplete={onOAuthComplete} />
            </div>
        {/if}
    {/each}
{/if}

<style>
    :global(.tool-message-accordion [data-slot='accordion-content'][data-state='closed']) {
        display: none;
    }
</style>
