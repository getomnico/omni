<script lang="ts">
    import {
        ArrowRight,
        Check,
        ChevronRight,
        CornerDownLeft,
        CornerDownRight,
        Minus,
        Pencil,
    } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'
    import type { Question, QuestionAnswer } from '$lib/types/question'

    type Props = {
        question: Question
        // Set when a sub-agent asked.
        asker?: string | null
        // 'skipped' has no answer; 'answered' shows what the user picked or typed.
        status: 'pending' | 'answered' | 'skipped'
        answer?: QuestionAnswer | null
        onAnswer?: (answer: QuestionAnswer) => Promise<void> | void
        onSkip?: () => Promise<void> | void
    }

    let { question, asker = null, status, answer = null, onAnswer, onSkip }: Props = $props()

    const pending = $derived(status === 'pending')

    let open = $state(status === 'pending')
    let selected = $state<string[]>([])
    let text = $state('')
    let sending = $state(false)
    let root = $state<HTMLElement | null>(null)

    const letter = (index: number) => String.fromCharCode(65 + index)
    const typed = $derived(text.trim())
    const count = $derived(selected.length + (typed ? 1 : 0))

    const answeredLabels = $derived(
        answer ? [...answer.selected, ...(answer.text ? [answer.text] : [])] : [],
    )
    const answeredIndex = $derived(
        answer && !question.allowMultiple && answer.selected.length === 1 && !answer.text
            ? question.options.findIndex((option) => option.label === answer.selected[0])
            : -1,
    )

    async function send(value: QuestionAnswer) {
        if (sending || !onAnswer) return
        sending = true
        try {
            await onAnswer(value)
        } finally {
            sending = false
        }
    }

    async function skip() {
        if (sending || !onSkip) return
        sending = true
        try {
            await onSkip()
        } finally {
            sending = false
        }
    }

    function choose(label: string) {
        if (!pending || sending) return
        if (question.allowMultiple) {
            selected = selected.includes(label)
                ? selected.filter((item) => item !== label)
                : [...selected, label]
            return
        }
        void send({ selected: [label] })
    }

    function submitMultiple() {
        if (count === 0) return
        void send({ selected, text: typed || undefined })
    }

    function onTextKeydown(event: KeyboardEvent) {
        if (event.key !== 'Enter' || event.isComposing) return
        event.preventDefault()
        if (question.allowMultiple) submitMultiple()
        else if (typed) void send({ selected: [], text: typed })
    }

    // A to D answer without the mouse, unless the user is typing somewhere.
    function onWindowKeydown(event: KeyboardEvent) {
        if (!pending || !open || event.metaKey || event.ctrlKey || event.altKey) return
        const target = event.target
        if (
            target instanceof HTMLElement &&
            (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))
        ) {
            return
        }
        const index = event.key.length === 1 ? event.key.toUpperCase().charCodeAt(0) - 65 : -1
        if (index >= 0 && index < question.options.length) {
            event.preventDefault()
            choose(question.options[index].label)
        }
    }

    const rowClass =
        'flex min-h-11 w-full items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-left transition-colors'
    const badgeClass =
        'text-muted-foreground flex size-7 shrink-0 items-center justify-center rounded-lg border border-transparent text-[12.5px] font-medium transition-colors'
</script>

<svelte:window onkeydown={onWindowKeydown} />

