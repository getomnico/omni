<script lang="ts">
    import { ConfirmDialog, Field, InlineAlert, SettingRow } from '$lib/components/app'
    import * as Dialog from '$lib/components/ui/dialog'
    import { Button } from '$lib/components/ui/button'
    import { Switch } from '$lib/components/ui/switch'
    import { Textarea } from '$lib/components/ui/textarea'
    import type { UserLoginSettingsRow } from '$lib/user-login'

    interface Props {
        connector: UserLoginSettingsRow
        onSaved: () => void
        onClose: () => void
    }

    let { connector, onSaved, onClose }: Props = $props()

    let enabled = $derived(connector.enabled)
    let servers = $derived(connector.servers.join('\n'))
    let saving = $state(false)
    let failure = $state<string | null>(null)
    let affectedUsers = $state(0)
    let confirming = $state(false)

    async function save(confirmedUsers: number) {
        const response = await fetch(`/api/user-logins/${connector.id}`, {
            method: 'PUT',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({
                enabled,
                servers: servers
                    .split('\n')
                    .map((line) => line.trim())
                    .filter((line) => line !== ''),
                confirmedUsers,
            }),
        })
        if (response.ok) {
            onSaved()
            return
        }
        const body: { message?: string; affectedUsers?: number } | null = await response
            .json()
            .catch(() => null)
        if (response.status === 409 && body?.affectedUsers) {
            affectedUsers = body.affectedUsers
            if (confirming) throw new Error('More users connected in the meantime.')
            confirming = true
            return
        }
        throw new Error(body?.message ?? "Omni couldn't save the settings. Try again.")
    }

    async function submit(event: SubmitEvent) {
        event.preventDefault()
        saving = true
        failure = null
        try {
            await save(0)
        } catch (err) {
            failure = err instanceof Error ? err.message : String(err)
        } finally {
            saving = false
        }
    }
</script>

<Dialog.Root open onOpenChange={(open) => !open && !saving && !confirming && onClose()}>
    <Dialog.Content class="sm:max-w-md">
        <form class="space-y-4" onsubmit={submit}>
            <Dialog.Header>
                <Dialog.Title>{connector.name}</Dialog.Title>
            </Dialog.Header>

            {#if failure}
                <InlineAlert tone="danger" title={failure} />
            {/if}

            <SettingRow label="Let users connect their own account" for="user-login-enabled">
                <Switch id="user-login-enabled" class="cursor-pointer" bind:checked={enabled} />
            </SettingRow>

            <Field label="Allowed servers" id="user-login-servers" help="One address on each line.">
                {#snippet children({ describedBy })}
                    <Textarea
                        id="user-login-servers"
                        rows={3}
                        placeholder={connector.serverPlaceholder}
                        aria-describedby={describedBy}
                        bind:value={servers} />
                {/snippet}
            </Field>

            <Dialog.Footer>
                <Button
                    type="button"
                    variant="outline"
                    class="cursor-pointer"
                    disabled={saving}
                    onclick={onClose}>
                    Cancel
                </Button>
                <Button type="submit" class="cursor-pointer" loading={saving}>Save</Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<ConfirmDialog
    bind:open={confirming}
    title={affectedUsers === 1
        ? 'Remove the connection of 1 user?'
        : `Remove the connections of ${affectedUsers} users?`}
    description={`Omni deletes their ${connector.name} content. This can't be undone.`}
    confirmLabel="Remove connections"
    destructive
    onConfirm={() => save(affectedUsers)} />
