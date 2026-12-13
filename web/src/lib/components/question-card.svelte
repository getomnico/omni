<script lang="ts">
    import { Check, CornerDownRight, LoaderCircle } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { cn } from '$lib/utils'
    import type { Question, QuestionAnswer } from '$lib/types/question'

    type Props = {
        question: Question
        // Set when a sub-agent asked.
        asker?: string | null
        onAnswer: (answer: QuestionAnswer) => Promise<void> | void
        onSkip: () => Promise<void> | void
    }

    let { question, asker = null, onAnswer, onSkip }: Props = $props()

    let selected = $state<string[]>([])
    let text = $state('')
    let sending = $state<'answer' | 'skip' | null>(null)

    const canSubmit = $derived(selected.length > 0 || text.trim().length > 0)

    function toggle(label: string) {
        if (question.allowMultiple) {
            selected = selected.includes(label)
                ? selected.filter((item) => item !== label)
                : [...selected, label]
            return
        }
        selected = selected.includes(label) ? [] : [label]
        text = ''
    }

    function onTextInput() {
        if (!question.allowMultiple && text.length > 0) selected = []
    }

    async function run(kind: 'answer' | 'skip', action: () => Promise<void> | void) {
        if (sending) return
        sending = kind
        try {
            await action()
        } finally {
            sending = null
        }
    }

    function submit() {
        if (!canSubmit) return
        const answer: QuestionAnswer = { selected, text: text.trim() || undefined }
        return run('answer', () => onAnswer(answer))
    }
</script>

<div
    class="bg-card mt-3 overflow-hidden rounded-[10px] border shadow-xs"
    data-testid="question-card">
    <div class="px-3 pt-2.5 pb-2">
        <div class="text-muted-foreground mb-0.5 text-[12.5px] leading-[18px]">
            {#if asker}
                <CornerDownRight class="mr-0.5 inline size-3.5 align-[-2px]" />
                <span class="text-foreground">{asker}</span> asks
            {:else}
                Omni asks
            {/if}
        </div>
        <div class="text-sm leading-5 font-medium">{question.question}</div>
    </div>

    <div class="space-y-1 px-2 pb-2" role={question.allowMultiple ? 'group' : 'radiogroup'}>
        {#each question.options as option (option.label)}
            {@const active = selected.includes(option.label)}
            <button
                type="button"
                role={question.allowMultiple ? 'checkbox' : 'radio'}
                aria-checked={active}
                class={cn(
                    'flex w-full cursor-pointer items-start gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors',
                    active
                        ? 'border-foreground/40 bg-muted'
                        : 'hover:bg-muted/60 border-transparent',
                )}
                disabled={sending !== null}
                onclick={() => toggle(option.label)}>
                <span
                    class={cn(
                        'mt-[3px] flex size-3.5 shrink-0 items-center justify-center border',
                        question.allowMultiple ? 'rounded-[4px]' : 'rounded-full',
                        active
                            ? 'bg-foreground border-foreground text-background'
                            : 'border-muted-foreground/50',
                    )}>
                    {#if active}<Check class="size-2.5" strokeWidth={3} />{/if}
                </span>
                <span class="min-w-0 flex-1">
                    <span class="block text-[13.5px] leading-5 font-medium">{option.label}</span>
                    {#if option.description}
                        <span class="text-muted-foreground block text-[12.5px] leading-[18px]"
                            >{option.description}</span>
                    {/if}
                </span>
            </button>
        {/each}
    </div>

    <div class="flex items-center gap-2 border-t px-2 py-2">
        <Input
            bind:value={text}
            oninput={onTextInput}
            placeholder="Or type your own answer"
            class="h-8 flex-1 text-[13px]"
            disabled={sending !== null}
            onkeydown={(event) => {
                if (event.key === 'Enter' && !event.isComposing) {
                    event.preventDefault()
                    submit()
                }
            }} />
        <Button
            size="sm"
            variant="outline"
            class="bg-card h-8 cursor-pointer px-2.5 text-[12.5px]"
            disabled={sending !== null}
            onclick={() => run('skip', onSkip)}>
            {#if sending === 'skip'}<LoaderCircle class="size-3 animate-spin" />{/if}
            Skip
        </Button>
        <Button
            size="sm"
            class="h-8 cursor-pointer px-2.5 text-[12.5px]"
            disabled={sending !== null || !canSubmit}
            onclick={submit}>
            {#if sending === 'answer'}<LoaderCircle class="size-3 animate-spin" />{/if}
            Send
        </Button>
    </div>
</div>
