import { describe, expect, it } from 'vitest'
import {
    describeNextRun,
    describeRunTime,
    describeSchedule,
    newScheduleFields,
    plainPreview,
    scheduleFields,
    scheduleRequest,
    timeZoneName,
} from './task-schedule'

const TZ = 'America/New_York'
// Tuesday, 3:00 PM in New York.
const NOW = new Date('2026-12-29T20:00:00Z')

const recurring = (cron: string) => ({ cron, runAt: null, timezone: TZ })
const once = (iso: string) => ({ cron: null, runAt: new Date(iso), timezone: TZ })

describe('describeSchedule', () => {
    it.each([
        ['0 8 * * *', 'Every day at 8:00 AM'],
        ['30 16 * * 1-5', 'Weekdays at 4:30 PM'],
        ['0 16 * * 1', 'Mondays at 4:00 PM'],
        ['0 8 * * 1,3,7', 'Mondays, Wednesdays and Sundays at 8:00 AM'],
        ['0 9 1 * *', 'First day of the month at 9:00 AM'],
        ['0 9 22 * *', '22nd of the month at 9:00 AM'],
        ['0 9 L * *', 'Last day of the month at 9:00 AM'],
        ['0 * * * *', 'Every hour'],
        ['15 */6 * * *', 'Every 6 hours at 15 minutes past'],
        ['0 8,17 * * *', 'Every day at 8:00 AM and 5:00 PM'],
        ['0 8 1 1 *', 'Custom schedule (0 8 1 1 *)'],
        ['0 9-17 * * 1-5', 'Custom schedule (0 9-17 * * 1-5)'],
    ])('%s', (cron, expected) => {
        expect(describeSchedule(recurring(cron), NOW)).toBe(expected)
    })

    it('says when a task that runs once is due', () => {
        expect(describeSchedule(once('2026-12-30T15:00:00Z'), NOW)).toBe(
            'Once, tomorrow at 10:00 AM',
        )
        expect(describeSchedule(once('2027-01-05T15:00:00Z'), NOW)).toBe(
            'Once, on Tue, Jan 5, 2027 at 10:00 AM',
        )
    })
})

describe('days', () => {
    it('are those of the time zone', () => {
        // Already the 30th in UTC, still the 29th in New York.
        const lateTonight = new Date('2026-12-30T03:00:00Z')
        expect(describeNextRun(lateTonight, TZ, NOW)).toBe('Next run at 10:00 PM')
        expect(describeNextRun(lateTonight, 'UTC', NOW)).toBe('Next run tomorrow')
        expect(describeRunTime(new Date('2026-12-28T13:00:00Z'), TZ, NOW)).toBe(
            'Yesterday at 8:00 AM',
        )
    })
})

describe('the schedule form', () => {
    it.each(['5 * * * *', '0 8 * * *', '30 7 * * 1-5', '0 16 * * 0', '0 9 L * *', '0 9 1,15 * *'])(
        'keeps %s as it was',
        (cron) => {
            expect(scheduleRequest(scheduleFields(recurring(cron), NOW))).toEqual({
                cron,
                timezone: TZ,
            })
        },
    )

    it('keeps the time of a task that runs once', () => {
        expect(scheduleRequest(scheduleFields(once('2027-01-05T05:30:00Z'), NOW))).toEqual({
            localTime: '2027-01-05T00:30',
            timezone: TZ,
        })
    })

    it('starts on weekdays at 8', () => {
        expect(scheduleRequest(newScheduleFields(TZ, NOW))).toEqual({
            cron: '0 8 * * 1-5',
            timezone: TZ,
        })
    })
})

it('names a time zone by its city', () => {
    expect(timeZoneName('America/Argentina/Buenos_Aires')).toBe('Buenos Aires time')
    expect(timeZoneName('UTC')).toBe('UTC')
})

it('previews an answer as plain text', () => {
    const answer =
        '## Today\n\n- **Two** meetings, see [the plan](https://x.test/a_b)\n- `snake_case`'
    expect(plainPreview(answer)).toBe('Today Two meetings, see the plan snake_case')
})
