<script lang="ts">
    import { enhance } from '$app/forms'
    import { resolve } from '$app/paths'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import type { PageProps } from './$types'

    const { data, form }: PageProps = $props()

    let loading = $state(false)
</script>

<svelte:head>
    <title>Choose a password - Omni</title>
    <meta name="referrer" content="no-referrer" />
</svelte:head>

{#if data.invite}
    <AuthShell
        title="Welcome to Omni"
        description="Choose a password for {data.invite.email}. Use at least 8 characters.">
        {#snippet notice()}
            {#if form?.error}
                <InlineAlert tone="danger" title={form.error} />
            {/if}
        {/snippet}

        <form
            method="POST"
            class="space-y-4"
            use:enhance={() => {
                loading = true
                return async ({ result, update }) => {
                    if (result.type !== 'redirect') loading = false
                    await update()
                }
            }}>
            <input type="hidden" name="token" value={data.invite.token} />
            <!-- Lets password managers save the new password against the right account. -->
            <input
                type="email"
                name="username"
                autocomplete="username"
                value={data.invite.email}
                readonly
                hidden />
            <Field label="Password" id="password">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="password"
                        name="password"
                        type="password"
                        autocomplete="new-password"
                        class="h-10"
                        minlength={8}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Field label="Confirm password" id="confirmPassword">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="confirmPassword"
                        name="confirmPassword"
                        type="password"
                        autocomplete="new-password"
                        class="h-10"
                        minlength={8}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Button type="submit" size="lg" class="w-full cursor-pointer" disabled={loading}>
                {loading ? 'Saving...' : 'Set password'}
            </Button>
        </form>
    </AuthShell>
{:else}
    <AuthShell
        title="This invite link has expired"
        description="Invite links work once and expire after 7 days. Ask your admin to send a new one.">
        {#snippet footer()}
            <a href={resolve('/login')} class="text-link hover:underline">Go to sign in</a>
        {/snippet}
    </AuthShell>
{/if}
