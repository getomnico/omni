<script lang="ts">
    import { beforeNavigate, goto } from '$app/navigation'
    import ConfirmDialog from './confirm-dialog.svelte'

    interface Props {
        dirty: boolean
        /** Set while a save is redirecting away, so the guard lets it through. */
        bypass?: boolean
    }

    let { dirty, bypass = false }: Props = $props()

    let open = $state(false)
    let pendingUrl = $state<URL | null>(null)
    let leaving = false

    const guarding = $derived(dirty && !bypass)

    $effect(() => {
        if (!guarding) return
        const onBeforeUnload = (event: BeforeUnloadEvent) => {
            event.preventDefault()
        }
        window.addEventListener('beforeunload', onBeforeUnload)
        return () => window.removeEventListener('beforeunload', onBeforeUnload)
    })

    beforeNavigate((navigation) => {
        if (!guarding || leaving || !navigation.to) return
        // Unloads (reload, closing the tab, external links) get the browser's own prompt
        // from the beforeunload listener; a dialog can't hold them.
        if (navigation.willUnload) return
        navigation.cancel()
        pendingUrl = navigation.to.url
        open = true
    })

    async function leave() {
        if (!pendingUrl) return
        leaving = true
        try {
            // eslint-disable-next-line svelte/no-navigation-without-resolve -- the URL SvelteKit was already navigating to
            await goto(pendingUrl)
        } finally {
            leaving = false
        }
    }
</script>

<ConfirmDialog
    bind:open
    title="Leave without saving?"
    description="Your changes on this page haven't been saved. If you leave, they'll be lost."
    confirmLabel="Leave page"
    destructive
    onConfirm={leave}
    onCancel={() => (pendingUrl = null)} />
