<script lang="ts">
    import SettingsShell from '$lib/components/settings-shell.svelte'
    import type { Snippet } from 'svelte'
    import type { LayoutData } from './$types.js'

    interface Props {
        data: LayoutData
        children: Snippet
    }

    let { data, children }: Props = $props()
</script>

<SettingsShell
    title="Admin Settings"
    email={data.user.email}
    isAdmin={data.user.role === 'admin'}
    memoryEnabled={data.memoryEnabled}
    doclingEnabled={data.doclingEnabled}
    agentsEnabled={data.agentsEnabled}>
    {@render children()}
</SettingsShell>
