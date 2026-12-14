<script lang="ts">
    import * as AlertDialog from '$lib/components/ui/alert-dialog/index.js'
    import { buttonVariants } from '$lib/components/ui/button/index.js'
    import { confirmState, settleConfirm } from './confirm.svelte'

    const pending = $derived(confirmState.pending)
</script>

<AlertDialog.Root
    open={pending !== null}
    onOpenChange={(open) => {
        if (!open) settleConfirm(false)
    }}>
    <AlertDialog.Content>
        <AlertDialog.Header>
            <AlertDialog.Title>{pending?.title}</AlertDialog.Title>
            {#if pending?.message}
                <AlertDialog.Description>{pending.message}</AlertDialog.Description>
            {/if}
        </AlertDialog.Header>
        <AlertDialog.Footer>
            <AlertDialog.Cancel class="cursor-pointer">Cancel</AlertDialog.Cancel>
            <AlertDialog.Action
                class={pending?.destructive
                    ? buttonVariants({ variant: 'destructive' }) + ' cursor-pointer'
                    : 'cursor-pointer'}
                onclick={() => settleConfirm(true)}>
                {pending?.confirmLabel ?? 'OK'}
            </AlertDialog.Action>
        </AlertDialog.Footer>
    </AlertDialog.Content>
</AlertDialog.Root>
