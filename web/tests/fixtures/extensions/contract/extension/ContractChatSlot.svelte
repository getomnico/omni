<script lang="ts">
    import type { ChatFeedbackType, ChatSlotProps } from '$lib/extensions/types'
    import { isContractChatData } from './chat-data'

    let {
        chatId,
        assistantMessageIds,
        lastAssistantMessageId,
        isBusy,
        extensionData,
        submitFeedback,
    }: ChatSlotProps = $props()

    let chatData = $derived(isContractChatData(extensionData) ? extensionData : null)
    let saved: boolean | null = $state(null)

    async function vote(type: ChatFeedbackType) {
        if (lastAssistantMessageId === null) return
        saved = await submitFeedback(lastAssistantMessageId, type)
    }
</script>

<div data-chat-id={chatId.trim()} class="text-muted-foreground text-xs">
    <span>{assistantMessageIds.length} responses</span>
    {#if chatData}
        <span>{chatData.messageCount.toFixed(0)} messages</span>
    {/if}
    <button
        class="cursor-pointer"
        disabled={isBusy || lastAssistantMessageId === null}
        onclick={() => vote('upvote')}>
        Upvote
    </button>
    {#if saved === false}
        <span>Vote not saved</span>
    {/if}
</div>
