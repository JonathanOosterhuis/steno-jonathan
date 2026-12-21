import type { Meeting } from './ipc';
import { UI_LOCALE } from './locale';

interface Group {
  key: string;
  label: string;
  items: Meeting[];
}

// Use the local date components on a uniform scale so DST cannot change the day count.
function calendarDay(date: Date) {
  return Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86_400_000;
}

function dayLabel(date: Date, today: Date): string {
  const age = calendarDay(today) - calendarDay(date);
  if (age === 0) return 'Today';
  if (age === 1) return 'Yesterday';
  if (age > 1 && age < 7) return date.toLocaleDateString(UI_LOCALE, { weekday: 'long' });
  return date.toLocaleDateString(UI_LOCALE, {
    weekday: 'short', day: 'numeric', month: 'short',
    year: date.getFullYear() === today.getFullYear() ? undefined : 'numeric',
  });
}

export function groupPrevious(meetings: Meeting[], today: Date): Group[] {
  const groups = new Map<string, Group>();
  const entries = meetings.map(meeting => {
    const { processed_at, updated_at } = meeting.session_info;
    const time = Date.parse(processed_at ?? updated_at ?? '');
    return { meeting, time: Number.isFinite(time) ? time : -Infinity };
  });
  for (const { meeting, time } of entries.sort((a, b) => b.time - a.time)) {
    const date = new Date(time);
    const key = Number.isFinite(time) ? String(calendarDay(date)) : 'unknown';
    let group = groups.get(key);
    if (!group) {
      group = { key, label: key === 'unknown' ? 'Earlier' : dayLabel(date, today), items: [] };
      groups.set(key, group);
    }
    group.items.push(meeting);
  }
  return [...groups.values()];
}
