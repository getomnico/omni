<script lang="ts">
    import { deserialize } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { CopyField, Field, List, ListRow, Section } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import type { InviteStepData } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'
    import { copyTextToClipboard } from '$lib/utils'
    import { LoaderCircle } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'

    let { data, done }: SetupStepProps = $props()

    /** `password` is set only when no invite email went out. */
    interface AddedUser {
        email: string
        password: string | null
        inviteFailed: boolean
    }

    const step = $derived(data as InviteStepData)

    let email = $state('')
    let adding = $state(false)
    let error = $state<string | null>(null)
    let added = $state<AddedUser[]>([])

    function parseAdded(value: unknown): AddedUser | null {
        if (typeof value !== 'object' || value === null) return null
        if (!('email' in value) || typeof value.email !== 'string') return null
        if ('invited' in value && value.invited === true) {
            return { email: value.email, password: null, inviteFailed: false }
        }
        if (!('password' in value) || typeof value.password !== 'string') return null
        const inviteFailed = 'inviteFailed' in value && value.inviteFailed === true
        return { email: value.email, password: value.password, inviteFailed }
    }

    const hasPasswords = $derived(added.some((user) => user.password !== null))

    function parseError(value: unknown): string {
        if (typeof value === 'object' && value !== null && 'error' in value) {
            if (typeof value.error === 'string') return value.error
        }
        return "Couldn't add this user. Try again."
    }

    async function addUser(event: SubmitEvent) {
        event.preventDefault()
        adding = true
        error = null
        const body = new FormData()
        body.set('email', email.trim())
        body.set('role', 'user')
        try {
            const response = await fetch('/admin/settings/user-management?/createUser', {
                method: 'POST',
                body,
                headers: { 'x-sveltekit-action': 'true' },
            })
            const result = deserialize(await response.text())
            const user = result.type === 'success' ? parseAdded(result.data) : null
            if (user) {
                if (user.inviteFailed) {
                    toast.error(
                        "Couldn't send the invite email. Share the sign-in details instead.",
                    )
                }
                added = [user, ...added]
                email = ''
                await invalidateAll()
            } else {
                error = parseError(result.type === 'failure' ? result.data : null)
            }
        } finally {
            adding = false
        }
    }

    async function copyDetails(user: AddedUser, password: string) {
        try {
            await copyTextToClipboard(
                `Sign in to Omni at ${step.appUrl}\nEmail: ${user.email}\nTemporary password: ${password}`,
            )
            toast.success('Copied')
        } catch {
            toast.error("Couldn't copy to the clipboard")
        }
    }
</script>

<div class="space-y-10">
    <form onsubmit={addUser} novalidate>
        <Field
            label="Email"
            id="invite-email"
            help={step.emailEnabled
                ? 'We email each person a link to choose a password. The link expires in 7 days.'
                : 'Each person gets a temporary password, which they change when they first sign in.'}
            error={error ?? undefined}>
            {#snippet children({ describedBy, invalid })}
                <div class="flex max-w-md gap-2">
                    <Input
                        id="invite-email"
                        type="email"
                        bind:value={email}
                        placeholder="dana@company.com"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                    <!-- Once the step is done, the footer's button is the primary one. -->
                    <Button
                        type="submit"
                        variant={done ? 'outline' : 'default'}
                        disabled={adding || !email.trim()}
                        aria-busy={adding}>
                        {#if adding}<LoaderCircle class="size-4 animate-spin" />{/if}
                        Add user
                    </Button>
                </div>
            {/snippet}
        </Field>
    </form>

    {#if added.length > 0}
        <Section
            title="Added users"
            description={hasPasswords
                ? "Send each person their sign-in details. Passwords aren't shown again after you leave this page."
                : 'Each person has an email with a link to choose a password and sign in.'}>
            <List>
                {#each added as user (user.email)}
                    {@const password = user.password}
                    <ListRow title={user.email}>
                        {#snippet meta()}
                            {#if password}
                                Temporary password <span class="font-mono">{password}</span>
                            {:else}
                                Invite sent
                            {/if}
                        {/snippet}
                        {#snippet trailing()}
                            {#if password}
                                <Button
                                    variant="outline"
                                    size="sm"
                                    class="cursor-pointer"
                                    aria-label="Copy sign-in details for {user.email}"
                                    onclick={() => copyDetails(user, password)}>
                                    Copy details
                                </Button>
                            {/if}
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    {/if}

    <Section
        title="Omni address"
        description="Send this address to the people you add. You can manage users later in Settings, under Users.">
        <CopyField value={step.appUrl} label="Omni address" class="max-w-md" />
    </Section>
</div>
