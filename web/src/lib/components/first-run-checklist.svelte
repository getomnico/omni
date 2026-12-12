<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import { Check, X } from '@lucide/svelte'
    import { onMount } from 'svelte'

    interface Props {
        checklist: { modelProvider: boolean; connector: boolean; account: boolean }
    }

    let { checklist }: Props = $props()

    const DISMISSED_KEY = 'omni:setup-checklist-dismissed'

    let dismissed = $state(true)

    onMount(() => {
        dismissed = localStorage.getItem(DISMISSED_KEY) === 'true'
    })

    function dismiss() {
        localStorage.setItem(DISMISSED_KEY, 'true')
        dismissed = true
    }

    const items = $derived([
        {
            label: 'Add a model provider',
            hint: 'Pick the model that answers questions.',
            href: '/admin/settings/llm',
            done: checklist.modelProvider,
        },
        {
            label: 'Set up a connector',
            hint: 'Bring in your Drive, Slack, or other apps.',
            href: '/admin/settings/integrations',
            done: checklist.connector,
        },
        {
            label: 'Connect your account',
            hint: 'Add your own accounts so Omni can search them.',
            href: '/settings/integrations',
            done: checklist.account,
        },
    ])
</script>

{#if !dismissed}
    <div class="bg-card mt-8 w-full max-w-2xl rounded-lg border p-4">
        <div class="mb-3 flex items-start justify-between gap-4">
            <div>
                <h2 class="font-semibold">Finish setting up Omni</h2>
                <p class="text-muted-foreground text-sm">Three steps to get your first answers.</p>
            </div>
            <Button
                variant="ghost"
                size="icon"
                class="text-muted-foreground cursor-pointer"
                aria-label="Dismiss setup checklist"
                onclick={dismiss}>
                <X class="h-4 w-4" />
            </Button>
        </div>
        <ul class="space-y-1">
            {#each items as item (item.label)}
                <li>
                    <a
                        href={item.href}
                        class="hover:bg-muted flex items-center gap-3 rounded-md px-2 py-2">
                        <span
                            class={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border ${item.done ? 'border-green-600 bg-green-600 text-white' : ''}`}>
                            {#if item.done}<Check class="h-3 w-3" />{/if}
                        </span>
                        <span class="min-w-0">
                            <span
                                class={`block text-sm font-medium ${item.done ? 'text-muted-foreground line-through' : ''}`}
                                >{item.label}</span>
                            <span class="text-muted-foreground block text-xs">{item.hint}</span>
                        </span>
                    </a>
                </li>
            {/each}
        </ul>
    </div>
{/if}