<div
    bind:this={root}
    class="not-prose mt-3 flex w-full max-w-[570px] flex-col items-start gap-2 text-sm"
    data-testid={pending ? 'question-card' : 'question-answer'}>
    <button
        type="button"
        class="text-muted-foreground ml-1.5 inline-flex h-6 cursor-pointer items-center gap-1.5"
        aria-expanded={open}
        onclick={() => (open = !open)}>
        <span
            class={cn(
                'flex size-3.5 items-center justify-center rounded-full',
                pending && 'border-muted-foreground/50 border-[1.5px]',
            )}>
            {#if pending}
                <span class="bg-muted-foreground/80 size-1.5 animate-pulse rounded-full"></span>
            {:else}
                <Check class="size-3" strokeWidth={3} />
            {/if}
        </span>
        <span
            class={cn(
                'text-[12px] leading-4 font-medium',
                pending && 'bg-secondary text-foreground/75 rounded-full px-2.5 py-[3px]',
            )}>
            {#if asker}
                <CornerDownRight class="mr-0.5 inline size-3 align-[-2px]" />{asker}
                {pending ? 'is asking' : 'asked'}
            {:else}
                {pending ? 'Asking a question' : 'Asked a question'}
            {/if}
        </span>
        <ChevronRight class={cn('-ml-0.5 size-3 transition-transform', open && 'rotate-90')} />
    </button>

    {#if open}
        <div
            class={cn(
                'bg-card border-border/80 w-full rounded-2xl border p-1.5',
                pending &&
                    'shadow-[0_1px_2px_rgb(15_23_42/0.04),0_8px_24px_-12px_rgb(15_23_42/0.10)] dark:shadow-[0_1px_2px_rgb(0_0_0/0.18),0_10px_26px_-12px_rgb(0_0_0/0.38)]',
            )}>
            <div class="flex items-start gap-3 py-2 pr-1.5 pl-2.5">
                <span class="min-w-0 flex-1 text-[14.5px] leading-[22px] font-medium"
                    >{question.question}</span>
                {#if pending}
                    <Button
                        variant="ghost"
                        size="sm"
                        class="text-muted-foreground h-[26px] cursor-pointer px-2 text-[12.5px]"
                        disabled={sending}
                        onclick={skip}>Skip</Button>
                {/if}
            </div>

            <div
                class="grid gap-0.5"
                role={question.allowMultiple ? 'group' : 'radiogroup'}
                aria-label={question.question}>
                {#each question.options as option, index (option.label)}
                    {@const checked = pending
                        ? selected.includes(option.label)
                        : answeredLabels.includes(option.label)}
                    <button
                        type="button"
                        role={question.allowMultiple ? 'checkbox' : 'radio'}
                        aria-checked={checked}
                        disabled={!pending || sending}
                        class={cn(
                            rowClass,
                            option.description && 'items-start',
                            pending && 'group hover:bg-foreground/[0.045] cursor-pointer',
                            checked && 'bg-foreground/[0.035]',
                            !pending && !checked && 'opacity-55',
                        )}
                        onclick={() => choose(option.label)}>
                        <span
                            class={cn(
                                badgeClass,
                                'bg-foreground/[0.055]',
                                pending && 'group-hover:bg-foreground/10',
                                checked &&
                                    'bg-foreground/10 border-foreground/15 text-foreground/80',
                            )}>
                            {#if checked && (question.allowMultiple || !pending)}
                                <Check class="size-3.5" strokeWidth={2.25} />
                            {:else}
                                {letter(index)}
                            {/if}
                        </span>
                        <span class="min-w-0 flex-1">
                            <span class="block text-sm leading-5">{option.label}</span>
                            {#if option.description}
                                <span
                                    class="text-muted-foreground block text-[12.5px] leading-[18px]"
                                    >{option.description}</span>
                            {/if}
                        </span>
                        {#if pending && !question.allowMultiple}
                            <ArrowRight
                                class={cn(
                                    'text-muted-foreground mr-1 size-[15px] shrink-0 opacity-50',
                                    option.description && 'mt-1.5',
                                )} />
                        {/if}
                    </button>
                {/each}

                {#if pending}
                    <label
                        class={cn(
                            rowClass,
                            'focus-within:bg-foreground/[0.045] hover:bg-foreground/[0.045] cursor-text',
                        )}>
                        <span
                            class={cn(
                                badgeClass,
                                'bg-foreground/[0.055]',
                                question.allowMultiple &&
                                    typed &&
                                    'bg-foreground/10 border-foreground/15 text-foreground/80',
                            )}>
                            <Pencil class="size-3.5" />
                        </span>
                        <input
                            bind:value={text}
                            type="text"
                            placeholder="Something else"
                            aria-label="Something else"
                            disabled={sending}
                            class="placeholder:text-muted-foreground h-7 min-w-0 flex-1 bg-transparent text-sm outline-none"
                            onkeydown={onTextKeydown} />
                        {#if typed && !question.allowMultiple}
                            <button
                                type="button"
                                class="text-muted-foreground hover:bg-foreground/10 hover:text-foreground flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg"
                                aria-label="Send answer"
                                onclick={() => send({ selected: [], text: typed })}>
                                <CornerDownLeft class="size-3.5" />
                            </button>
                        {/if}
                    </label>
                {:else if answer?.text}
                    <div class={cn(rowClass, 'bg-foreground/[0.035]')}>
                        <span
                            class={cn(
                                badgeClass,
                                'bg-foreground/10 border-foreground/15 text-foreground/80',
                            )}><Pencil class="size-3.5" /></span>
                        <span class="min-w-0 flex-1 text-sm leading-5 break-words"
                            >{answer.text}</span>
                    </div>
                {/if}
            </div>

            {#if pending && question.allowMultiple}
                <div
                    class="border-border/70 mt-1.5 flex items-center justify-between gap-2 border-t pt-2 pr-1 pl-2.5">
                    <span class="text-muted-foreground text-[12.5px]"
                        >{count > 0 ? `${count} selected` : 'Nothing selected yet'}</span>
                    <Button
                        size="sm"
                        class="h-[30px] cursor-pointer px-3 text-[13px]"
                        disabled={count === 0 || sending}
                        onclick={submitMultiple}>Send</Button>
                </div>
            {/if}
        </div>
    {:else if !pending}
        <div
            class="border-border/80 bg-card/60 flex w-full items-start gap-2.5 rounded-xl border py-[7px] pr-3 pl-2">
            <span
                class={cn(
                    badgeClass,
                    'bg-foreground/[0.055] mt-px size-6 rounded-[7px] text-[11.5px]',
                )}>
                {#if status === 'skipped'}
                    <Minus class="size-3" />
                {:else if answeredIndex >= 0}
                    {letter(answeredIndex)}
                {:else if answer?.selected.length === 0}
                    <Pencil class="size-3" />
                {:else}
                    <Check class="size-3" />
                {/if}
            </span>
            <span
                class="flex min-w-0 flex-1 flex-col gap-0 text-[13.5px] leading-5 sm:flex-row sm:items-baseline sm:gap-2">
                <span class="text-muted-foreground min-w-0 truncate">{question.question}</span>
                {#if status === 'skipped'}
                    <span class="text-muted-foreground italic">Skipped</span>
                {:else}
                    <span class="min-w-[30%] truncate font-medium"
                        >{answeredLabels.join(', ')}</span>
                {/if}
            </span>
        </div>
    {/if}
</div>
