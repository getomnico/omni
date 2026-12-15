<script lang="ts">
    import type { PageProps } from './$types'
    import { Search } from '@lucide/svelte'
    import { onMount } from 'svelte'
    import { goto, beforeNavigate } from '$app/navigation'
    import { newChatModelFields } from '$lib/model-selection'
    import UserInput, { type InputMode } from '$lib/components/user-input.svelte'
    import UploadChip from '$lib/components/upload-chip.svelte'
    import { Chip, SourceLogo } from '$lib/components/app'
    import { greetingFor } from '$lib/home-suggestions'
    import { getSourceIconPath } from '$lib/utils/icons'
    import type { MentionedDocument } from '$lib/types/message'
    import { resolvePreferredModelId, setPreferredModelId, userPreferences } from '$lib/preferences'
    import { cn } from '$lib/utils'
    import { toast } from 'svelte-sonner'
    import FirstRunChecklist from '$lib/components/first-run-checklist.svelte'

    let { data }: PageProps = $props()

    // The visitor's local hour is only known in the browser.
    let greeting = $state<string | null>(null)
    const firstName = $derived(data.fullName?.trim().split(/\s+/)[0] ?? null)

    let searchQuery = $state('')
    let mentionedDocs = $state<MentionedDocument[]>([])
    let popoverOpen = $state(false)
    let isSearching = $state(false)
    let inputMode = $state<InputMode>(userPreferences.get('inputMode'))

    type PendingUpload = { id: string; filename: string; sizeBytes: number; uploading: boolean }
    type UploadResponse = {
        id: string
        filename: string
        content_type: string
        size_bytes: number
        created_at: string
    }
    let pendingUploads = $state<PendingUpload[]>([])
    let uploadInputEl: HTMLInputElement | undefined = $state()
    let userInputEl: UserInput | undefined = $state()

    const hasUnsubmittedUploads = $derived(pendingUploads.length > 0 && !isSearching)

    beforeNavigate(({ cancel }) => {
        if (
            false &&
            hasUnsubmittedUploads &&
            !confirm('You have attached files that haven\u2019t been sent. Leave anyway?')
        ) {
            cancel()
        }
    })

    onMount(() => {
        greeting = greetingFor(new Date().getHours())
        const handler = (e: BeforeUnloadEvent) => {
            if (hasUnsubmittedUploads) e.preventDefault()
        }
        window.addEventListener('beforeunload', handler)
        return () => window.removeEventListener('beforeunload', handler)
    })

    async function handleFilesSelected(files: FileList | null) {
        if (!files) return
        for (const file of Array.from(files)) {
            const placeholder: PendingUpload = {
                id: crypto.randomUUID(),
                filename: file.name,
                sizeBytes: file.size,
                uploading: true,
            }
            pendingUploads.push(placeholder)
            try {
                const fd = new FormData()
                fd.append('file', file)
                const resp = await fetch('/api/uploads', { method: 'POST', body: fd })
                if (!resp.ok) throw new Error('upload failed')
                const data = (await resp.json()) as UploadResponse
                const idx = pendingUploads.findIndex((u) => u.id === placeholder.id)
                if (idx >= 0) {
                    pendingUploads[idx] = {
                        id: data.id,
                        filename: data.filename,
                        sizeBytes: data.size_bytes,
                        uploading: false,
                    }
                }
            } catch (err) {
                console.error(err)
                pendingUploads = pendingUploads.filter((u) => u.id !== placeholder.id)
                toast.error(`Failed to upload ${file.name}`, {
                    classes: { title: 'break-all' },
                })
            }
        }
        if (uploadInputEl) uploadInputEl.value = ''
    }

    function removePendingUpload(id: string) {
        pendingUploads = pendingUploads.filter((u) => u.id !== id)
    }

    const models = $derived(data.models)

    const initialModelId = $derived(resolvePreferredModelId(models, data.autoAvailable))
    let selectedModelId = $state<string | null>(null)
    $effect(() => {
        selectedModelId = initialModelId
    })

    $effect(() => {
        userPreferences.set('inputMode', inputMode)
    })

    async function submitQuery() {
        const trimmed = searchQuery.trim()
        const readyAttachments = pendingUploads.filter((u) => !u.uploading)
        if (pendingUploads.some((u) => u.uploading)) return
        if (
            inputMode === 'chat' &&
            !trimmed &&
            readyAttachments.length === 0 &&
            mentionedDocs.length === 0
        )
            return
        if (inputMode === 'search' && !trimmed && readyAttachments.length === 0) return

        if (isSearching) return
        isSearching = true

        if (inputMode === 'search') {
            if (!trimmed) return
            await goto(`/search?q=${encodeURIComponent(trimmed)}`)
            isSearching = false
            return
        }

        try {
            const response = await fetch(`/api/chat`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify(newChatModelFields(selectedModelId)),
            })

            if (!response.ok) {
                console.error('Failed to create chat session')
                return
            }

            const { chatId } = await response.json()

            const msgResponse = await fetch(`/api/chat/${chatId}/messages`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    content: trimmed,
                    role: 'user',
                    attachmentIds: readyAttachments.map((u) => u.id),
                    mentionedDocuments: mentionedDocs,
                }),
            })

            if (!msgResponse.ok) {
                console.error('Failed to send message to chat session')
                return
            }

            const { messageId } = await msgResponse.json()

            popoverOpen = false

            await goto(`/chat/${chatId}`, {
                invalidateAll: true,
                state: {
                    stream: true,
                },
            })
        } catch (err) {
            console.error('Failed to create chat or send message', err)
            // Composer state preserved on failure
        } finally {
            isSearching = false
        }
    }

    function selectSuggestion(query: string) {
        searchQuery = query
        popoverOpen = false
    }

    // Map recent searches to popover items format
    const popoverItems = $derived(
        data.recentSearches?.map((query) => ({
            label: query,
            icon: Search,
            onClick: () => selectSuggestion(query),
        })) || [],
    )
