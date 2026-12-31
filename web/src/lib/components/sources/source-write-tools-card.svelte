<script lang="ts">
    import { invalidateAll } from '$app/navigation'
    import { SettingRow, SettingRows } from '$lib/components/app'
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

<SettingRows>
    <SettingRow
        label="Allow write tools"
        description="Chat still asks each user to approve every write."
        for="allow-write-tools">
        <Switch
            id="allow-write-tools"
            checked={allowWriteTools}
            disabled={isSaving}
            onCheckedChange={save} />
    </SettingRow>
</SettingRows>
