<script lang="ts">
    import * as Accordion from '$lib/components/ui/accordion'
    import type { MessageContent, OAuthRequired, ToolMessageContent } from '$lib/types/message'
    import type { ArtifactData } from '$lib/utils/artifacts'
    import type { TextCitationParam } from '@anthropic-ai/sdk/resources/messages'
    import type { NormalizedCitation } from '$lib/utils/citations'
    import ToolMessage from './tool-message.svelte'
    import DelegateRow from './delegate-row.svelte'
    import {
        DELEGATE_TOOL_NAME,
        SEND_MESSAGE_TOOL_NAME,
        WAIT_TOOL_NAME,
        type SubagentRunView,
    } from '$lib/types/subagent'
    import { messageText } from '$lib/utils/subagents'
    import AgentMessage from './agent-message.svelte'
    import QuestionAnswerRow from './question-answer-row.svelte'
    import { ASK_USER_TOOL_NAME } from '$lib/types/question'
    import MarkdownMessage from './markdown-message.svelte'
    import OAuthRequiredCard from '$lib/components/oauth-integrations/oauth-required-card.svelte'
    import {
        formatDuration,
        groupToolCallContent,
        isToolCallComplete,
        isShownInline,
        isShownWidget,
        isToolCallFailed,
        partitionStreamingWork,
        splitToolCallContent,
        type ToolCallDisplayItem,
    } from '$lib/utils/tool-call-display'
    import { fly, slide } from 'svelte/transition'
    import ThinkingIndicator from './thinking-indicator.svelte'
    import WidgetView from './widgets/widget-view.svelte'
    import MemoryLine from './memory/memory-line.svelte'

    type Props = {
        content: MessageContent
        isStreaming: boolean
        stripThinkingContent: (text: string, tag: string) => string
        isAdmin?: boolean
        hasError?: boolean
        startedAt?: Date
        completedAt?: Date
        onOAuthComplete?: () => void
        // Rotating verb for the between-rounds waiting indicator, e.g. 'Thinking'.
        thinkingText?: string | null
        // The run is live but paused (approval/OAuth card) and the stream flag
        // is off; keep older steps folded instead of expanding the full list.
        isPaused?: boolean
        // Artifact side-pane state, forwarded to artifact rows.
        activeArtifactKey?: string | null
        emphasizeArtifactKey?: string | null
        onOpenArtifact?: (artifact: ArtifactData) => void
        resolveCitation?: (citation: TextCitationParam) => NormalizedCitation
        onPreviewCitation?: (citation: NormalizedCitation) => void
        // Sub-agents of this chat's `delegate` calls.
        subagentRuns?: SubagentRunView[]
    }

    type OAuthCardEntry = {
        key: string
        toolName: string
        oauthRequired: OAuthRequired
    }

    let {
        content,
        isStreaming,
        stripThinkingContent,
        isAdmin = false,
        hasError = false,
        startedAt,
        completedAt,
        onOAuthComplete = () => {},
        thinkingText = null,
        isPaused = false,
        activeArtifactKey = null,
        emphasizeArtifactKey = null,
        onOpenArtifact,
        resolveCitation,
        onPreviewCitation,
        subagentRuns = [],
    }: Props = $props()

    let workExpanded = $state<string>()
    let contentParts = $derived(splitToolCallContent(content))
    let allWorkItems = $derived(
        groupToolCallContent(contentParts.work.filter((block) => !isShownInline(block))),
    )
    // Widgets and memory lines before the model's last working step still belong in view.
    let earlyInline = $derived(contentParts.work.filter(isShownInline))
    let workItems = $derived(
        allWorkItems.filter((item) =>
            item.type === 'tools'
                ? item.group.toolName !== 'present_artifact' &&
                  item.group.toolName !== WAIT_TOOL_NAME
                : stripThinkingContent(item.block.text, 'thinking').trim().length > 0,
        ),
    )
    let artifactItems = $derived(
        allWorkItems.filter(
            (item): item is Extract<ToolCallDisplayItem, { type: 'tools' }> =>
                item.type === 'tools' && item.group.toolName === 'present_artifact',
        ),
    )
    let toolBlocks = $derived(
        content.filter((block): block is ToolMessageContent => block.type === 'tool'),
    )
    let finalResponseBlocks = $derived(contentParts.response)
    let hasCollapsibleWork = $derived(workItems.some((item) => !isQuestion(item)))
    let hasFinalResponse = $derived(finalResponseBlocks.some(hasVisibleResponse))
    let allToolsComplete = $derived(
        toolBlocks.length > 0 && toolBlocks.every((block) => isToolCallComplete(block)),
    )
    // The model is working between rounds: every tool call has finished, and no
    // response text has started streaming yet. This replaces the per-row shimmer
    // while the agent decides what to do next.
    let awaitingModel = $derived(
        isStreaming && allToolsComplete && !finalResponseBlocks.some(hasVisibleResponse),
    )
    let canCollapseWork = $derived(
        !isStreaming && !hasError && hasFinalResponse && allToolsComplete && hasCollapsibleWork,
    )
    let streamingPartition = $derived(partitionStreamingWork(workItems, isStreaming || isPaused))
    let duration = $derived(formatDuration(startedAt, completedAt))
    let failedSteps = $derived(toolBlocks.filter(isToolCallFailed).length)

    function hasVisibleResponse(block: (typeof finalResponseBlocks)[number]): boolean {
        // A memory line alone is not the answer; the model is still to reply.
        if (block.type === 'tool') return isShownWidget(block)
        return stripThinkingContent(block.text, 'thinking').trim().length > 0
    }

    function blockRenderKey(block: MessageContent[number]): string {
        if (block.type === 'text') return `text:${block.id}`
        return `${block.type}:${block.id}`
    }

    function isQuestion(
        item: ToolCallDisplayItem,
    ): item is Extract<ToolCallDisplayItem, { type: 'tools' }> {
        return item.type === 'tools' && item.group.toolName === ASK_USER_TOOL_NAME
    }

    function workItemKey(item: ToolCallDisplayItem): string {
        return item.type === 'text' ? `text:${item.block.id}` : item.group.key
    }

    function oauthCardEntries(blocks: ToolMessageContent[]): OAuthCardEntry[] {
        const seen: string[] = []
        const entries: OAuthCardEntry[] = []
        for (const block of blocks) {
            if (!block.oauthRequired) continue
            const key = `${block.oauthRequired.sourceId}:${block.oauthRequired.provider}`
            if (seen.includes(key)) continue
            seen.push(key)
            entries.push({
                key,
                toolName: block.toolUse.name,
                oauthRequired: block.oauthRequired,
            })
        }
        return entries
    }

    function messageLabel(message: ToolMessageContent): string {
        const input = message.toolUse.input as Record<string, unknown> | null
        const run = subagentRuns.find((run) => run.runId === input?.subagent_id)
        return run ? `To ${run.title}` : 'To a sub-agent'
    }

    function toolBlocksOf(items: ToolCallDisplayItem[]): ToolMessageContent[] {
        return items.flatMap((item) => (item.type === 'tools' ? item.group.messages : []))
    }
