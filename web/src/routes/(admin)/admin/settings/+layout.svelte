<script lang="ts">
    import type { Snippet } from 'svelte'
    import {
        Cable,
        Users,
        Shield,
        Cpu,
        ArrowUpRight,
        Bot,
        Mail,
        FileText,
        Brain,
        Globe,
    } from '@lucide/svelte'
    import SettingsShell from '$lib/components/settings-shell.svelte'
    import { extensions } from '$lib/extensions/registry'
    import { buildAdminNav } from '$lib/extensions/admin-nav'
    import type { AdminNavItem } from '$lib/extensions/types'
    import type { LayoutData } from './$types.js'

    interface Props {
        data: LayoutData
        children: Snippet
    }

    let { data, children }: Props = $props()

    const coreNavItems = $derived<AdminNavItem[]>([
        {
            id: 'integrations',
            href: '/admin/settings/integrations',
            label: 'Integrations',
            icon: Cable,
        },
        {
            id: 'user-management',
            href: '/admin/settings/user-management',
            label: 'User Management',
            icon: Users,
        },
        {
            id: 'authentication',
            href: '/admin/settings/authentication',
            label: 'Authentication',
            icon: Shield,
        },
        { id: 'llm', href: '/admin/settings/llm', label: 'LLM Providers', icon: Cpu },
        {
            id: 'embeddings',
            href: '/admin/settings/embeddings',
            label: 'Embedding Providers',
            icon: ArrowUpRight,
        },
        { id: 'email', href: '/admin/settings/email', label: 'Email', icon: Mail },
        {
            id: 'web-search',
            href: '/admin/settings/web-search',
            label: 'Web Providers',
            icon: Globe,
        },
        ...(data.doclingEnabled
            ? [
                  {
                      id: 'document-conversion',
                      href: '/admin/settings/document-conversion',
                      label: 'Document Conversion',
                      icon: FileText,
                  },
              ]
            : []),
        ...(data.memoryEnabled
            ? [{ id: 'memory', href: '/admin/settings/memory', label: 'Memory', icon: Brain }]
            : []),
        ...(data.agentsEnabled
            ? [{ id: 'agents', href: '/admin/settings/agents', label: 'Org Agents', icon: Bot }]
            : []),
    ])

    const navItems = $derived(buildAdminNav(coreNavItems, extensions))
</script>

<SettingsShell
    title="Admin Settings"
    {navItems}
    email={data.user.email}
    isAdmin={data.user.role === 'admin'}
    memoryEnabled={data.memoryEnabled}>
    {@render children()}
</SettingsShell>
