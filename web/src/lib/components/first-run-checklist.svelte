<script lang="ts" module>
    export interface SetupChecklist {
        modelProvider: boolean
        connector: boolean
        finalStep: { kind: 'sign_in' | 'first_question'; done: boolean }
    }
</script>

<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import {
        ArrowRight,
        Check,
        ChevronRight,
        Cpu,
        MessageSquare,
        Plug,
        Users,
        X,
    } from '@lucide/svelte'
    import { onMount, type Component } from 'svelte'

    interface Props {
        checklist: SetupChecklist
        onAsk: () => void
    }

    let { checklist, onAsk }: Props = $props()

    const DISMISSED_KEY = 'omni:setup-checklist-dismissed'
    const STARTED_KEY = 'omni:setup-checklist-started'

    let dismissed = $state(true)
    let started = $state(false)

    const basicsMissing = $derived(!checklist.modelProvider || !checklist.connector)

    onMount(() => {
        dismissed = localStorage.getItem(DISMISSED_KEY) === 'true'
        started = localStorage.getItem(STARTED_KEY) === 'true'
    })

    // A workspace that already has its basics never sees the guide. One that
    // did see it keeps it until the last step is done and it is dismissed.
    $effect(() => {
        if (basicsMissing && !started && !dismissed) {
            localStorage.setItem(STARTED_KEY, 'true')
            started = true
        }
    })

    function dismiss() {
        localStorage.setItem(DISMISSED_KEY, 'true')
        dismissed = true
    }

    interface Step {
        label: string
        hint: string
        cta: string
        // null means the step acts on this page instead of navigating
        href: string | null
        icon: Component
        done: boolean
    }

    const steps: Step[] = $derived([
        {
            label: 'Add a model provider',
            hint: 'Pick the model that answers questions.',
            cta: 'Add provider',
            href: '/admin/settings/llm',
            icon: Cpu,
            done: checklist.modelProvider,
        },
        {
            label: 'Set up a connector',
            hint: 'Bring in your Drive, Slack, or other apps.',
            cta: 'Set up connector',
            href: '/admin/settings/integrations',
            icon: Plug,
            done: checklist.connector,
        },
        checklist.finalStep.kind === 'sign_in'
            ? {
                  label: 'Let your team sign in',
                  hint: 'Turn on Okta or Entra sign-in for your team.',
                  cta: 'Set up sign-in',
                  href: '/admin/settings/authentication',
                  icon: Users,
                  done: checklist.finalStep.done,
              }
            : {
                  label: 'Ask your first question',
                  hint: 'Try a question about your work in the box above.',
                  cta: 'Ask a question',
                  href: null,
                  icon: MessageSquare,
                  done: checklist.finalStep.done,
              },
    ])

    const doneCount = $derived(steps.filter((step) => step.done).length)
    const complete = $derived(doneCount === steps.length)
    const activeIndex = $derived(steps.findIndex((step) => !step.done))
    const visible = $derived(!dismissed && (basicsMissing || started))
</script>

{#if visible}
    <section
        aria-label="Setup guide"
        class="bg-card mt-8 w-full max-w-2xl rounded-[10px] border shadow-xs">
        <div class="flex items-center gap-3 pt-3.5 pr-2.5 pl-4">
            <div class="min-w-0 flex-1">
                <h2 class="text-sm font-semibold">
                    {complete ? 'Omni is set up' : 'Finish setting up Omni'}
                </h2>
                <p class="text-muted-foreground text-[13px]">
                    {complete
                        ? 'Everything is ready to use.'
                        : 'Three steps to get your first answers.'}
                </p>
            </div>
            <span class="text-muted-foreground text-xs whitespace-nowrap tabular-nums">
                {doneCount} of {steps.length}
            </span>
            {#if complete}
                <Button variant="outline" size="sm" class="cursor-pointer" onclick={dismiss}>
                    Dismiss
                </Button>
            {:else}
                <Button
                    variant="ghost"
                    size="icon"
                    class="text-muted-foreground size-7 cursor-pointer"
                    aria-label="Dismiss setup guide"
                    onclick={dismiss}>
                    <X class="h-4 w-4" />
                </Button>
            {/if}
        </div>

        <div
            class="flex gap-1 px-4 pt-3"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={steps.length}
            aria-valuenow={doneCount}>
            {#each steps as step (step.label)}
                <span
                    class={`h-[3px] flex-1 rounded-sm ${step.done ? 'bg-success-foreground' : 'bg-border'}`}
                ></span>
            {/each}
        </div>

        <ol class="p-2">
            {#each steps as step, i (step.label)}
                {@const active = i === activeIndex}
                <li>
                    <svelte:element
                        this={step.href ? 'a' : 'button'}
                        href={step.href ?? undefined}
                        type={step.href ? undefined : 'button'}
                        onclick={step.href ? undefined : onAsk}
                        aria-current={active ? 'step' : undefined}
                        class={`group hover:bg-muted flex w-full cursor-pointer items-center gap-3 rounded-lg px-2 text-left text-sm transition-colors ${step.done ? 'py-[7px]' : 'py-2.5'} ${active ? 'bg-muted' : ''}`}>
                        <span
                            class={`flex size-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold tabular-nums ${
                                step.done
                                    ? 'bg-success text-success-foreground border-transparent'
                                    : active
                                      ? 'bg-primary text-primary-foreground border-primary'
                                      : 'text-muted-foreground'
                            }`}>
                            {#if step.done}<Check class="size-3.5" strokeWidth={3} />{:else}{i +
                                    1}{/if}
                        </span>
                        <span class="min-w-0 flex-1">
                            <span
                                class={`flex items-center gap-1.5 ${step.done ? 'text-muted-foreground' : 'font-medium'} ${!step.done && !active ? 'text-muted-foreground group-hover:text-foreground' : ''}`}>
                                {#if !step.done}
                                    <step.icon class="size-3.5 opacity-70" />
                                {/if}
                                {step.label}
                            </span>
                            {#if !step.done}
                                <span class="text-muted-foreground block text-xs">{step.hint}</span>
                            {/if}
                        </span>
                        {#if step.done}
                            <span class="text-muted-foreground text-xs">Done</span>
                        {:else if active}
                            <span
                                class="bg-primary text-primary-foreground inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-[13px] font-medium whitespace-nowrap">
                                {step.cta}
                                <ArrowRight
                                    class="size-3.5 transition-transform group-hover:translate-x-0.5" />
                            </span>
                        {:else}
                            <ChevronRight
                                class="text-muted-foreground size-4 -translate-x-1 opacity-0 transition group-hover:translate-x-0 group-hover:opacity-100" />
                        {/if}
                    </svelte:element>
                </li>
            {/each}
        </ol>
    </section>
{/if}
