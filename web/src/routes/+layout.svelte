<script lang="ts">
    import '../app.css'
    import { Toaster } from '$lib/components/ui/sonner'
    import { registerServiceWorker } from '$lib/pwa/service-worker-client'
    import { onMount } from 'svelte'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'
    import type { LayoutProps } from './$types'

    let { data, children }: LayoutProps = $props()

    // Opened here rather than in the (app) layout, so runs are also heard about
    // from settings and admin pages.
    let signedIn = $derived(data.signedIn)
    $effect(() => {
        if (signedIn) return chatActivity.connect()
    })

    onMount(() => {
        void registerServiceWorker()
    })
</script>

<Toaster />
{@render children()}
