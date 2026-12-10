<script lang="ts">
    import * as Sidebar from '$lib/components/ui/sidebar'
    import SidebarNavigationClose from '$lib/components/sidebar-navigation-close.svelte'
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'
    import { page } from '$app/state'
    import {
        ArrowLeft,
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
        ChartColumn,
    } from '@lucide/svelte'
    import Button from '$lib/components/ui/button/button.svelte'
    import SidebarUserMenu from '$lib/components/sidebar-user-menu.svelte'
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
            id: 'usage',
            href: '/admin/settings/usage-summary',
            label: 'Usage',
            icon: ChartColumn,
        },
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

    // logout is handled inside SidebarUserMenu
</script>

<Sidebar.Provider>
    <SidebarNavigationClose />
    <Sidebar.Root variant="floating" collapsible="offcanvas" class="h-svh shrink-0 border-r">
        <Sidebar.Header class="flex justify-start">
            <Button
                variant="ghost"
                href="/"
                class="text-muted-foreground flex w-fit cursor-pointer justify-start text-sm">
                <ArrowLeft class="h-4 w-4" />
                Back
            </Button>
        </Sidebar.Header>
        <Sidebar.Content>
            <Sidebar.Group>
                <Sidebar.GroupLabel>Account</Sidebar.GroupLabel>
                <Sidebar.GroupContent>
                    <Sidebar.Menu>
                        {#each navItems as item (item.id)}
                            <Sidebar.MenuItem>
                                <Sidebar.MenuButton
                                    class={cn(
                                        page.url.pathname === item.href &&
                                            'bg-sidebar-accent text-sidebar-accent-foreground',
                                    )}>
                                    {#snippet child({ props })}
                                        <a href={item.href} {...props}>
                                            <item.icon class="h-4 w-4" />
                                            <span>{item.label}</span>
                                        </a>
                                    {/snippet}
                                </Sidebar.MenuButton>
                            </Sidebar.MenuItem>
                        {/each}
                    </Sidebar.Menu>
                </Sidebar.GroupContent>
            </Sidebar.Group>
        </Sidebar.Content>
        <Sidebar.Footer>
            <SidebarUserMenu
                email={data.user.email}
                isAdmin={data.user.role === 'admin'}
                memoryEnabled={data.memoryEnabled} />
        </Sidebar.Footer>
    </Sidebar.Root>

    <!-- Main content area -->
    <div class="flex max-h-[100svh] min-h-screen w-full min-w-0 flex-col">
        <header
            class="bg-background sticky top-0 z-50 flex h-14 items-center border-b px-4 md:hidden">
            <Sidebar.Trigger class="size-11 cursor-pointer" />
            <span class="ml-2 text-sm font-medium">Admin Settings</span>
        </header>
        <main class="min-h-0 min-w-0 flex-1 overflow-y-auto">
            {@render children()}
        </main>
    </div>
</Sidebar.Provider>
