<script lang="ts">
    import SettingsShell from '$lib/components/settings-shell.svelte'
    import { applyTheme } from '$lib/themes/engine'
    import { themeStore } from '$lib/themes/store.svelte'
    import type { Snippet } from 'svelte'
    import type { LayoutData } from './$types.js'

    interface Props {
        data: LayoutData
        children: Snippet
    }

    let { data, children }: Props = $props()

    $effect(() => {
        applyTheme(themeStore.current)
    })
</script>

<SettingsShell
    title="Settings"
    email={data.user.email}
    isAdmin={data.user.role === 'admin'}
    memoryEnabled={data.memoryEnabled}
    doclingEnabled={data.doclingEnabled}
    agentsEnabled={data.agentsEnabled}>
    {@render children()}
</SettingsShell>
