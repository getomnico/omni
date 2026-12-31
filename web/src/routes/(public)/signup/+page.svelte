<script lang="ts">
    import { enhance } from '$app/forms'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import type { PageProps } from './$types'

    const { data, form }: PageProps = $props()

    let loading = $state(false)
</script>

<svelte:head>
    <title>{data.isFirstUser ? 'Welcome to Omni' : 'Get an account - Omni'}</title>
</svelte:head>

<AuthShell
    footer={!data.isFirstUser ? footer : undefined}
    title={data.isFirstUser ? 'Create the admin account' : 'Ask an admin for an account'}
    description={data.isFirstUser
        ? 'This account sets up Omni for your organization.'
        : 'An Omni admin at your organization can add you.'}>
    {#snippet notice()}
        {#if form?.error}
            <InlineAlert tone="danger" title={form.error} />
        {/if}
    {/snippet}

    {#if data.isFirstUser}
        <form
            method="POST"
            use:enhance={() => {
                loading = true
                return async ({ result, update }) => {
                    if (result.type !== 'redirect') {
                        loading = false
                    }
                    await update()
                }
            }}
            class="space-y-4">
            <Field label="Email" id="email">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="email"
                        name="email"
                        type="email"
                        autocomplete="email"
                        placeholder="you@company.com"
                        class="h-10"
                        value={form?.email ?? ''}
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Field label="Password" id="password" help="At least 8 characters.">
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="password"
                        name="password"
                        type="password"
                        autocomplete="new-password"
                        class="h-10"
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
                        aria-describedby={describedBy}
                        aria-invalid={invalid}
                        required
                        disabled={loading} />
                {/snippet}
            </Field>
            <Button type="submit" size="lg" class="w-full" disabled={loading}>
                {loading ? 'Creating account...' : 'Create account'}
            </Button>
        </form>
    {/if}
</AuthShell>

{#snippet footer()}
    Already have an account? <a href="/login" class="text-link hover:underline">Sign in</a>
{/snippet}
