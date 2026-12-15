<script>
    import { enhance } from '$app/forms'
    import { page } from '$app/stores'

    let loading = false
    let email = ''
</script>

<div>
    <div class="w-full space-y-8">
        <div class="text-center">
            <h2 class="text-foreground mt-6 text-3xl font-bold">Request Magic Link</h2>
            <p class="text-muted-foreground mt-2 text-sm">
                Enter your work email to receive a secure login link
            </p>
        </div>

        <form
            method="POST"
            class="mt-8 space-y-6"
            use:enhance={() => {
                loading = true
                return async ({ update }) => {
                    await update()
                    loading = false
                }
            }}>
            <div class="space-y-4">
                <div>
                    <label for="email" class="text-foreground block text-sm font-medium">
                        Email address
                    </label>
                    <input
                        id="email"
                        name="email"
                        type="email"
                        autocomplete="email"
                        required
                        bind:value={email}
                        class="border-input bg-card placeholder:text-muted-foreground mt-1 block w-full rounded-md border px-3 py-2 shadow-sm focus:border-blue-500 focus:ring-blue-500 focus:outline-none"
                        placeholder="you@company.com" />
                </div>
            </div>

            {#if $page.form?.error}
                <div class="rounded-md bg-red-50 p-4 dark:bg-red-950">
                    <div class="text-sm text-red-700 dark:text-red-200">
                        {$page.form.error}
                    </div>
                </div>
            {/if}

            <div>
                <button
                    type="submit"
                    disabled={loading}
                    class="group relative flex w-full justify-center rounded-md border border-transparent bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 focus:ring-2 focus:ring-blue-500 focus:ring-offset-2 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50">
                    {#if loading}
                        <span class="absolute inset-y-0 left-0 flex items-center pl-3">
                            <div
                                class="h-5 w-5 animate-spin rounded-full border-2 border-white border-t-transparent">
                            </div>
                        </span>
                        Sending...
                    {:else}
                        Send Magic Link
                    {/if}
                </button>
            </div>

            <div class="text-center">
                <a
                    href="/login"
                    class="text-sm text-blue-600 hover:text-blue-500 dark:text-blue-400 dark:hover:text-blue-300">
                    Back to login
                </a>
            </div>
        </form>
    </div>
</div>
