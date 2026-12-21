import { expect, test } from 'vitest';
import { groupPrevious } from './groupPrevious';

function note(time: string) {
  return { session_info: { name: time, summary_file: time, processed_at: time }, summary: '' };
}

test('a week ago stays under one date even when the time of day crosses the cutoff', () => {
  const notes = ['10:00', '16:58', '12:29'].map(time => note('2026-12-14T' + time));
  const groups = groupPrevious(notes, new Date('2026-12-21T12:12'));
  expect(groups).toHaveLength(1);
  expect(groups[0].label).toBe('Mon, Dec 14');
  expect(groups[0].items).toEqual([notes[1], notes[2], notes[0]]);
});

test('labels follow local midnight across the spring clock change', () => {
  const notes = ['2026-03-30T00:01', '2026-03-29T23:59', '2026-03-24T00:00', '2026-03-23T23:59'];
  const groups = groupPrevious(notes.map(note), new Date('2026-03-30T00:02'));
  expect(groups.map(g => g.label)).toEqual(['Today', 'Yesterday', 'Tuesday', 'Mon, Mar 23']);
});

test('identical weekday and month labels in different years stay separate', () => {
  const groups = groupPrevious(['2020-12-14T10:00', '2026-12-14T10:00'].map(note), new Date(2026, 11, 21));
  expect(groups.map(g => g.label)).toEqual(['Mon, Dec 14', 'Mon, Dec 14, 2020']);
});

test('undated notes sort last and updated_at is a fallback', () => {
  const updated = { ...note(''), session_info: { name: 'Updated', summary_file: 'a', updated_at: '2026-12-21T01:00' } };
  const groups = groupPrevious([note('invalid'), updated], new Date(2026, 11, 21));
  expect(groups.map(g => g.label)).toEqual(['Today', 'Earlier']);
});
