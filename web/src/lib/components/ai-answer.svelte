<script lang="ts">
    import { goto } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { SvelteSet } from 'svelte/reactivity'
    import { z } from 'zod'
    import { toast } from 'svelte-sonner'
    import { ExternalLink } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button/index.js'
    import { InlineAlert, ProseSkeleton, Section } from '$lib/components/app'
    import MarkdownMessage from '$lib/components/markdown-message.svelte'
    import type { SearchRequest } from '$lib/types/search.js'
    import { cn } from '$lib/utils'

    interface Props {
        searchRequest: SearchRequest
        class?: string
    }

    interface AnswerSource {
        title: string
        url: string
    }

    const chatResponse = z.object({ chatId: z.string().min(1) })

    let { searchRequest, class: className }: Props = $props()

    let isLoading = $state(true)
    let answer = $state('')
    let error = $state<string | null>(null)
    let continuing = $state(false)

    let controller: AbortController | undefined

    $effect(() => {
        if (searchRequest.query.trim()) {
            void streamAnswer()
        }
        return () => controller?.abort()
    })

    async function streamAnswer() {
        controller?.abort()
        controller = new AbortController()
        const { signal } = controller
        isLoading = true
        answer = ''
        error = null

        try {
            const response = await fetch('/api/search/ai-answer', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(searchRequest),
                signal,
            })
            if (!response.ok) {
                throw new Error(`The search service answered with status ${response.status}.`)
            }
            const reader = response.body?.getReader()
            if (!reader) {
                throw new Error('The search service sent no response body.')
            }

            const decoder = new TextDecoder()
            while (true) {
                const { done, value } = await reader.read()
                if (done) break
                answer += decoder.decode(value, { stream: true })
                isLoading = false
            }
        } catch (err) {
            if (signal.aborted) return
            error = err instanceof Error ? err.message : String(err)
        } finally {
            if (!signal.aborted) isLoading = false
        }
    }

    const sources = $derived.by(() => {
        const found: AnswerSource[] = []
        const seen = new SvelteSet<string>()
        for (const [, title, url] of answer.matchAll(/\[([^\]]+)\]\(([^)]+)\)/g)) {
            // The answer can repeat a link from an indexed document, so its scheme is untrusted.
            if (seen.has(url) || !/^https?:\/\//i.test(url)) continue
            seen.add(url)
            found.push({ title, url })
        }
        return found
    })

    async function continueInChat() {
        continuing = true
        try {
            const created = await fetch('/api/chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: '{}',
            })
            if (!created.ok) throw new Error('The chat could not be created.')
            const { chatId } = chatResponse.parse(await created.json())

            const sent = await fetch(`/api/chat/${chatId}/messages`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ content: searchRequest.query.trim() }),
            })
            if (!sent.ok) throw new Error('The question could not be sent.')

            await goto(resolve(`/chat/${chatId}`), { invalidateAll: true, state: { stream: true } })
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Couldn't start the chat")
        } finally {
            continuing = false
        }
    }
</script>

{#if error}
    <InlineAlert
        tone="danger"
        title="Couldn't generate an answer"
        description="The results below are not affected."
        details={error}
        class={className}>
        {#snippet action()}
            <Button variant="outline" size="sm" onclick={streamAnswer}>Retry</Button>
        {/snippet}
    </InlineAlert>
{:else if isLoading || answer}
    <Section title="Answer" class={cn('space-y-4', className)}>
        {#if isLoading}
            <ProseSkeleton class="max-w-3xl" />
        {:else}
            <div class="max-w-3xl">
                <MarkdownMessage content={answer} />
            </div>
            {#if sources.length > 0}
                <div class="flex flex-wrap items-center gap-1.5">
                    <span class="text-muted-foreground mr-1 text-xs">Sources</span>
                    {#each sources as source (source.url)}
                        <!-- eslint-disable svelte/no-navigation-without-resolve -- external source link -->
                        <a
                            href={source.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            class="bg-muted text-muted-foreground hover:bg-accent hover:text-foreground inline-flex h-5 max-w-64 items-center gap-1 rounded-sm px-1.5 text-xs whitespace-nowrap transition-colors duration-150">
                            <ExternalLink class="size-3 shrink-0" />
                            <span class="truncate">{source.title}</span>
                        </a>
                        <!-- eslint-enable svelte/no-navigation-without-resolve -->
                    {/each}
                </div>
            {/if}
            <Button variant="link" onclick={continueInChat} loading={continuing}>
                Continue in chat
            </Button>
        {/if}
    </Section>
{/if}
