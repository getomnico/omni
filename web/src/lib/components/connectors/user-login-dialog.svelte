<script lang="ts">
    import { Field, InlineAlert } from '$lib/components/app'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as Select from '$lib/components/ui/select'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { changeLoginLabel, type UserLoginForm } from '$lib/user-login'

    interface Props {
        form: UserLoginForm
        /** The connection whose password changes, or null for a new connection. */
        sourceId: string | null
        onDone: () => void
        onClose: () => void
    }

    let { form, sourceId, onDone, onClose }: Props = $props()

    let server = $derived(form.servers[0])
    let values = $state<Record<string, string>>({})
    let saving = $state(false)
    let failure = $state<string | null>(null)

    const fields = $derived(sourceId ? form.fields.filter((field) => field.secret) : form.fields)

    async function submit(event: SubmitEvent) {
        event.preventDefault()
        saving = true
        failure = null
        try {
            const login = Object.fromEntries(
                fields.map((field) => [field.key, values[field.key] ?? '']),
            )
            const response = sourceId
                ? await fetch(`/api/sources/${sourceId}/login`, {
                      method: 'PUT',
                      headers: { 'content-type': 'application/json' },
                      body: JSON.stringify({ login }),
                  })
                : await fetch(`/api/user-logins/${form.connectorId}`, {
                      method: 'POST',
                      headers: { 'content-type': 'application/json' },
                      body: JSON.stringify({ server, login }),
                  })
            if (!response.ok) {
                const body: { message?: string } | null = await response.json().catch(() => null)
                failure = body?.message ?? 'Omni could not connect. Try again.'
                return
            }
            onDone()
        } catch {
            failure = 'Omni could not connect. Try again.'
        } finally {
            saving = false
        }
    }
</script>

<Dialog.Root open onOpenChange={(open) => !open && !saving && onClose()}>
    <Dialog.Content class="sm:max-w-md">
        <form class="space-y-4" onsubmit={submit}>
            <Dialog.Header>
                <Dialog.Title>
                    {sourceId ? changeLoginLabel(form.fields) : `Connect ${form.name}`}
                </Dialog.Title>
                <Dialog.Description>
                    {sourceId
                        ? `Omni uses it to sign in to ${form.name}.`
                        : 'Only you can find this content in Omni.'}
                </Dialog.Description>
            </Dialog.Header>

            {#if failure}
                <InlineAlert tone="danger" title={failure} />
            {/if}

            {#if !sourceId && form.servers.length > 1}
                <Field label="Server" id="user-login-server">
                    <Select.Root type="single" bind:value={server}>
                        <Select.Trigger id="user-login-server" class="w-full cursor-pointer">
                            {server}
                        </Select.Trigger>
                        <Select.Content>
                            {#each form.servers as option (option)}
                                <Select.Item class="cursor-pointer" value={option}>
                                    {option}
                                </Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </Field>
            {/if}

            {#each fields as field (field.key)}
                <Field
                    label={field.label}
                    id={`user-login-${field.key}`}
                    help={field.help ?? undefined}>
                    {#snippet children({ describedBy })}
                        <Input
                            id={`user-login-${field.key}`}
                            type={field.secret ? 'password' : 'text'}
                            autocomplete="off"
                            required
                            aria-describedby={describedBy}
                            bind:value={values[field.key]} />
                    {/snippet}
                </Field>
            {/each}

            {#if form.docsUrl}
                <a
                    href={form.docsUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    class="text-muted-foreground hover:text-foreground text-sm underline underline-offset-4">
                    {form.name} setup guide
                </a>
            {/if}

            <Dialog.Footer>
                <Button
                    type="button"
                    variant="outline"
                    class="cursor-pointer"
                    disabled={saving}
                    onclick={onClose}>
                    Cancel
                </Button>
                <Button type="submit" class="cursor-pointer" loading={saving}>
                    {sourceId ? 'Save' : 'Connect'}
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>
