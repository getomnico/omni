<script lang="ts">
    import { deserialize } from '$app/forms'
    import { invalidateAll } from '$app/navigation'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Label } from '$lib/components/ui/label'
    import StepHeading from './step-heading.svelte'
    import type { InviteStepData } from '$lib/setup/core-steps'
    import type { SetupStepProps } from '$lib/setup/types'
    import { copyTextToClipboard } from '$lib/utils'
    import { Check, Copy, Loader2 } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'

    let { data }: SetupStepProps = $props()

    interface AddedPerson {
        email: string
        password: string
    }

    const step = $derived(data as InviteStepData)

    let email = $state('')
    let adding = $state(false)
    let error = $state<string | null>(null)
    let added = $state<AddedPerson[]>([])
    let copied = $state<string | null>(null)

    function parseAdded(value: unknown): AddedPerson | null {
        if (typeof value !== 'object' || value === null) return null
        if (!('email' in value) || !('password' in value)) return null
        const { email, password } = value
        return typeof email === 'string' && typeof password === 'string'
            ? { email, password }
            : null
    }

    function parseError(value: unknown): string {
        if (typeof value === 'object' && value !== null && 'error' in value) {
            if (typeof value.error === 'string') return value.error
        }
        return "Couldn't add this person."
    }

    async function addPerson(event: SubmitEvent) {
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
            const person = result.type === 'success' ? parseAdded(result.data) : null
            if (person) {
                added = [person, ...added]
                email = ''
                await invalidateAll()
            } else {
                error = result.type === 'failure' ? parseError(result.data) : parseError(null)
            }
        } finally {
            adding = false
        }
    }

    async function copy(key: string, text: string) {
        try {
            await copyTextToClipboard(text)
            copied = key
            setTimeout(() => {
                if (copied === key) copied = null
            }, 2000)
        } catch {
            toast.error("Couldn't copy to the clipboard")
        }
    }
</script>

{#snippet copyButton(key: string, text: string, label: string)}
    <Button
        type="button"
        variant="outline"
        size="sm"
        class="cursor-pointer"
        aria-label={label}
        onclick={() => copy(key, text)}>
        {#if copied === key}<Check class="size-4" />{:else}<Copy class="size-4" />{/if}
        {copied === key ? 'Copied' : 'Copy'}
    </Button>
{/snippet}

<StepHeading
    title="Invite your team"
    description="Add the people who will use Omni. Each one gets a temporary password, which they change the first time they sign in." />

<form class="mt-8 space-y-2" onsubmit={addPerson}>
    <Label for="invite-email">Email address</Label>
    <div class="flex gap-2">
        <Input
            id="invite-email"
            type="email"
            bind:value={email}
            placeholder="name@company.com"
            required
            class="max-w-sm" />
        <Button type="submit" disabled={adding || !email.trim()} class="cursor-pointer">
            {#if adding}<Loader2 class="size-4 animate-spin" />{/if}
            Add
        </Button>
    </div>
    {#if error}
        <p class="text-destructive text-sm">{error}</p>
    {/if}
</form>

{#if added.length > 0}
    <ul class="mt-6 divide-y border-y">
        {#each added as person (person.email)}
            <li class="flex items-center gap-4 py-3">
                <span class="min-w-0 flex-1">
                    <span class="block truncate font-medium">{person.email}</span>
                    <span class="text-muted-foreground block text-sm">
                        Temporary password: <code class="font-mono">{person.password}</code>
                    </span>
                </span>
                {@render copyButton(
                    person.email,
                    `Sign in to Omni at ${step.appUrl}\nEmail: ${person.email}\nTemporary password: ${person.password}`,
                    `Copy sign-in details for ${person.email}`,
                )}
            </li>
        {/each}
    </ul>
    <p class="text-muted-foreground mt-2 text-sm">
        Send each person their details. The password isn't shown again after you leave this page.
    </p>
{/if}

<div class="mt-8 space-y-2">
    <Label for="invite-link">Sign-in link</Label>
    <div class="flex gap-2">
        <Input id="invite-link" readonly value={step.appUrl} class="max-w-sm" />
        {@render copyButton('link', step.appUrl, 'Copy the sign-in link')}
    </div>
    <p class="text-muted-foreground text-sm">
        {step.userCount === 1
            ? 'You are the only person with an account so far.'
            : `${step.userCount} people have an account, including you.`}
        You can manage everyone in Settings under Users.
    </p>
</div>
