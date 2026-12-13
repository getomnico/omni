<script lang="ts">
    import type { ToolMessageContent } from '$lib/types/message'
    import { parseQuestion, parseQuestionAnswerJson } from '$lib/types/question'
    import QuestionCard from './question-card.svelte'

    type Props = {
        message: ToolMessageContent
    }

    let { message }: Props = $props()

    const question = $derived(parseQuestion(message.toolUse.input))
    const answer = $derived(
        message.status === 'completed' && message.actionResult
            ? parseQuestionAnswerJson(message.actionResult.text)
            : null,
    )
</script>

<!-- While the question is pending, the card below the message is the only UI. -->
{#if question && (answer || message.status === 'failed')}
    <QuestionCard {question} status={answer ? 'answered' : 'skipped'} {answer} />
{/if}
