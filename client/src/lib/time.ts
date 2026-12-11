// Shared date/time formatting for chat lists and message bubbles.
const clock = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
const day = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

export const formatClock = (iso: string) => clock.format(new Date(iso));

// "10:42 AM" today, "Yesterday", otherwise "Dec 5".
export function formatChatTime(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  if (date.toDateString() === new Date().toDateString()) return clock.format(date);
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return day.format(date);
}
