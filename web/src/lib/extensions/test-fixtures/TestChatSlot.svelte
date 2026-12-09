<script lang="ts">
    import type { ChatSlotProps } from '../types'

    let {
        chatId,
        assistantMessageIds,
        lastAssistantMessageId,
        isBusy,
        extensionData,
    }: ChatSlotProps = $props()
</script>

<p>
    {chatId}|{assistantMessageIds.join(',')}|{lastAssistantMessageId}|{isBusy}|{extensionData ??
        'none'}
</p>
