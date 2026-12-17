<script lang="ts">
    import * as AlertDialog from '$lib/components/ui/alert-dialog'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import InlineAlert from './inline-alert.svelte'

    interface Props {
        open: boolean
        /** A question naming the object: 'Delete source "Slack"?' */
        title: string
        /** The consequence, including whether it can be undone. */
        description: string
        /** Verb and noun, such as "Delete source". Never "OK" or "Confirm". */
        confirmLabel: string
        destructive?: boolean
        /** The user must type this exactly before the confirm button enables. */
        typeToConfirm?: string
        /** Runs when confirmed. Throw to keep the dialog open and show the error. */
        onConfirm: () => Promise<void> | void
        /** Says what failed, such as "Couldn't delete Slack". */
        errorTitle?: string
        onCancel?: () => void
    }

    let {
        open = $bindable(),
        title,
        description,
        confirmLabel,
        destructive = false,
        typeToConfirm,
        onConfirm,
        onCancel,
        errorTitle = "That didn't work",
    }: Props = $props()

    let typed = $state('')
    let running = $state(false)
    let error = $state<string | null>(null)
    let cancelButton = $state<HTMLButtonElement | null>(null)

    const confirmId = `confirm-${Math.random().toString(36).slice(2, 10)}`
    const canConfirm = $derived(!typeToConfirm || typed === typeToConfirm)

    $effect(() => {
        if (!open) {
            typed = ''
            error = null
            running = false
        }
    })

    async function runConfirm() {
        if (!canConfirm || running) return
        running = true
        error = null
        try {
            await onConfirm()
            open = false
        } catch (e) {
            error = e instanceof Error ? e.message : String(e)
        } finally {
            running = false
        }
    }

    function cancel() {
        open = false
        onCancel?.()
    }
</script>

<AlertDialog.Root bind:open>
    <AlertDialog.Content
        size="sm"
        onOpenAutoFocus={(event: Event) => {
            event.preventDefault()
            cancelButton?.focus()
        }}>
        <AlertDialog.Header>
            <AlertDialog.Title>{title}</AlertDialog.Title>
            <AlertDialog.Description>{description}</AlertDialog.Description>
        </AlertDialog.Header>
        {#if error}
            <InlineAlert tone="danger" title={errorTitle} description={error} />
        {/if}
        {#if typeToConfirm}
            <div class="flex flex-col gap-1.5">
                <label for={confirmId} class="text-sm font-medium">
                    Type "{typeToConfirm}" to confirm
                </label>
                <Input
                    id={confirmId}
                    bind:value={typed}
                    autocomplete="off"
                    onkeydown={(event: KeyboardEvent) => {
                        if (event.key === 'Enter') {
                            event.preventDefault()
                            void runConfirm()
                        }
                    }} />
            </div>
        {/if}
        <AlertDialog.Footer>
            <Button bind:ref={cancelButton} variant="outline" onclick={cancel} disabled={running}>
                Cancel
            </Button>
            <Button
                variant={destructive ? 'destructive' : 'default'}
                disabled={!canConfirm}
                loading={running}
                onclick={runConfirm}>
                {confirmLabel}
            </Button>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>
