<script lang="ts">
    import { enhance } from '$app/forms'
    import { AuthShell, Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import type { PageProps } from './$types'

    const { form }: PageProps = $props()

    let loading = $state(false)
</script>

<svelte:head>
    <title>Reset your password - Omni</title>
</svelte:head>

{#if form?.sent}
    <AuthShell
        title="Check your email"
        description={`If ${form.email} has an Omni password, we've sent it a link to choose a new one. The link expires in 30 minutes.`}>
        {#snippet footer()}
            <a href="/login" class="text-link hover:underline">Back to sign in</a>
        {/snippet}
    </AuthShell>
{:else}
    <AuthShell
        title="Reset your password"
        description="Enter your work email and we'll send you a link to choose a new password.">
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
                return async ({ update }) => {
                    await update()
                    loading = false
                }
            }}>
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
            <Button type="submit" size="lg" class="w-full cursor-pointer" disabled={loading}>
                {loading ? 'Sending...' : 'Send reset link'}
            </Button>
        </form>

        {#snippet footer()}
            <a href="/login" class="text-link hover:underline">Back to sign in</a>
        {/snippet}
    </AuthShell>
{/if}
