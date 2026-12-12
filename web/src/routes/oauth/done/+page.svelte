<script lang="ts">
    import { onMount } from 'svelte'

    let { data } = $props()

    // Opened by the desktop app in the system browser rather than as a popup.
    let openedAsPopup = $state(true)

    onMount(() => {
        openedAsPopup = window.opener !== null
        try {
            const ch = new BroadcastChannel('omni-user-auth')
            ch.postMessage({
                type: 'omni:user-auth-result',
                ok: data.ok,
                sourceId: data.sourceId,
                approvalId: data.approvalId,
                message: data.message,
            })
            ch.close()
        } catch {}
        setTimeout(() => {
            try {
                window.close()
            } catch {}
        }, 1000)
    })
</script>

<main class="flex min-h-screen items-center justify-center p-8 text-center">
    <p class="text-muted-foreground text-sm">
        {data.ok ? 'Connected.' : (data.message ?? 'Connection failed.')}
        {openedAsPopup ? 'You can close this window.' : 'You can go back to Omni.'}
    </p>
</main>
