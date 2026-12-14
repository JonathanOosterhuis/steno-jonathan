import { test, expect } from '../fixtures/electron';
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { startMockOllama } from '../fixtures/mock-ollama';
import { writeUserConfig } from '../fixtures/user-config';

test('imports a colleague’s Teams transcript, generates notes and accepts pasted text', async ({ launchApp, userDataDir }) => {
  test.setTimeout(90000);
  const model = await startMockOllama({ port: 0, chatReplyQueue: ['## Summary\n\nRelease agreed.\n\n## Participants\n\nWrong name', 'Release planning'] });
  try {
    writeUserConfig(userDataDir, {
      user_name: 'Local User', privacy_notice_seen: true, auto_summarize_enabled: true,
      ai_provider: 'remote', remote_ollama_url: model.url,
    });
    const { page } = await launchApp({ releaseHighlightsSeen: true });
    const dialog = page.getByRole('dialog', { name: 'Import transcript' });
    async function openImport() {
      await page.getByRole('button', { name: 'Recording options' }).click();
      await page.getByRole('button', { name: 'Import transcript…' }).click();
      await expect(dialog).toBeVisible();
    }
    await openImport();
    await dialog.getByLabel('Transcript file').setInputFiles({
      name: 'standup.vtt', mimeType: 'text/vtt',
      buffer: Buffer.from('WEBVTT\n\n1\n00:00:02.500 --> 00:00:05.000\n<v You>Release Friday?</v>\n\n2\n00:00:05.000 --> 00:00:09.000\n<v Lee>Yes.</v>'),
    });
    await dialog.getByLabel(/Who is/).fill('Sam');
    await dialog.getByLabel(/Meeting start/).fill('2026-02-11T09:15');
    await expect(dialog.getByRole('checkbox')).toBeChecked();
    await dialog.getByRole('button', { name: 'Import transcript' }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText('Release agreed.', { exact: true })).toBeVisible();
    const output = path.join(userDataDir, 'output');
    const files = () => readdirSync(output).filter(name => name.endsWith('_summary.json'));
    const saved = JSON.parse(readFileSync(path.join(output, files()[0]), 'utf8'));
    expect(saved.transcript).toBe('[00:00:02.500] [Sam] Release Friday?\n[00:00:05.000] [Lee] Yes.');
    expect(saved.participants).toEqual(['Sam', 'Lee']);
    expect(saved.session_info.processed_at).toContain('2026-02-11T09:15');
    await expect(page.getByRole('heading', { name: 'Sam, Lee · Release planning' })).toBeVisible();
    await page.getByRole('button', { name: 'Show transcript' }).click();
    await page.getByPlaceholder('Search transcript').fill('Friday');
    await expect(page.getByText('00:00:02.500')).toBeVisible();
    await expect(page.getByText('00:00:05.000')).toBeHidden();
    await page.getByRole('button', { name: 'Hide transcript' }).first().click();
    await openImport();
    await dialog.getByPlaceholder('Paste transcript').fill('Pat: More notes.');
    await dialog.getByRole('checkbox').uncheck();
    await dialog.getByRole('button', { name: 'Import transcript' }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByTestId('generate-notes-dock-button')).toBeVisible();
    expect(files()).toHaveLength(2);
  } finally {
    await model.close();
  }
});
