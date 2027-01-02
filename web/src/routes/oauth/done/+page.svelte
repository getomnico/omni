<script lang="ts">
    import { onMount } from 'svelte'
    import {
        OAUTH_RETURN_KEY,
        READ_ONLY_MESSAGE,
        withReadOnlyNotice,
    } from '$lib/utils/oauth-return'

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
        const returnTo = sessionStorage.getItem(OAUTH_RETURN_KEY)
        if (!window.opener && returnTo) {
            sessionStorage.removeItem(OAUTH_RETURN_KEY)
            const target = new URL(returnTo)
            if (target.origin === window.location.origin) {
                window.location.replace(
                    data.readOnly
                        ? withReadOnlyNotice(target.pathname + target.search)
                        : target.href,
                )
                return
            }
        }
        if (data.readOnly) return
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
        {data.ok ? (data.readOnly ? READ_ONLY_MESSAGE : data.message) : ''}
        {openedAsPopup ? 'You can close this window.' : 'You can go back to Omni.'}
    </p>
</main>
