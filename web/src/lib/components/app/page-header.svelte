<script lang="ts">
    import type { Snippet } from 'svelte'
    import { ArrowLeft } from '@lucide/svelte'
    import { cn } from '$lib/utils'
    import { onDestroy } from 'svelte'
    import SettingsTabs from './settings-tabs.svelte'
    import { useSettingsTabs } from './settings-tabs-context.svelte'

    interface Props {
        title: string
        titleHidden?: boolean
        description?: string | Snippet
        icon?: Snippet
        backHref?: string
        backLabel?: string
        status?: Snippet
        actions?: Snippet
        tabs?: Snippet
        class?: string
    }

    let {
        title,
        titleHidden = false,
        description,
        icon,
        backHref,
        backLabel,
        status,
        actions,
        tabs,
        class: className,
    }: Props = $props()

    const sectionTabs = useSettingsTabs()
    // Claimed during init, not in an effect, so server-rendered markup already has the tabs
    // under the title instead of in the shell's fallback strip.
    if (sectionTabs && !titleHidden && !tabs) {
        sectionTabs.claimed = true
        onDestroy(() => {
            sectionTabs.claimed = false
        })
    }
</script>

{#if titleHidden}
    <h1 class="sr-only">{title}</h1>
{:else}
    <header data-slot="page-header" class={cn('mb-6', className)}>
        {#if backHref}
            <!-- eslint-disable svelte/no-navigation-without-resolve -- callers pass resolved hrefs -->
            <a
                href={backHref}
                class="text-muted-foreground hover:text-foreground focus-visible:ring-ring focus-visible:ring-offset-background mb-3 inline-flex items-center gap-1.5 rounded-sm text-sm transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-offset-2">
                <ArrowLeft class="size-4" />
                {backLabel ?? 'Back'}
            </a>
            <!-- eslint-enable svelte/no-navigation-without-resolve -->
        {/if}
        <div class="flex min-h-9 items-center justify-between gap-4">
            <div class="flex min-w-0 items-center gap-3">
                {#if icon}
                    <span class="flex size-6 shrink-0 items-center justify-center">
                        {@render icon()}
                    </span>
                {/if}
                <h1 class="truncate text-2xl font-semibold tracking-tight" {title}>{title}</h1>
                {#if status}
                    {@render status()}
                {/if}
            </div>
            {#if actions}
                <div class="flex shrink-0 items-center gap-2">
                    {@render actions()}
                </div>
            {/if}
        </div>
        {#if description}
            <div class="text-muted-foreground mt-1 max-w-prose text-sm">
                {#if typeof description === 'string'}
                    {description}
                {:else}
                    {@render description()}
                {/if}
            </div>
        {/if}
        {#if tabs}
            <div class="mt-6">
                {@render tabs()}
            </div>
        {:else if sectionTabs && sectionTabs.tabs.length}
            <SettingsTabs tabs={sectionTabs.tabs} label="Section" class="mt-6" />
        {/if}
    </header>
{/if}
