<script lang="ts">
    import * as Sidebar from '$lib/components/ui/sidebar'
    import SidebarNavigationClose from '$lib/components/sidebar-navigation-close.svelte'
    import SidebarUserMenu from '$lib/components/sidebar-user-menu.svelte'
    import Button from '$lib/components/ui/button/button.svelte'
    import { extensions } from '$lib/extensions/registry'
    import {
        buildAdminNav,
        isWithin,
        toAdminMenu,
        type AdminNavEntry,
    } from '$lib/extensions/admin-nav'
    import type { AdminNavItem } from '$lib/extensions/types'
    import { cn } from '$lib/utils'
    import { page } from '$app/state'
    import {
        ArrowLeft,
        Bot,
        Brain,
        Cable,
        ChartColumn,
        Cpu,
        FileText,
        Laptop,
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
            label: 'Integrations',
            icon: Plug,
        },
        ...(memoryEnabled
            ? [{ id: 'my-memories', href: '/settings/memory', label: 'Memories', icon: Brain }]
            : []),
        { id: 'my-usage', href: '/settings/usage', label: 'My Usage', icon: ChartColumn },
        {
            id: 'desktop-devices',
            href: '/settings/devices',
            label: 'Desktop devices',
            icon: Laptop,
        },
    ])

    const coreAdminNavItems = $derived<AdminNavItem[]>([
        {
            id: 'user-management',
            href: '/admin/settings/user-management',
            label: 'Users',
            tabLabel: 'Members',
            icon: Users,
        },
        {
            id: 'integrations',
            href: '/admin/settings/integrations',
            label: 'Sources',
            tabLabel: 'Sources',
            icon: Cable,
        },
        {
            id: 'oauth-apps',
            href: '/admin/settings/integrations?tab=oauth',
            label: 'OAuth Apps',
            icon: Cable,
            parent: 'integrations',
        },
        {
            id: 'mcp-sources',
            href: '/admin/settings/integrations?tab=mcp',
            label: 'MCP',
            icon: Cable,
            parent: 'integrations',
        },
        {
            id: 'llm',
            href: '/admin/settings/llm',
            label: 'AI Providers',
            tabLabel: 'Models',
            icon: Cpu,
        },
        {
            id: 'embeddings',
            href: '/admin/settings/embeddings',
            label: 'Embeddings',
            icon: Cpu,
            parent: 'llm',
        },
        {
            id: 'web-search',
            href: '/admin/settings/web-search',
            label: 'Web search',
            icon: Cpu,
            parent: 'llm',
        },
        {
            id: 'authentication',
            href: '/admin/settings/authentication',
            label: 'Authentication',
            icon: Shield,
        },
        { id: 'email', href: '/admin/settings/email', label: 'Email', icon: Mail },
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

    const adminMenu = $derived(toAdminMenu(buildAdminNav(coreAdminNavItems, extensions)))

    const sections = $derived([
        { label: 'Personal', entries: toAdminMenu(personalNavItems) },
        ...(isAdmin ? [{ label: 'Admin', entries: adminMenu }] : []),
    ])

    const isActive = (entry: AdminNavEntry) =>
        [entry.item, ...entry.tabs].some((item) => isWithin(page.url.pathname, item))

    const tabParam = (tab: AdminNavItem) => new URL(tab.href, page.url).searchParams.get('tab')

    // Query-string tabs only show on their parent page itself, not on its sub-pages.
    const activeTabs = $derived.by(() => {
        const tabs = sections.flatMap((section) => section.entries).find(isActive)?.tabs ?? []
        const hasQueryTabs = tabs.some((tab) => tabParam(tab))
        return hasQueryTabs && page.url.pathname !== tabs[0].href ? [] : tabs
    })

    const isCurrentTab = (tab: AdminNavItem) => {
        const wanted = tabParam(tab)
        if (wanted) return page.url.searchParams.get('tab') === wanted
        const ownsQueryTabs = activeTabs.some((t) => tabParam(t))
        return ownsQueryTabs ? !page.url.searchParams.get('tab') : isWithin(page.url.pathname, tab)
    }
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
                    {#if sections.length > 1}
                        <Sidebar.GroupLabel>{section.label}</Sidebar.GroupLabel>
                    {/if}
                    <Sidebar.GroupContent>
                        <Sidebar.Menu>
                            {#each section.entries as entry (entry.item.id)}
                                <Sidebar.MenuItem>
                                    <Sidebar.MenuButton
                                        class={cn(
                                            isActive(entry) &&
                                                'bg-sidebar-accent text-sidebar-accent-foreground',
                                        )}>
                                        {#snippet child({ props })}
                                            <a href={entry.item.href} {...props}>
                                                <entry.item.icon class="h-4 w-4" />
                                                <span>{entry.item.label}</span>
                                            </a>
                                        {/snippet}
                                    </Sidebar.MenuButton>
                                </Sidebar.MenuItem>
                            {/each}
                        </Sidebar.Menu>
                    </Sidebar.GroupContent>
                </Sidebar.Group>
            {/each}
        </Sidebar.Content>
        <Sidebar.Footer>
            <SidebarUserMenu {email} {isAdmin} />
        </Sidebar.Footer>
    </Sidebar.Root>

    <!-- Main content area -->
    <div class="flex max-h-[100svh] min-h-screen w-full min-w-0 flex-col">
        <header
            class="bg-background sticky top-0 z-50 flex h-14 items-center border-b px-4 md:hidden">
            <Sidebar.Trigger class="size-11 cursor-pointer" />
            <span class="ml-2 text-sm font-medium">{title}</span>
        </header>
        <main class="flex min-h-0 min-w-0 flex-1 flex-col">
            {#if activeTabs.length}
                <nav class="flex shrink-0 gap-6 overflow-x-auto border-b px-6 pt-3">
                    {#each activeTabs as tab (tab.id)}
                        {@const current = isCurrentTab(tab)}
                        <a
                            href={tab.href}
                            aria-current={current ? 'page' : undefined}
                            class={cn(
                                '-mb-px border-b-2 pb-2 text-sm font-medium whitespace-nowrap',
                                current
                                    ? 'border-foreground text-foreground'
                                    : 'text-muted-foreground hover:text-foreground border-transparent',
                            )}>
                            {tab.tabLabel ?? tab.label}
                        </a>
                    {/each}
                </nav>
            {/if}
            <div class="min-h-0 flex-1 overflow-y-auto">
                {@render children()}
            </div>
        </main>
    </div>
</Sidebar.Provider>
