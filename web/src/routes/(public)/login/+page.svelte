<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import { Label } from '$lib/components/ui/label/index.js'
    import {
        Card,
        CardContent,
        CardDescription,
        CardHeader,
        CardTitle,
    } from '$lib/components/ui/card/index.js'
    import type { ActionData } from './$types.js'
    import googleIcon from '$lib/images/icons/google.svg'
    import oktaIcon from '$lib/images/icons/okta.svg'
    import microsoftIcon from '$lib/images/icons/microsoft.svg'

    export let form: ActionData
    export let data: any

    let loading = false

    function ssoHref(path: string): string {
        return data?.ssoRedirectUri
            ? `${path}?redirect_uri=${encodeURIComponent(data.ssoRedirectUri)}`
            : path
    }
</script>

<svelte:head>
    <title>Login - Omni</title>
</svelte:head>

<Card class="w-full">
    <CardHeader class="text-center">
        <CardTitle class="text-2xl">Welcome back</CardTitle>
        <CardDescription>Sign in to your Omni account</CardDescription>
    </CardHeader>
    <CardContent>
        {#if data?.success}
            <div class="mb-4 rounded-md bg-green-50 p-4 dark:bg-green-900/50">
                <div class="text-sm text-green-800 dark:text-green-200">
                    {data.success}
                </div>
            </div>
        {/if}

        {#if form?.error || data?.error}
            <div class="bg-destructive/10 mb-4 rounded-md p-4">
                <div class="text-destructive text-sm">
                    {form?.error || data?.error}
                </div>
            </div>
        {/if}

        {#if data?.googleAuthEnabled || data?.oktaAuthEnabled || data?.entraAuthEnabled}
            <div class="flex flex-col gap-2">
                {#if data?.googleAuthEnabled}
                    <Button
                        variant="outline"
                        class="w-full cursor-pointer gap-2"
                        href={ssoHref('/auth/google')}>
                        <img src={googleIcon} alt="Google" class="h-4 w-4" />
                        Sign in with Google
                    </Button>
                {/if}

                {#if data?.oktaAuthEnabled}
                    <Button
                        variant="outline"
                        class="w-full cursor-pointer gap-2"
                        href={ssoHref('/auth/okta')}>
                        <img src={oktaIcon} alt="Okta" class="h-4 w-4" />
                        Sign in with Okta
                    </Button>
                {/if}

                {#if data?.entraAuthEnabled}
                    <Button
                        variant="outline"
                        class="w-full cursor-pointer gap-2"
                        href={ssoHref('/auth/entra')}>
                        <img src={microsoftIcon} alt="Microsoft" class="h-4 w-4" />
                        Sign in with Microsoft
                    </Button>
                {/if}
            </div>

            {#if data?.passwordAuthEnabled}
                <div class="relative my-6">
                    <div class="absolute inset-0 flex items-center">
                        <span class="w-full border-t"></span>
                    </div>
                    <div class="relative flex justify-center text-xs uppercase">
                        <span class="bg-card text-muted-foreground px-2">or</span>
                    </div>
                </div>
            {/if}
        {/if}

        {#if data?.passwordAuthEnabled}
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
                <div class="space-y-2">
                    <Label for="email">Email</Label>
                    <Input
                        id="email"
                        name="email"
                        type="email"
                        placeholder="Your work email"
                        class="bg-transparent"
                        value={form?.email ?? ''}
                        required
                        disabled={loading} />
                </div>

                <div class="space-y-2">
                    <Label for="password">Password</Label>
                    <Input
                        id="password"
                        name="password"
                        type="password"
                        class="bg-transparent"
                        placeholder="Your password"
                        required
                        disabled={loading} />
                </div>

                <Button type="submit" class="w-full" disabled={loading}>
                    {loading ? 'Signing in...' : 'Sign in'}
                </Button>
            </form>

            <div class="mt-6 text-center text-sm">
                <span class="text-muted-foreground">Don't have an account?</span>
                <a href="/signup" class="text-foreground hover:text-foreground/80 font-medium">
                    Sign up
                </a>
            </div>
        {/if}
    </CardContent>
</Card>
