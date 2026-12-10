<script lang="ts">
    import SettingsShell from '$lib/components/settings-shell.svelte'
    import type { AdminNavItem } from '$lib/extensions/types'
    import { applyTheme } from '$lib/themes/engine'
    import { themeStore } from '$lib/themes/store.svelte'
    import { Brain, ChartColumn, Plug, User } from '@lucide/svelte'
    import type { Snippet } from 'svelte'
    import type { LayoutData } from './$types.js'

    interface Props {
        data: LayoutData
        children: Snippet
    }

    let { data, children }: Props = $props()

    const navItems = $derived<AdminNavItem[]>([
        { id: 'profile', href: '/settings/profile', label: 'Profile', icon: User },
        {
            id: 'integrations',
            href: '/settings/integrations',
            label: 'My Integrations',
            icon: Plug,
        },
        { id: 'usage', href: '/settings/usage', label: 'Usage', icon: ChartColumn },
        ...(data.memoryEnabled
            ? [{ id: 'memory', href: '/settings/memory', label: 'Memories', icon: Brain }]
            : []),
    ])

    $effect(() => {
        applyTheme(themeStore.current)
    })
</script>

<SettingsShell
    title="Settings"
    {navItems}
    email={data.user.email}
    isAdmin={data.user.role === 'admin'}
    memoryEnabled={data.memoryEnabled}>
    {@render children()}
</SettingsShell>
