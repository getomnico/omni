<script lang="ts" module>
    export interface SettingsTab {
        label: string
        href: string
        count?: number
        /** Overrides URL matching, for tabs whose URL does not identify them. */
        active?: boolean
        /** Set to 'off' when loading the tab's page has an effect. */
        preloadData?: 'off'
    }
</script>

<script lang="ts">
    import { page } from '$app/state'
    import { cn } from '$lib/utils'

    interface Props {
        tabs: SettingsTab[]
        label: string
        class?: string
    }

    let { tabs, label, class: className }: Props = $props()

    function isActive(tab: SettingsTab): boolean {
        if (tab.active !== undefined) return tab.active
        const target = new URL(tab.href, page.url)
        if (target.pathname !== page.url.pathname) return false
        for (const [key, value] of target.searchParams) {
            if (page.url.searchParams.get(key) !== value) return false
        }
        return true
    }
</script>

<nav aria-label={label} class={cn('border-border flex gap-6 border-b', className)}>
    {#each tabs as tab (tab.href)}
        {@const active = isActive(tab)}
        <!-- eslint-disable svelte/no-navigation-without-resolve -- callers pass resolved hrefs -->
        <a
            href={tab.href}
            data-sveltekit-preload-data={tab.preloadData}
            aria-current={active ? 'page' : undefined}
            class={cn(
                'focus-visible:ring-ring focus-visible:ring-offset-background -mb-px inline-flex h-10 items-center border-b-2 text-sm font-medium transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-offset-2',
                active
                    ? 'border-link text-foreground'
                    : 'text-muted-foreground hover:text-foreground border-transparent',
            )}>
            {tab.label}
            {#if tab.count !== undefined}
                <span class="text-faint-foreground ml-1.5 font-normal tabular-nums"
                    >{tab.count}</span>
            {/if}
        </a>
        <!-- eslint-enable svelte/no-navigation-without-resolve -->
    {/each}
</nav>