</script>

<svelte:head>
    <title>Omni - Enterprise Search</title>
</svelte:head>

<div class="flex min-h-full flex-col items-center justify-center pb-14">
    {#snippet uploadChips()}
        {#if pendingUploads.length > 0 && inputMode === 'chat'}
            <div class="flex flex-wrap gap-2">
                {#each pendingUploads as up (up.id)}
                    <UploadChip
                        filename={up.filename}
                        uploading={up.uploading}
                        onRemove={() => removePendingUpload(up.id)} />
                {/each}
            </div>
        {/if}
    {/snippet}

    <h1
        class={cn(
            'text-foreground mb-8 text-center text-3xl font-semibold tracking-tight',
            greeting === null && 'invisible',
        )}>
        {greeting ?? 'Welcome'}{firstName ? `, ${firstName}` : ''}
    </h1>

    <div class="w-full max-w-3xl px-6">
        <input
            bind:this={uploadInputEl}
            type="file"
            multiple
            class="hidden"
            onchange={(e) => handleFilesSelected((e.target as HTMLInputElement).files)} />
        <UserInput
            bind:this={userInputEl}
            bind:value={searchQuery}
            bind:inputMode
            bind:mentionedDocs
            onSubmit={submitQuery}
            onInput={(v) => (searchQuery = v)}
            onAttachClick={() => uploadInputEl?.click()}
            onFilesDropped={(files) => handleFilesSelected(files)}
            attachments={uploadChips}
            modeSelectorEnabled={true}
            placeholders={{
                search: 'Search for anything',
                chat: 'Ask anything',
            }}
            isLoading={isSearching}
            canSubmit={inputMode === 'search'
                ? searchQuery.trim().length > 0
                : !isSearching &&
                  !pendingUploads.some((u) => u.uploading) &&
                  (searchQuery.trim().length > 0 ||
                      mentionedDocs.length > 0 ||
                      pendingUploads.filter((u) => !u.uploading).length > 0)}
            {popoverItems}
            showPopover={popoverOpen}
            onPopoverChange={(open) => (popoverOpen = open)}
            maxWidth="max-w-none"
            {models}
            autoAvailable={data.autoAvailable}
            {selectedModelId}
            onModelChange={(id) => {
                selectedModelId = id
                setPreferredModelId(id)
            }} />
    </div>

    {#if data.setupChecklist}
        <FirstRunChecklist checklist={data.setupChecklist} onAsk={() => userInputEl?.focus()} />
    {/if}

    {#if data.suggestions.length > 0}
        <div class="mt-4 flex max-w-3xl flex-wrap justify-center gap-2 px-6">
            {#each data.suggestions as suggestion (suggestion.sourceType)}
                {@const logo = getSourceIconPath(suggestion.sourceType)}
                <Chip onclick={() => selectSuggestion(suggestion.prompt)}>
                    {#snippet icon()}
                        {#if logo}<SourceLogo src={logo} size={4} />{/if}
                    {/snippet}
                    {suggestion.prompt}
                </Chip>
            {/each}
        </div>
    {:else if data.suggestedQuestions.length > 0}
        <div class="mt-4 flex max-w-3xl flex-wrap justify-center gap-2 px-6">
            {#each data.suggestedQuestions as suggestion (suggestion.document_id)}
                <Chip onclick={() => selectSuggestion(suggestion.question)}>
                    {suggestion.question}
                </Chip>
            {/each}
        </div>
    {/if}
</div>
