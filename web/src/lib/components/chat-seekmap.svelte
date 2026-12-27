<script lang="ts">
    import { MediaQuery } from 'svelte/reactivity'
    import { fade } from 'svelte/transition'
    import type { ProcessedMessage } from '$lib/types/message'
    import { buildSeekmapTurns, questionPreview, replyPreview } from '$lib/utils/chat-seekmap'
    import { cn } from '$lib/utils'

    type Props = {
        messages: ProcessedMessage[]
        // Ticks rise towards a pointer anywhere over this element.
        area: HTMLElement | undefined
        scroller: HTMLElement | undefined
        content: HTMLElement | undefined
        cleanReply: (text: string) => string
    }

    let { messages, area, scroller, content, cleanReply }: Props = $props()

    const MIN_TURNS = 3
    // Tick lengths, as fractions of the longest.
    const REST_LENGTH = 0.25
    const CURRENT_LENGTH = 0.5
    // In rem, so the effect follows the user's text size.
    const SPREAD = 1.25
    const REACH = 4
    const JUMP_MARGIN = 1.5

    const reducedMotion = new MediaQuery('prefers-reduced-motion: reduce')

    let turns = $derived(buildSeekmapTurns(messages))
    let list: HTMLOListElement | undefined = $state()
    let currentIndex = $state(0)
    let pointer = $state<{ offset: number; strength: number } | null>(null)
    let hovering = $state(false)
    let focusedIndex = $state<number | null>(null)
    let areaHeight = $state(0)
    let listTop = $state(0)
    let listHeight = $state(0)
    let previewHeight = $state(0)
    let rem = $state(0)

    let pointedIndex = $derived(
        pointer && listHeight > 0
            ? clamp(Math.floor((pointer.offset / listHeight) * turns.length), 0, turns.length - 1)
            : null,
    )
    let activeIndex = $derived(hovering ? pointedIndex : focusedIndex)
    let activeTurn = $derived(activeIndex === null ? null : (turns[activeIndex] ?? null))
    let tabStop = $derived(Math.min(focusedIndex ?? currentIndex, turns.length - 1))
    let previewTop = $derived.by(() => {
        if (activeIndex === null) return 0
        const tick = listTop + ((activeIndex + 0.5) * listHeight) / turns.length
        return clamp(tick - previewHeight / 2, 0, Math.max(0, areaHeight - previewHeight))
    })

    function clamp(value: number, min: number, max: number): number {
        return Math.min(Math.max(value, min), max)
    }

    function tickLength(index: number): number {
        const rest = index === currentIndex ? CURRENT_LENGTH : REST_LENGTH
        if (reducedMotion.current || (focusedIndex !== null && !pointer)) {
            return index === activeIndex ? 1 : rest
        }
        if (!pointer) return rest
        const center = ((index + 0.5) * listHeight) / turns.length
        const distance = (center - pointer.offset) / (SPREAD * rem)
        return rest + (1 - rest) * pointer.strength * Math.exp(-(distance ** 2))
    }

    function measure() {
        if (!area || !list) return
        const areaRect = area.getBoundingClientRect()
        const listRect = list.getBoundingClientRect()
        areaHeight = areaRect.height
        listTop = listRect.top - areaRect.top
        listHeight = listRect.height
        rem = Number.parseFloat(getComputedStyle(document.documentElement).fontSize)
    }

    function trackPointer(event: PointerEvent) {
        if (!list || event.pointerType === 'touch') return
        measure()
        // Hidden on narrow and touch screens.
        if (listHeight === 0) return
        const rect = list.getBoundingClientRect()
        const beyond = Math.max(0, event.clientX - rect.right)
        const outside = Math.max(0, rect.top - event.clientY, event.clientY - rect.bottom)
        const strength =
            clamp(1 - beyond / (REACH * rem), 0, 1) * clamp(1 - outside / (REACH * rem), 0, 1)
        pointer = strength > 0 ? { offset: event.clientY - rect.top, strength } : null
    }

    function questions(): HTMLElement[] {
        return Array.from(content?.querySelectorAll<HTMLElement>('[data-seekmap-key]') ?? [])
    }

    function updateCurrent() {
        if (!scroller) return
        const { top, height } = scroller.getBoundingClientRect()
        const atBottom = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1
        const rows = questions()
        const passed = rows.findLastIndex(
            (row) => row.getBoundingClientRect().top - top <= height / 3,
        )
        currentIndex = atBottom ? Math.max(0, rows.length - 1) : Math.max(0, passed)
    }

    function jumpTo(index: number) {
        measure()
        const row = questions()[index]
        if (!scroller || !row) return
        const offset = row.getBoundingClientRect().top - scroller.getBoundingClientRect().top
        scroller.scrollTo({
            top: scroller.scrollTop + offset - JUMP_MARGIN * rem,
            behavior: reducedMotion.current ? 'auto' : 'smooth',
        })
    }

    function handleKeyDown(event: KeyboardEvent) {
        if (event.key === 'Escape' && focusedIndex !== null) {
            // The chat page stops the running answer on Escape.
            event.stopPropagation()
            focusedIndex = null
            return
        }
        const last = turns.length - 1
        const from = focusedIndex ?? tabStop
        const targets: Record<string, number> = {
            ArrowUp: Math.max(0, from - 1),
            ArrowDown: Math.min(last, from + 1),
            Home: 0,
            End: last,
        }
        const target = targets[event.key]
        if (target === undefined) return
        event.preventDefault()
        list?.querySelectorAll('button')[target]?.focus()
    }

    $effect(() => {
        if (!area) return
        const element = area
        const leave = () => (pointer = null)
        element.addEventListener('pointermove', trackPointer)
        element.addEventListener('pointerleave', leave)
        return () => {
            element.removeEventListener('pointermove', trackPointer)
            element.removeEventListener('pointerleave', leave)
        }
    })

    $effect(() => {
        if (!scroller || !content || turns.length < MIN_TURNS) return
        const element = scroller
        const observer = new ResizeObserver(updateCurrent)
        observer.observe(content)
        observer.observe(element)
        element.addEventListener('scroll', updateCurrent, { passive: true })
        return () => {
            observer.disconnect()
            element.removeEventListener('scroll', updateCurrent)
        }
    })
