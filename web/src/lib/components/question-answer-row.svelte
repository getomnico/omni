<script lang="ts">
    import { MessageCircleQuestion } from '@lucide/svelte'
    import { cn } from '$lib/utils'
    import type { ToolMessageContent } from '$lib/types/message'
    import { parseQuestion, parseQuestionAnswerJson } from '$lib/types/question'

    type Props = {
        message: ToolMessageContent
    }

    let { message }: Props = $props()

    const question = $derived(parseQuestion(message.toolUse.input))
    const resultText = $derived(message.actionResult?.text ?? null)
    const answer = $derived(
        message.status === 'completed' && resultText ? parseQuestionAnswerJson(resultText) : null,
    )
    const skipped = $derived(message.status === 'failed')
</script>

<!-- While the question is pending, its card below the message is the only UI. -->
{#if question && (answer || skipped)}
    <div class="not-prose my-1.5 text-sm" data-testid="question-answer">
        <div class="text-muted-foreground flex h-6 items-center gap-2 text-xs">
            <MessageCircleQuestion class="h-3.5 w-3.5 shrink-0" />
            <span class="truncate">{question.question}</span>
        </div>
        <div
            class={cn(
                'bg-muted/50 ml-[22px] rounded-lg px-3 py-2 text-[13px] whitespace-pre-wrap',
                skipped && 'text-muted-foreground italic',
            )}>
            {#if answer}
                {[...answer.selected, ...(answer.text ? [answer.text] : [])].join(' · ')}
            {:else}
                Skipped
            {/if}
        </div>
    </div>
{/if}