</script>

{#snippet workTimeline(items: ToolCallDisplayItem[])}
    <div class="space-y-1">
        {#each items as item (workItemKey(item))}
            {#if item.type === 'text'}
                <div class="min-w-0 break-words [&_ol]:my-1 [&_p]:my-1 [&_ul]:my-1">
                    <MarkdownMessage
                        content={stripThinkingContent(item.block.text, 'thinking')}
                        citations={item.block.citations}
                        {isStreaming}
                        {resolveCitation}
                        {onPreviewCitation} />
                </div>
            {:else if item.group.toolName === ASK_USER_TOOL_NAME}
                {@render questionRows(item.group.messages)}
            {:else if item.group.toolName === DELEGATE_TOOL_NAME}
                {#each item.group.messages as message (message.toolUse.id)}
                    <div in:fly={{ y: 4, duration: 300 }}>
                        <DelegateRow {message} runs={subagentRuns} {isStreaming} />
                    </div>
                {/each}
            {:else if item.group.toolName === SEND_MESSAGE_TOOL_NAME}
                {#each item.group.messages as message (message.toolUse.id)}
                    {@const text = messageText(message)}
                    {#if text !== null}
                        <div in:fly={{ y: 4, duration: 300 }}>
                            <AgentMessage
                                label={messageLabel(message)}
                                {text}
                                failed={isToolCallFailed(message)}
                                error={message.actionResult?.text ?? null} />
                        </div>
                    {/if}
                {/each}
            {:else}
                <div in:fly={{ y: 4, duration: 300 }}>
                    <ToolMessage
                        messages={item.group.messages}
                        groupKey={item.group.key}
                        {isStreaming}
                        {isAdmin}
                        {onOAuthComplete}
                        {activeArtifactKey}
                        {emphasizeArtifactKey}
                        {onOpenArtifact}
                        showOAuthCard={false} />
                </div>
            {/if}
        {/each}
        {#each oauthCardEntries(toolBlocksOf(items)) as entry (`oauth:${entry.key}`)}
            <div>
                <OAuthRequiredCard
                    oauthRequired={entry.oauthRequired}
                    toolName={entry.toolName}
                    {isAdmin}
                    onComplete={onOAuthComplete} />
            </div>
        {/each}
    </div>
{/snippet}

{#snippet questionRows(messages: ToolMessageContent[])}
    {#each messages as message (message.toolUse.id)}
        <div in:fly={{ y: 4, duration: 300 }}>
            <QuestionAnswerRow {message} />
        </div>
    {/each}
{/snippet}

<!-- The user's own answers stay visible when the steps around them are folded away. -->
{#snippet foldedQuestions(items: ToolCallDisplayItem[])}
    {#each items.filter(isQuestion) as item (workItemKey(item))}
        {@render questionRows(item.group.messages)}
    {/each}
{/snippet}

{#snippet inlineBlock(block: ToolMessageContent)}
    <div class={isShownWidget(block) ? 'my-3' : 'my-1'} in:fly={{ y: 4, duration: 300 }}>
        {#if isShownWidget(block)}
            <WidgetView message={block} />
        {:else}
            <MemoryLine message={block} />
        {/if}
    </div>
{/snippet}

{#snippet artifactList()}
    {#each earlyInline as block (block.toolUse.id)}
        {@render inlineBlock(block)}
    {/each}
    <div class="space-y-2">
        {#each artifactItems as item (workItemKey(item))}
            <div in:fly={{ y: 4, duration: 300 }}>
                <ToolMessage
                    messages={item.group.messages}
                    groupKey={item.group.key}
                    {isStreaming}
                    {isAdmin}
                    {onOAuthComplete}
                    {activeArtifactKey}
                    {emphasizeArtifactKey}
                    {onOpenArtifact}
                    showOAuthCard={false} />
            </div>
        {/each}
    </div>
{/snippet}

{#if canCollapseWork}
    <div transition:slide={{ duration: 200 }}>
        <Accordion.Root type="single" bind:value={workExpanded} class="tool-calls-group-accordion">
            <Accordion.Item value="work" class="border-0 [&>h3]:m-0">
                <Accordion.Trigger
                    class="text-muted-foreground hover:text-foreground inline-flex !h-8 !w-fit max-w-full flex-none cursor-pointer !items-center justify-start !gap-1.5 border-0 px-0 !py-1.5 text-sm font-normal whitespace-nowrap hover:no-underline">
                    Worked for {duration}{failedSteps > 0
                        ? ` · ${failedSteps} ${failedSteps === 1 ? 'step' : 'steps'} failed`
                        : ''}
                </Accordion.Trigger>
                <Accordion.Content class="border-0 px-0">
                    <div class="border-border mt-1 ml-2 border-l pl-4">
                        {@render workTimeline(workItems)}
                    </div>
                </Accordion.Content>
            </Accordion.Item>
        </Accordion.Root>
        {#if workExpanded !== 'work'}
            {@render foldedQuestions(workItems)}
        {/if}
        {@render artifactList()}
    </div>
{:else}
    <div transition:slide={{ duration: 200 }}>
        <div class="space-y-2">
            {#if streamingPartition.collapseActive}
                <Accordion.Root
                    type="single"
                    bind:value={workExpanded}
                    class="tool-calls-group-accordion">
                    <Accordion.Item value="steps" class="border-0 [&>h3]:m-0">
                        <Accordion.Trigger
                            class="text-muted-foreground hover:text-foreground inline-flex !h-8 !w-fit max-w-full flex-none cursor-pointer !items-center justify-start !gap-1.5 border-0 px-0 !py-1.5 text-sm font-normal whitespace-nowrap hover:no-underline">
                            {streamingPartition.previousStepsCount} previous step{streamingPartition.previousStepsCount ===
                            1
                                ? ''
                                : 's'}
                        </Accordion.Trigger>
                        <Accordion.Content class="border-0 px-0">
                            <div>{@render workTimeline(streamingPartition.collapsed)}</div>
                        </Accordion.Content>
                    </Accordion.Item>
                </Accordion.Root>
                {#if workExpanded !== 'steps'}
                    {@render foldedQuestions(streamingPartition.collapsed)}
                {/if}
            {/if}
            <div>{@render workTimeline(streamingPartition.visible)}</div>
            {@render artifactList()}
            {#if awaitingModel}
                <div class="flex pt-2">
                    <ThinkingIndicator text={thinkingText ?? 'Thinking'} />
                </div>
            {/if}
        </div>
    </div>
{/if}

{#each finalResponseBlocks as block (blockRenderKey(block))}
    {#if block.type === 'tool'}
        {@render inlineBlock(block)}
    {:else}
        <!-- Only tables and code blocks scroll sideways (see app.css), never the whole answer. -->
        <div class="min-w-0 break-words">
            <MarkdownMessage
                content={stripThinkingContent(block.text, 'thinking')}
                citations={block.citations}
                {isStreaming}
                {resolveCitation}
                {onPreviewCitation} />
        </div>
    {/if}
{/each}

<style>
    :global(.tool-calls-group-accordion [data-slot='accordion-content'][data-state='closed']) {
        display: none;
    }
</style>
