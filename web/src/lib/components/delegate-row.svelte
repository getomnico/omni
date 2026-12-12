<script lang="ts">
    import {
        Check,
        ChevronRight,
        Contrast,
        GitFork,
        LoaderCircle,
        Pause,
        Square,
        X,
    } from '@lucide/svelte'
    import type { ToolMessageContent } from '$lib/types/message'
    import {
        MESSAGE_MAIN_AGENT_TOOL_NAME,
        type SubagentRunView,
        type SubagentStatus,
    } from '$lib/types/subagent'
    import { cn } from '$lib/utils'
    import { isToolCallFailed } from '$lib/utils/tool-call-display'
    import {
        delegateLabel,
        delegateMeta,
        elapsedMs,
        formatClock,
        messageText,
        settleSubagentRun,
        subagentLineText,
    } from '$lib/utils/subagents'
    import ToolMessage from './tool-message.svelte'
    import MarkdownMessage from './markdown-message.svelte'
    import AgentMessage from './agent-message.svelte'

    type Props = {
        message: ToolMessageContent
        runs: SubagentRunView[]
        isStreaming: boolean
    }

    let { message, runs, isStreaming }: Props = $props()

    const StatusNames: Record<SubagentStatus, string> = {
        running: 'Running',
        waiting_for_approval: 'Waiting for approval',
        completed: 'Done',
        partial: 'Cut short',
        failed: 'Failed',
        stopped: 'Stopped',
    }

    let ownRuns = $derived(
        runs
            .filter((run) => run.toolCallId === message.toolUse.id)
            .map((run) => settleSubagentRun(run, !isStreaming)),
    )
    let taskCount = $derived.by(() => {
        const tasks = (message.toolUse.input as { tasks?: unknown } | null)?.tasks
        return Array.isArray(tasks) ? tasks.length : null
    })
    // The call itself was refused (bad input, or the per-message limit).
    let refused = $derived(isToolCallFailed(message) && ownRuns.length === 0)
    let isRunning = $derived(isStreaming && ownRuns.some((run) => run.status === 'running'))

    let open = $state(true)
    let openRuns = $state<Record<string, boolean>>({})

    let now = $state(Date.now())
    $effect(() => {
        if (!isRunning) return
        now = Date.now()
        const timer = setInterval(() => (now = Date.now()), 1000)
        return () => clearInterval(timer)
    })

    let meta = $derived(delegateMeta(ownRuns, now))
</script>

{#snippet statusIcon(status: SubagentStatus)}
    <span class="flex h-4 w-4 shrink-0 items-center justify-center" title={StatusNames[status]}>
        {#if status === 'running'}
            <LoaderCircle class="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
        {:else if status === 'waiting_for_approval'}
            <Pause class="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />
        {:else if status === 'completed'}
            <Check class="h-3.5 w-3.5 text-green-600 dark:text-green-400" />
        {:else if status === 'partial'}
            <Contrast class="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />
        {:else if status === 'failed'}
            <X class="text-destructive h-3.5 w-3.5" />
        {:else}
            <Square class="h-2.5 w-2.5 fill-current opacity-60" />
        {/if}
        <span class="sr-only">{StatusNames[status]}</span>
    </span>
{/snippet}

<div class="not-prose text-sm" data-testid="delegate-row">
    <button
        type="button"
        class={cn(
            'text-muted-foreground hover:text-foreground flex h-8 max-w-full cursor-pointer items-center gap-2',
            isRunning && 'tool-row-shimmer',
        )}
        aria-expanded={open}
        onclick={() => (open = !open)}>
        <GitFork class="h-4 w-4 shrink-0" />
        <span class="truncate">
            {refused ? "Couldn't start sub-agents" : delegateLabel(ownRuns, taskCount)}
        </span>
        {#if meta}
            <span class="shrink-0 text-xs">{meta}</span>
        {/if}
    </button>

    {#if open && refused}
        <p class="text-destructive pl-6 text-xs">{message.actionResult?.text}</p>
    {:else if open}
        <ul class="pl-6">
            {#each ownRuns as run (run.runId)}
                {@const expanded = openRuns[run.runId] ?? false}
                <li>
                    <button
                        type="button"
                        class="group/line hover:bg-muted/50 grid min-h-8 w-full cursor-pointer grid-cols-[1rem_minmax(0,1fr)_auto_0.75rem] items-center gap-x-2 rounded-md text-left sm:grid-cols-[1rem_auto_minmax(0,1fr)_auto_0.75rem]"
                        aria-expanded={expanded}
                        onclick={() => (openRuns[run.runId] = !expanded)}>
                        {@render statusIcon(run.status)}
                        <span class="text-foreground flex min-w-0 items-baseline gap-1.5">
                            <span class="truncate">{run.title}</span>
                            {#if run.modelName}
                                <span class="text-muted-foreground shrink-0 text-xs">
                                    {run.modelName}
                                </span>
                            {/if}
                        </span>
                        <span
                            class="text-muted-foreground col-start-2 row-start-2 truncate text-[13px] sm:col-start-auto sm:row-start-auto"
                            title={subagentLineText(run)}>
                            {subagentLineText(run)}
                        </span>
                        <span class="text-muted-foreground text-xs tabular-nums">
                            {formatClock(elapsedMs(run, now))}
                        </span>
                        <ChevronRight
                            class={cn(
                                'text-muted-foreground h-3 w-3 transition-transform',
                                expanded && 'rotate-90',
                            )} />
                    </button>

                    {#if expanded}
                        <div class="border-border mb-2 ml-[7px] border-l pl-5">
                            {#each run.steps as step (step.toolUse.id)}
                                {@const text =
                                    step.toolUse.name === MESSAGE_MAIN_AGENT_TOOL_NAME
                                        ? messageText(step)
                                        : null}
                                {#if text !== null}
                                    <AgentMessage
                                        label="To the main agent"
                                        {text}
                                        failed={isToolCallFailed(step)}
                                        error={step.actionResult?.text ?? null} />
                                {:else}
                                    <ToolMessage
                                        messages={[step]}
                                        isStreaming={isStreaming && run.status === 'running'}
                                        showOAuthCard={false} />
                                {/if}
                            {/each}
                            {#if run.status === 'failed' && run.error}
                                <div class="bg-muted/50 mt-1.5 rounded-lg px-3 py-2.5 text-[13px]">
                                    <div class="text-muted-foreground mb-0.5 text-xs font-medium">
                                        Error
                                    </div>
                                    {run.error}
                                </div>
                            {/if}
                            {#if run.report}
                                <div class="bg-muted/50 mt-1.5 rounded-lg px-3 py-2.5 text-[13px]">
                                    <div class="text-muted-foreground mb-0.5 text-xs font-medium">
                                        {run.status === 'completed' ? 'Report' : 'Partial report'}
                                    </div>
                                    <div class="prose prose-sm dark:prose-invert max-w-none">
                                        <MarkdownMessage content={run.report} />
                                    </div>
                                </div>
                            {/if}
                            {#if run.steps.length === 0 && !run.report && !run.error}
                                <p class="text-muted-foreground py-1 text-xs">No steps yet.</p>
                            {/if}
                        </div>
                    {/if}
                </li>
            {/each}
        </ul>
    {/if}
</div>
