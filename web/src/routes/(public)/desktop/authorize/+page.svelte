<script lang="ts">
    import { Button } from '$lib/components/ui/button/index.js'
    import {
        Card,
        CardContent,
        CardDescription,
        CardHeader,
        CardTitle,
    } from '$lib/components/ui/card/index.js'
    import type { PageProps } from './$types'

    let { data }: PageProps = $props()
</script>

<svelte:head>
    <title>Connect Omni for desktop</title>
</svelte:head>

<Card class="w-full">
    <CardHeader class="text-center">
        <CardTitle class="text-xl">
            Connect Omni for desktop on {data.request.deviceName}?
        </CardTitle>
        <CardDescription>
            The app will be signed in as <span class="text-foreground font-medium"
                >{data.email}</span
            >.
        </CardDescription>
    </CardHeader>
    <CardContent>
        <p class="text-muted-foreground mb-6 text-center text-sm">
            Only allow this if you just started signing in from the desktop app. You can disconnect
            it at any time in Settings, under Desktop devices.
        </p>
        <form method="POST" class="flex gap-3">
            <input type="hidden" name="redirect_uri" value={data.request.redirectUri} />
            <input type="hidden" name="code_challenge" value={data.request.codeChallenge} />
            <input type="hidden" name="state" value={data.request.state} />
            <input type="hidden" name="device_name" value={data.request.deviceName} />
            <input type="hidden" name="platform" value={data.request.platform} />
            <Button
                type="submit"
                formaction="?/cancel"
                variant="outline"
                class="flex-1 cursor-pointer">
                Cancel
            </Button>
            <Button type="submit" formaction="?/allow" class="flex-1 cursor-pointer">Allow</Button>
        </form>
    </CardContent>
</Card>
