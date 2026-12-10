<script lang="ts">
    import * as Sidebar from '$lib/components/ui/sidebar'
    import * as Collapsible from '$lib/components/ui/collapsible'
    import SidebarNavigationClose from '$lib/components/sidebar-navigation-close.svelte'
    import SidebarUserMenu from '$lib/components/sidebar-user-menu.svelte'
    import Button from '$lib/components/ui/button/button.svelte'
    import { extensions } from '$lib/extensions/registry'
    import { buildAdminNav } from '$lib/extensions/admin-nav'
    import type { AdminNavItem } from '$lib/extensions/types'
    import { cn } from '$lib/utils'
    import { page } from '$app/state'
    import {
        ArrowLeft,
        ArrowUpRight,
        Bot,
        Brain,
        Cable,
        ChartColumn,
        ChevronRight,
        Cpu,
        FileText,
        Globe,
        Mail,
        Plug,
        Shield,
        User,
        Users,
    } from '@lucide/svelte'
    import type { Snippet } from 'svelte'

    interface Props {
        title: string
        email: string
        isAdmin: boolean
        memoryEnabled: boolean
        doclingEnabled: boolean
        agentsEnabled: boolean
        children: Snippet
    }

    let { title, email, isAdmin, memoryEnabled, doclingEnabled, agentsEnabled, children }: Props =
        $props()

    const personalNavItems = $derived<AdminNavItem[]>([
        { id: 'profile', href: '/settings/profile', label: 'Profile', icon: User },
        {
            id: 'my-integrations',
            href: '/settings/integrations',
            label: 'My Integrations',
            icon: Plug,
        },
        { id: 'my-usage', href: '/settings/usage', label: 'My Usage', icon: ChartColumn },
        ...(memoryEnabled
            ? [{ id: 'my-memories', href: '/settings/memory', label: 'Memories', icon: Brain }]
            : []),
    ])

    const coreAdminNavItems = $derived<AdminNavItem[]>([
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
        ...(doclingEnabled
            ? [
                  {
                      id: 'document-conversion',
                      href: '/admin/settings/document-conversion',
                      label: 'Document Conversion',
                      icon: FileText,
                  },
              ]
            : []),
        ...(memoryEnabled
            ? [{ id: 'memory', href: '/admin/settings/memory', label: 'Memory', icon: Brain }]
            : []),
        ...(agentsEnabled
            ? [{ id: 'agents', href: '/admin/settings/agents', label: 'Org Agents', icon: Bot }]
            : []),
    ])

    const adminNavItems = $derived(
        buildAdminNav(
            coreAdminNavItems,
            extensions.filter((extension) => !extension.adminNavGroup),
        ),
    )

    const adminNavGroups = extensions.flatMap((extension) =>
        extension.adminNavGroup && extension.adminNav?.length
            ? [
                  {
                      id: extension.id,
                      ...extension.adminNavGroup,
                      items: buildAdminNav([], [extension]),
                  },
              ]
            : [],
    )

    const activeClass = 'bg-sidebar-accent text-sidebar-accent-foreground'
    const isActive = (item: AdminNavItem) => page.url.pathname === item.href

    const sections = $derived([
        { label: 'Personal', items: personalNavItems, groups: [] },
        ...(isAdmin ? [{ label: 'Admin', items: adminNavItems, groups: adminNavGroups }] : []),
    ])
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
            {#each sections as section (section.label)}
                <Sidebar.Group>
                    <Sidebar.GroupLabel>{section.label}</Sidebar.GroupLabel>
                    <Sidebar.GroupContent>
                        <Sidebar.Menu>
                            {#each section.items as item (item.id)}
                                <Sidebar.MenuItem>
                                    <Sidebar.MenuButton class={cn(isActive(item) && activeClass)}>
                                        {#snippet child({ props })}
                                            <a href={item.href} {...props}>
                                                <item.icon class="h-4 w-4" />
                                                <span>{item.label}</span>
                                            </a>
                                        {/snippet}
                                    </Sidebar.MenuButton>
                                </Sidebar.MenuItem>
                            {/each}
                            {#each section.groups as group (group.id)}
                                <Collapsible.Root
                                    open={group.items.some(isActive)}
                                    class="group/collapsible">
                                    <Sidebar.MenuItem>
                                        <Collapsible.Trigger>
                                            {#snippet child({ props })}
                                                <Sidebar.MenuButton
                                                    {...props}
                                                    class="cursor-pointer">
                                                    <group.icon class="h-4 w-4" />
                                                    <span>{group.label}</span>
                                                    <ChevronRight
                                                        class="ml-auto h-4 w-4 transition-transform group-data-[state=open]/collapsible:rotate-90" />
                                                </Sidebar.MenuButton>
                                            {/snippet}
                                        </Collapsible.Trigger>
                                        <Collapsible.Content>
                                            <Sidebar.MenuSub>
                                                {#each group.items as item (item.id)}
                                                    <Sidebar.MenuSubItem>
                                                        <Sidebar.MenuSubButton
                                                            href={item.href}
                                                            isActive={isActive(item)}>
                                                            <item.icon class="h-4 w-4" />
                                                            <span>{item.label}</span>
                                                        </Sidebar.MenuSubButton>
                                                    </Sidebar.MenuSubItem>
                                                {/each}
                                            </Sidebar.MenuSub>
                                        </Collapsible.Content>
                                    </Sidebar.MenuItem>
                                </Collapsible.Root>
                            {/each}
                        </Sidebar.Menu>
                    </Sidebar.GroupContent>
                </Sidebar.Group>
            {/each}
        </Sidebar.Content>
        <Sidebar.Footer>
            <SidebarUserMenu {email} {isAdmin} {memoryEnabled} />
        </Sidebar.Footer>
    </Sidebar.Root>

    <!-- Main content area -->
    <div class="flex max-h-[100svh] min-h-screen w-full min-w-0 flex-col">
        <header
            class="bg-background sticky top-0 z-50 flex h-14 items-center border-b px-4 md:hidden">
            <Sidebar.Trigger class="size-11 cursor-pointer" />
            <span class="ml-2 text-sm font-medium">{title}</span>
        </header>
        <main class="min-h-0 min-w-0 flex-1 overflow-y-auto">
            {@render children()}
        </main>
    </div>
</Sidebar.Provider>
