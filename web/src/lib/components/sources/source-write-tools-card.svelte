<script lang="ts">
    import { invalidateAll } from '$app/navigation'
    import * as Card from '$lib/components/ui/card'
    import { Label } from '$lib/components/ui/label'
    import { Switch } from '$lib/components/ui/switch'
    import { toast } from 'svelte-sonner'

    interface Props {
        sourceId: string
        allowWriteTools: boolean
    }

    let { sourceId, allowWriteTools }: Props = $props()
    let isSaving = $state(false)

    async function save(allowed: boolean) {
        isSaving = true
        try {
            const response = await fetch(`/api/sources/${sourceId}/write-tools`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ allowWriteTools: allowed }),
            })
            if (!response.ok) {
                const result = await response.json().catch(() => null)
                throw new Error(result?.message || 'Failed to update write tools')
            }
            toast.success(allowed ? 'Write tools allowed' : 'Write tools turned off')
            await invalidateAll()
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'Failed to update write tools')
            await invalidateAll()
        } finally {
            isSaving = false
        }
    }
</script>

<Card.Root>
    <Card.Content class="flex items-center justify-between gap-4">
        <div class="space-y-1">
            <Label for="allow-write-tools" class="text-base font-semibold">Allow write tools</Label>
            <p class="text-muted-foreground text-sm">
                Chat still asks each user to approve every write.
            </p>
        </div>
        <Switch
            id="allow-write-tools"
            class="cursor-pointer"
            checked={allowWriteTools}
            disabled={isSaving}
            onCheckedChange={save} />
    </Card.Content>
</Card.Root>
