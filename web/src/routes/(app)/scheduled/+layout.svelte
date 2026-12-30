<script lang="ts">
    import { onMount, type Snippet } from 'svelte'
    import { invalidate } from '$app/navigation'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'

    let { children }: { children: Snippet } = $props()

    onMount(() => chatActivity.onScheduledTasksChanged(() => void invalidate('app:scheduled')))
</script>

{@render children()}
