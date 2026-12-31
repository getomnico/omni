<script lang="ts">
    import { offerNotifications } from '$lib/notifications/notifier'
    import type { PageProps } from './$types'
    import { Search } from '@lucide/svelte'
    import { onMount, tick } from 'svelte'
    import { goto, replaceState } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { page } from '$app/state'
    import { imageSupportFor, newChatModelFields } from '$lib/model-selection'
    import {
        isModelImage,
        pickerImageHint,
        previewUrlFor,
        revokePreview,
        withoutUnreadableImages,
    } from '$lib/attachments/images'
    import UserInput, { type InputMode } from '$lib/components/user-input.svelte'
    import InputModeSwitch from '$lib/components/input-mode-switch.svelte'
    import { homeUploads, type PendingUpload } from '$lib/home-uploads.svelte'
    import ApprovalModeMenu from '$lib/components/approval-mode-menu.svelte'
    import ChatFolderMenu from '$lib/components/chat-folder-menu.svelte'
    import ChatFolderMenuItems from '$lib/components/chat-folder-menu-items.svelte'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import { folderBridge, type ChatFolder } from '$lib/desktop/folders'
    import { themeStore } from '$lib/themes/store.svelte'
    import UploadChip from '$lib/components/upload-chip.svelte'
    import { Chip, SourceLogo } from '$lib/components/app'
    import { greetingFor } from '$lib/home-suggestions'
    import { getSourceIconPath } from '$lib/utils/icons'
    import type { MentionedDocument } from '$lib/types/message'
    import { resolvePreferredModelId, setPreferredModelId, userPreferences } from '$lib/preferences'
    import { cn } from '$lib/utils'
    import { toast } from 'svelte-sonner'
    import { apiErrorMessage } from '$lib/api-error'
    import SetupReminder from '$lib/components/setup/setup-reminder.svelte'

    let { data }: PageProps = $props()
    let userInputRef: ReturnType<typeof UserInput>

    // The visitor's local hour is only known in the browser.
    let greeting = $state<string | null>(null)
    const firstName = $derived(data.fullName?.trim().split(/\s+/)[0] ?? null)

    let searchQuery = $state(page.url.searchParams.get('q') ?? '')
    let mentionedDocs = $state<MentionedDocument[]>([])
    let popoverOpen = $state(false)
    let isSearching = $state(false)
    let inputMode = $state<InputMode>(userPreferences.get('inputMode'))

    type UploadResponse = {
        id: string
        filename: string
        content_type: string
        size_bytes: number
        created_at: string
    }
    let pendingFolder = $state<ChatFolder | null>(null)
    // Only the desktop app shares folders. Known after hydration, so the server render matches.
    let canUseFolders = $state(false)
    let uploadInputEl: HTMLInputElement | undefined = $state()

    const hasUnsubmittedUploads = $derived(homeUploads.items.length > 0 && !isSearching)

    onMount(() => {
        canUseFolders = folderBridge() !== undefined
        if (canUseFolders) void chatFolders.refresh()
    })

    onMount(() => {
        greeting = greetingFor(new Date().getHours())
        if (page.url.searchParams.has('q')) {
            // The search page hands its query over in the URL; keep it out of history.
            replaceState(resolve('/'), page.state)
            void tick().then(() => userInputRef.focusAtEnd())
        }
        const handler = (e: BeforeUnloadEvent) => {
            if (hasUnsubmittedUploads) e.preventDefault()
        }
        window.addEventListener('beforeunload', handler)
        return () => window.removeEventListener('beforeunload', handler)
    })

    async function handleFilesSelected(files: FileList | File[] | null) {
        if (!files) return
        const accepted = withoutUnreadableImages(
            files,
            imageSupport,
            pickerImageHint(models, selectedModelId),
        )
        for (const file of accepted) {
            const placeholder: PendingUpload = {
                id: crypto.randomUUID(),
                filename: file.name,
                contentType: file.type,
                sizeBytes: file.size,
                uploading: true,
                previewUrl: previewUrlFor(file),
            }
            homeUploads.items.push(placeholder)
            try {
                const fd = new FormData()
                fd.append('file', file)
                const resp = await fetch('/api/uploads', { method: 'POST', body: fd })
                if (!resp.ok) throw new Error('upload failed')
                const data = (await resp.json()) as UploadResponse
                const idx = homeUploads.items.findIndex((u) => u.id === placeholder.id)
                if (idx >= 0) {
                    homeUploads.items[idx] = {
                        id: data.id,
                        filename: data.filename,
                        contentType: data.content_type,
                        sizeBytes: data.size_bytes,
                        uploading: false,
                        previewUrl: placeholder.previewUrl,
                    }
                }
            } catch (err) {
                console.error(err)
                revokePreview(placeholder)
                homeUploads.items = homeUploads.items.filter((u) => u.id !== placeholder.id)
                toast.error(`Failed to upload ${file.name}`, {
                    classes: { title: 'break-all' },
                })
            }
        }
        if (uploadInputEl) uploadInputEl.value = ''
    }

    function removePendingUpload(id: string) {
        const removed = homeUploads.items.find((u) => u.id === id)
        if (removed) revokePreview(removed)
        homeUploads.items = homeUploads.items.filter((u) => u.id !== id)
    }

    const models = $derived(data.models)

    const initialModelId = $derived(resolvePreferredModelId(models, data.autoAvailable))
    let selectedModelId = $state<string | null>(null)
    $effect(() => {
        selectedModelId = initialModelId
    })
    const imageSupport = $derived(imageSupportFor(models, selectedModelId))

    $effect(() => {
        userPreferences.set('inputMode', inputMode)
    })

    async function submitQuery() {
        const trimmed = searchQuery.trim()
        const readyAttachments = homeUploads.items.filter((u) => !u.uploading)
        if (inputMode === 'chat' && homeUploads.items.some((u) => u.uploading)) return
        if (
            inputMode === 'chat' &&
            !trimmed &&
            readyAttachments.length === 0 &&
            mentionedDocs.length === 0
        )
            return
        if (inputMode === 'search' && !trimmed && readyAttachments.length === 0) return

        if (isSearching) return
        if (
            inputMode === 'chat' &&
            imageSupport === false &&
            readyAttachments.some((u) => isModelImage(u.contentType))
        ) {
            toast.error("Can't send images to this model", {
                description: pickerImageHint(models, selectedModelId),
            })
            return
        }
        if (inputMode === 'search') {
            if (!trimmed) return
            isSearching = true
            await goto(`/search?q=${encodeURIComponent(trimmed)}`)
            isSearching = false
            return
        }

        offerNotifications()
        isSearching = true

        try {
            const response = await fetch(`/api/chat`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    approvalMode: userPreferences.get('approvalMode'),
                    ...newChatModelFields(selectedModelId),
                }),
            })

            if (!response.ok) {
                const message = await apiErrorMessage(response)
                console.error('Failed to create chat session', message)
                toast.error('Chat not started', { description: message })
                return
            }

            const { chatId } = await response.json()

            if (pendingFolder) chatFolders.setFolder(chatId, pendingFolder)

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
                const message = await apiErrorMessage(msgResponse)
                console.error('Failed to send message to chat session', message)
                toast.error('Message not sent', { description: message })
                // The message is kept in the composer; drop the chat it left empty.
                void fetch(`/api/chat/${chatId}`, { method: 'DELETE' }).catch(() => {})
                return
            }

            popoverOpen = false
            homeUploads.items.forEach(revokePreview)
            homeUploads.items = []

            await goto(`/chat/${chatId}`, {
                invalidateAll: true,
                state: {
                    stream: true,
                },
            })
        } catch (err) {
            console.error('Failed to create chat or send message', err)
            toast.error('Message not sent. Check your connection and try again.')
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
    <title>Omni</title>
</svelte:head>

<div class="flex min-h-full flex-col items-center justify-center pb-14">
    {#snippet uploadChips()}
        {#if homeUploads.items.length > 0}
            <div class="flex flex-wrap items-center gap-2">
                {#each homeUploads.items as up (up.id)}
                    <UploadChip
                        filename={up.filename}
                        uploading={up.uploading}
                        previewUrl={up.previewUrl}
                        onRemove={() => removePendingUpload(up.id)} />
                {/each}
            </div>
        {/if}
    {/snippet}

    <h1
        class={cn(
            'text-foreground mb-8 flex items-center justify-center gap-3 text-center text-3xl font-semibold tracking-tight',
            greeting === null && 'invisible',
        )}>
        <img
            src={themeStore.current.omniLogoLight}
            alt=""
            aria-hidden="true"
            class="omni-logo-light size-8 rounded-md" />
        <img
            src={themeStore.current.omniLogoDark}
            alt=""
            aria-hidden="true"
            class="omni-logo-dark size-8 rounded-md" />
        {greeting ?? 'Welcome'}{firstName ? `, ${firstName}` : ''}
    </h1>

    <div class="w-full max-w-3xl px-6">
        <InputModeSwitch
            value={inputMode}
            class="mb-3 justify-center"
            onChange={(mode, { viaKeyboard }) =>
                userInputRef.changeMode(mode, { focus: !viaKeyboard })} />
        <div class="min-h-28">
            <input
                bind:this={uploadInputEl}
                type="file"
                multiple
                class="hidden"
                onchange={(e) => handleFilesSelected((e.target as HTMLInputElement).files)} />
            <UserInput
                bind:this={userInputRef}
                bind:value={searchQuery}
                bind:inputMode
                bind:mentionedDocs
                onSubmit={submitQuery}
                onInput={(v) => (searchQuery = v)}
                onAttachClick={() => uploadInputEl?.click()}
                addMenuItems={canUseFolders ? folderMenuItems : undefined}
                onFilesDropped={(files) => handleFilesSelected(files)}
                attachments={uploadChips}
                placeholders={{
                    search: 'Search for anything',
                    chat: 'Ask anything',
                }}
                isLoading={isSearching}
                canSubmit={inputMode === 'search'
                    ? searchQuery.trim().length > 0
                    : !isSearching &&
                      !homeUploads.items.some((u) => u.uploading) &&
                      (searchQuery.trim().length > 0 ||
                          mentionedDocs.length > 0 ||
                          homeUploads.items.filter((u) => !u.uploading).length > 0)}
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
            {#snippet folderMenuItems({ close }: { close: () => void })}
                <ChatFolderMenuItems
                    folder={pendingFolder}
                    onChoose={(folder) => (pendingFolder = folder)}
                    {close} />
            {/snippet}
            {#if inputMode === 'chat'}
                <div class="mt-1 flex items-center gap-2">
                    {#if canUseFolders && pendingFolder}
                        <ChatFolderMenu
                            class="min-w-0"
                            folder={pendingFolder}
                            emptyLabel="Work in a folder"
                            onChoose={(folder) => (pendingFolder = folder)} />
                    {/if}
                    <ApprovalModeMenu
                        class="ml-auto"
                        mode={userPreferences.get('approvalMode')}
                        autoAllowed={data.skipApprovalsEnabled}
                        hasLocalFolder={pendingFolder !== null}
                        onChange={(mode) => userPreferences.set('approvalMode', mode)} />
                </div>
            {/if}
        </div>
    </div>

    <div
        class={cn(
            'ease-standard flex w-full flex-col items-center transition-[transform,opacity,visibility] duration-200',
            inputMode === 'search' && '-translate-y-16',
            inputMode === 'search' &&
                popoverOpen &&
                popoverItems.length > 0 &&
                'invisible opacity-0',
        )}>
        {#if data.setupSteps}
            <SetupReminder steps={data.setupSteps} />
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
</div>
