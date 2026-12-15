<script lang="ts">
    import { SettingRow } from '$lib/components/app'
    import { Switch } from '$lib/components/ui/switch'

    interface Props {
        /** Mirrors the server's `enabled` form field: true means syncing. */
        enabled: boolean
        description?: string
    }

    let {
        enabled = $bindable(),
        description = 'Keeps indexed data but stops checking for changes.',
    }: Props = $props()
</script>

<SettingRow label="Pause syncing" {description}>
    <Switch
        checked={!enabled}
        onCheckedChange={(paused) => (enabled = !paused)}
        aria-label="Pause syncing" />
    {#if enabled}
        <input type="hidden" name="enabled" value="on" />
    {/if}
</SettingRow>
