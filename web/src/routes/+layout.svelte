<script lang="ts">
    import '../app.css'
    import { Toaster } from '$lib/components/ui/sonner'
    import { registerServiceWorker } from '$lib/pwa/service-worker-client'
    import { onDesktopNotificationClick } from '$lib/notifications/notifier'
    import { goto } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { onMount } from 'svelte'

    let { children } = $props()

    onMount(() => {
        void registerServiceWorker()
        // Here, so a click also works from pages outside the chat layout, such as settings.
        return onDesktopNotificationClick(
            (chatId) => void goto(resolve('/(app)/chat/[chatId]', { chatId })),
        )
    })
</script>

<Toaster />
{@render children()}
