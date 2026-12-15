<script lang="ts">
    import { Check, Copy } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import { cn, copyTextToClipboard } from '$lib/utils'

    interface Props {
        value: string
        id?: string
        label: string
        class?: string
    }

    let { value, id, label, class: className }: Props = $props()

    let copied = $state(false)

    async function copy() {
        await copyTextToClipboard(value)
        copied = true
        setTimeout(() => (copied = false), 1500)
    }
</script>

<div data-slot="copy-field" class={cn('flex items-center gap-1', className)}>
    <Input {id} {value} readonly aria-label={label} class="truncate font-mono" title={value} />
    <Tooltip.Provider>
        <Tooltip.Root>
            <Tooltip.Trigger>
                {#snippet child({ props })}
                    <Button
                        {...props}
                        variant="ghost"
                        size="icon-sm"
                        aria-label={copied ? 'Copied' : `Copy ${label}`}
                        onclick={copy}>
                        {#if copied}
                            <Check />
                        {:else}
                            <Copy />
                        {/if}
                    </Button>
                {/snippet}
            </Tooltip.Trigger>
            <Tooltip.Content>{copied ? 'Copied' : 'Copy'}</Tooltip.Content>
        </Tooltip.Root>
    </Tooltip.Provider>
</div>
