export interface ChatGroup<T> {
    label: string
    chats: T[]
}

const DAY_MS = 24 * 60 * 60 * 1000

/** The calendar day of `date` in `timeZone`, as UTC midnight of that day, so days compare by subtraction. */
function zonedDayStart(date: Date, timeZone: string | null | undefined): number {
    const parts = new Intl.DateTimeFormat('en-US', {
        timeZone: timeZone ?? 'UTC',
        year: 'numeric',
        month: 'numeric',
        day: 'numeric',
    }).formatToParts(date)
    const part = (type: string) => {
        const value = parts.find((p) => p.type === type)?.value
        if (value === undefined) throw new Error(`Missing ${type} in formatted date`)
        return Number(value)
    }
    return Date.UTC(part('year'), part('month') - 1, part('day'))
}

/** Groups chats, newest first, under Today, Yesterday, Previous 7 days and Older. */
export function groupChatsByDate<T extends { updatedAt: Date }>(
    chats: T[],
    now: Date,
    timeZone: string | null | undefined,
): ChatGroup<T>[] {
    const todayStart = zonedDayStart(now, timeZone)
    const buckets: ChatGroup<T>[] = [
        { label: 'Today', chats: [] },
        { label: 'Yesterday', chats: [] },
        { label: 'Previous 7 days', chats: [] },
        { label: 'Older', chats: [] },
    ]
    for (const chat of chats) {
        const age = todayStart - zonedDayStart(chat.updatedAt, timeZone)
        if (age <= 0) buckets[0].chats.push(chat)
        else if (age <= DAY_MS) buckets[1].chats.push(chat)
        else if (age <= 7 * DAY_MS) buckets[2].chats.push(chat)
        else buckets[3].chats.push(chat)
    }
    return buckets.filter((bucket) => bucket.chats.length > 0)
}

/**
 * The sidebar's chat list: the first page from the server, then the pages loaded by scrolling.
 * Pages are fetched by offset, so after a delete, a star or a reply moves chats between them, a
 * chat can be in both. The first page wins, and each chat is listed once.
 */
export function mergeChatPages<T extends { id: string }>(first: T[], more: T[]): T[] {
    const seen = new Set<string>()
    const merged: T[] = []
    for (const chat of [...first, ...more]) {
        if (seen.has(chat.id)) continue
        seen.add(chat.id)
        merged.push(chat)
    }
    return merged
}
