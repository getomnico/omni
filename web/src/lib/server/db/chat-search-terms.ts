// Titles are indexed as 2-3 letter n-grams, so a word shorter than that matches nothing.
const MIN_WORD_CHARS = 2
// A search gets slower with every word.
const MAX_WORDS = 16
// Titles match inside words, so these would match "Weather" or "Forecast".
const STOPWORDS = new Set(
    (
        'a about an and are as at be but by can did do does for from had has have how i in ' +
        'is it me my of on or our should that the their them then there these they this to ' +
        'us was we were what when where which who why will with would you your'
    ).split(' '),
)
const SEPARATORS = /[\s.,;:!?()[\]{}<>"'`“”‘’/\\|_-]+/

/** Which words of a chat search have to appear in a chat's title. */
export function titleSearchWords(query: string): string[] {
    const words = [
        ...new Set(
            query
                .toLowerCase()
                .split(SEPARATORS)
                .filter((word) => word.length >= MIN_WORD_CHARS),
        ),
    ]
    const meaningful = words.filter((word) => !STOPWORDS.has(word))
    return (meaningful.length > 0 ? meaningful : words).slice(0, MAX_WORDS)
}
