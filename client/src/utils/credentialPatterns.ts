// A tag or underscore can sit directly next to a key or its dedicated host.
// No capture groups here. Notification text reserves group 1 for a safe prefix.
export const TELEGRAM_TOKEN = /(?:(?<![a-z0-9])|(?<=bot))\d{1,20}:[a-z0-9_-]{20,}/gi;
export const SERVER_CHAN_MAX_PRIVATE = /scx-\d+-[a-z0-9]+|\d{1,20}\.max\.ft07\.com/gi;
