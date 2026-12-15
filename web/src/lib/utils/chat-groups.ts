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
