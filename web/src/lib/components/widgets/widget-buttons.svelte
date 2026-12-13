<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import { getWidgetHost } from '$lib/widgets/context'
    import type { ButtonsElement } from '$lib/widgets/schema'

    type Props = { element: ButtonsElement }
    let { element }: Props = $props()

    const host = getWidgetHost()
    let sending = $state(false)

    async function send(prompt: string) {
        if (!host || sending) return
        sending = true
        try {
            await host.sendMessage(prompt)
        } finally {
            sending = false
        }
    }
</script>

<div class="flex flex-wrap gap-2">
    {#each element.items as button, i (i)}
        <Button
            variant="outline"
            size="sm"
            class="h-auto min-h-8 cursor-pointer rounded-full py-1.5 whitespace-normal"
            disabled={!host || sending}
            onclick={() => send(button.prompt)}>
            {button.label}
        </Button>
    {/each}
</div>