</script>

{#if turns.length >= MIN_TURNS}
    <!-- Only where the chat column leaves a gutter and there is a pointer that can hover. -->
    <div class="@container pointer-events-none absolute inset-0 z-30">
        <nav
            aria-label="Messages in this chat"
            class="can-hover:@4xl:flex absolute top-12 bottom-40 left-0 hidden flex-col justify-center">
            <ol
                bind:this={list}
                class="pointer-events-auto flex max-h-full flex-col pl-2"
                onpointerenter={() => (hovering = true)}
                onpointerleave={() => (hovering = false)}>
                {#each turns as turn, i (turn.key)}
                    <li class="flex h-2 min-h-0 shrink">
                        <button
                            type="button"
                            class="focus-visible:ring-ring flex w-8 cursor-pointer items-center rounded-sm outline-none focus-visible:ring-2"
                            tabindex={i === tabStop ? 0 : -1}
                            aria-label={`Message ${i + 1} of ${turns.length}: ${questionPreview(turn)}`}
                            aria-current={i === currentIndex ? 'location' : undefined}
                            onclick={() => jumpTo(i)}
                            onkeydown={handleKeyDown}
                            onfocus={(event) => {
                                if (!event.currentTarget.matches(':focus-visible')) return
                                measure()
                                focusedIndex = i
                            }}
                            onblur={() => (focusedIndex = null)}>
                            <span
                                class={cn(
                                    'ease-standard h-0.5 w-full origin-left transition-[transform,background-color] duration-150',
                                    i === activeIndex
                                        ? 'bg-foreground'
                                        : i === currentIndex
                                          ? activeIndex === null
                                              ? 'bg-foreground'
                                              : 'bg-muted-foreground'
                                          : 'bg-input',
                                )}
                                style:transform={`scaleX(${tickLength(i)})`}></span>
                        </button>
                    </li>
                {/each}
            </ol>
        </nav>

        {#if activeTurn && activeIndex !== null}
            {@const reply = replyPreview(activeTurn, cleanReply)}
            {@const index = activeIndex}
            <!-- A pointer shortcut; the tick's button already says and does the same. -->
            <button
                type="button"
                tabindex="-1"
                aria-hidden="true"
                transition:fade={{ duration: reducedMotion.current ? 0 : 150 }}
                bind:clientHeight={previewHeight}
                class="bg-popover text-popover-foreground border-border ease-standard can-hover:@4xl:block pointer-events-auto absolute left-10 hidden w-72 cursor-pointer rounded-lg border px-3 py-2 text-left text-sm shadow-md transition-[top] duration-150"
                style:top={`${previewTop}px`}
                onpointerenter={() => (hovering = true)}
                onpointerleave={() => (hovering = false)}
                onclick={() => jumpTo(index)}>
                <span class="block truncate font-medium">{questionPreview(activeTurn)}</span>
                {#if reply}
                    <span class="text-muted-foreground mt-1 line-clamp-3 break-words">{reply}</span>
                {/if}
            </button>
        {/if}
    </div>
{/if}
