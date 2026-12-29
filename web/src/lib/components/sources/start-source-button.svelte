<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import { toast } from 'svelte-sonner'

    let { sourceId }: { sourceId: string } = $props()

    let starting = $state(false)

    async function start() {
        starting = true
        try {
            const response = await fetch(`/api/sources/${sourceId}/start`, { method: 'POST' })
            if (!response.ok) throw new Error("Couldn't start syncing")
            // A reload, not invalidateAll: the source's settings form keeps its own copy
            // of the pause switch and would pause the source again on the next save.
            window.location.reload()
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "Couldn't start syncing")
        } finally {
            starting = false
        }
    }
</script>

<Button variant="outline" size="sm" loading={starting} onclick={start}>Start syncing</Button>
