<script lang="ts">
    import { MessageCircle, Search } from '@lucide/svelte'
    import { cn } from '$lib/utils'
    import type { InputMode } from '$lib/components/user-input.svelte'

    interface Props {
        value: InputMode
        onChange: (mode: InputMode, options: { viaKeyboard: boolean }) => void
        class?: string
    }

    let { value, onChange, class: className = '' }: Props = $props()

    const OPTIONS = [
        { mode: 'chat', label: 'Chat', Icon: MessageCircle },
        { mode: 'search', label: 'Search', Icon: Search },
    ] as const

    let buttons: Record<InputMode, HTMLButtonElement | undefined> = $state({
        chat: undefined,
        search: undefined,
    })

    function handleKeydown(event: KeyboardEvent) {
        const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown']
        if (!keys.includes(event.key)) return
        event.preventDefault()
        const next: InputMode = value === 'chat' ? 'search' : 'chat'
        onChange(next, { viaKeyboard: true })
        buttons[next]?.focus()
    }
</script>

<div
    class={cn('flex items-center gap-1', className)}
    role="radiogroup"
    aria-label="Input mode"
    tabindex="-1"
    onkeydown={handleKeydown}>
    {#each OPTIONS as option (option.mode)}
        <button
            bind:this={buttons[option.mode]}
            type="button"
            role="radio"
            aria-checked={value === option.mode}
            tabindex={value === option.mode ? 0 : -1}
            class={cn(
                'focus-visible:ring-ring ease-standard inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-3 text-sm font-medium transition-colors duration-150 outline-none focus-visible:ring-2',
                value === option.mode
                    ? 'bg-accent text-foreground'
                    : 'text-muted-foreground hover:text-foreground',
            )}
            onmousedown={(event) => event.preventDefault()}
            onclick={(event) => onChange(option.mode, { viaKeyboard: event.detail === 0 })}>
            <option.Icon class="size-4" />
            {option.label}
        </button>
    {/each}
</div>
