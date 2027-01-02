<script lang="ts">
    import '../app.css'
    import { Toaster } from '$lib/components/ui/sonner'
    import NavigationProgress from '$lib/components/app/navigation-progress.svelte'
    import { registerServiceWorker } from '$lib/pwa/service-worker-client'
    import { notifyRunFinished, onDesktopNotificationClick } from '$lib/notifications/notifier'
    import { afterNavigate, goto, replaceState } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { onMount, tick } from 'svelte'
    import { toast } from 'svelte-sonner'
    import { READ_ONLY_MESSAGE, READ_ONLY_NOTICE } from '$lib/utils/oauth-return'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'
    import type { LayoutProps } from './$types'

    let { data, children }: LayoutProps = $props()

    // Opened here rather than in the (app) layout, so runs are also heard about
    // from settings and admin pages.
    let signedIn = $derived(data.signedIn)
    $effect(() => {
        if (signedIn) return chatActivity.connect()
    })

    // The desktop app opens a new session when the window loads the login page. A client-side
    // navigation there, after the session expired, would show the login form instead.
    afterNavigate(({ to, type }) => {
        if (
            to?.url.pathname !== '/oauth/done' &&
            to?.url.searchParams.get('notice') === READ_ONLY_NOTICE
        ) {
            toast.info(READ_ONLY_MESSAGE)
            const url = new URL(to.url)
            url.searchParams.delete('notice')
            void tick().then(() => replaceState(url, {}))
        }
        if (type !== 'enter' && window.omniDesktop && to?.url.pathname === '/login') {
            window.location.reload()
        }
    })

    onMount(() => {
        void registerServiceWorker()
        const openChat = (chatId: string) => void goto(resolve('/(app)/chat/[chatId]', { chatId }))
        const stopNotifying = chatActivity.onRunFinished(
            (run) => void notifyRunFinished(run, openChat),
        )
        const stopListening = onDesktopNotificationClick(openChat)
        return () => {
            stopNotifying()
            stopListening()
        }
    })
</script>

<NavigationProgress />
<Toaster />
{@render children()}
