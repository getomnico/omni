<script lang="ts">
    import type { Snippet } from 'svelte'
    import * as Sheet from '$lib/components/ui/sheet'
    import { Button } from '$lib/components/ui/button'
    import SetupGuideLink from './setup-guide-link.svelte'
    import SourceLogo from './source-logo.svelte'

    interface Props {
        open: boolean
        /** "Add Slack": the verb and the object. */
        title: string
        /** Connector logo shown before the title. */
        logo?: string
        /** One line under the title, in the body. */
        description?: string
        /** The connector's page in the docs. It explains what the form leaves out. */
        guide?: string
        /** "Add source": repeats the verb the user clicked. */
        submitLabel: string
        submitting?: boolean
        submitDisabled?: boolean
        onSubmit: () => void
        onCancel: () => void
        /** Left end of the footer, such as "Test connection". */
        secondary?: Snippet
        /** For read-only content. */
        hideFooter?: boolean
        children: Snippet
    }

    let {
        open,
        title,
        logo,
        description,
        guide,
        submitLabel,
        submitting = false,
        submitDisabled = false,
        onSubmit,
        onCancel,
        secondary,
        hideFooter = false,
        children,
    }: Props = $props()
</script>

<Sheet.Root {open} onOpenChange={(isOpen) => !isOpen && onCancel()}>
    <Sheet.Content>
        <Sheet.Header>
            <Sheet.Title>
                {#if logo}
                    <SourceLogo src={logo} size={5} />
                {/if}
                {title}
            </Sheet.Title>
            <Sheet.Description class="sr-only">{description ?? title}</Sheet.Description>
        </Sheet.Header>
        <form
            class="flex min-h-0 flex-1 flex-col"
            onsubmit={(event) => {
                event.preventDefault()
                onSubmit()
            }}>
            <Sheet.Body>
                {#if description || guide}
                    <div class="space-y-2">
                        {#if description}
                            <p class="text-muted-foreground text-sm">{description}</p>
                        {/if}
                        {#if guide}
                            <SetupGuideLink page={guide} />
                        {/if}
                    </div>
                {/if}
                {@render children()}
            </Sheet.Body>
            {#if !hideFooter}
                <Sheet.Footer>
                    {#if secondary}
                        <div class="mr-auto">{@render secondary()}</div>
                    {/if}
                    <Button type="button" variant="outline" onclick={onCancel}>Cancel</Button>
                    <Button type="submit" loading={submitting} disabled={submitDisabled}
                        >{submitLabel}</Button>
                </Sheet.Footer>
            {/if}
        </form>
    </Sheet.Content>
</Sheet.Root>
