<script lang="ts">
    import { Input } from '$lib/components/ui/input'
    import { Textarea } from '$lib/components/ui/textarea'
    import { Button } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'
    import type { HTMLInputAttributes } from 'svelte/elements'
    import { tick } from 'svelte'

    interface Props {
        id: string
        name?: string
        value: string
        hasStoredValue: boolean
        multiline?: boolean
        disabled?: boolean
        placeholder?: string
        rows?: number
        inputClass?: string
        autocomplete?: HTMLInputAttributes['autocomplete']
        'aria-describedby'?: string
        'aria-invalid'?: boolean
        onValueChange?: () => void
        onReplacementStart?: () => void
        onReplacementCancel?: () => void
    }

    let {
        id,
        name,
        value = $bindable(''),
        hasStoredValue,
        multiline = false,
        disabled = false,
        placeholder = '',
        rows = 10,
        inputClass = '',
        autocomplete = 'new-password',
        'aria-describedby': describedBy,
        'aria-invalid': invalid,
        onValueChange,
        onReplacementStart,
        onReplacementCancel,
    }: Props = $props()

    let replacing = $state(!hasStoredValue)

    const maskedPlaceholder = '••••••••'

    async function startReplace() {
        replacing = true
        value = ''
        onReplacementStart?.()
        await tick()
        document.getElementById(id)?.focus()
    }

    function cancelReplace() {
        replacing = false
        value = ''
        onReplacementCancel?.()
    }

    function handleInput() {
        onValueChange?.()
    }
</script>

{#if hasStoredValue && !replacing}
    <div class="flex items-center gap-3">
        <Input
            {id}
            type="text"
            value={maskedPlaceholder}
            readonly
            aria-describedby={[`${id}-stored`, describedBy].filter(Boolean).join(' ')}
            class={cn('font-mono', inputClass)} />
        <span id="{id}-stored" class="sr-only">A value is saved and hidden.</span>
        <Button
            type="button"
            variant="link"
            onclick={startReplace}
            {disabled}
            class="shrink-0 cursor-pointer">
            Replace
        </Button>
    </div>
{:else if multiline}
    <div class="space-y-2">
        <Textarea
            {id}
            {name}
            bind:value
            {disabled}
            {placeholder}
            {rows}
            aria-describedby={describedBy}
            aria-invalid={invalid}
            oninput={handleInput}
            class={inputClass ||
                'max-h-64 overflow-y-auto font-mono text-sm break-all whitespace-pre-wrap'} />
        {#if hasStoredValue}
            <Button
                type="button"
                variant="ghost"
                size="sm"
                onclick={cancelReplace}
                {disabled}
                class="cursor-pointer">
                Cancel replacement
            </Button>
        {/if}
    </div>
{:else}
    <div class="flex items-center gap-2">
        <Input
            {id}
            {name}
            type="password"
            bind:value
            {disabled}
            {placeholder}
            {autocomplete}
            aria-describedby={describedBy}
            aria-invalid={invalid}
            oninput={handleInput}
            class={inputClass} />
        {#if hasStoredValue}
            <Button
                type="button"
                variant="ghost"
                size="sm"
                onclick={cancelReplace}
                {disabled}
                class="shrink-0 cursor-pointer">
                Cancel
            </Button>
        {/if}
    </div>
{/if}
