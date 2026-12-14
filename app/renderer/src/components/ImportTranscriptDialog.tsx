import * as React from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { meetingsKeys } from '@/hooks/meetingKeys';
import { useAutoSummarizeSetting } from '@/hooks/useSettings';
import { t } from '@/i18n';
import { ipc } from '@/lib/ipc';
import { unwrap } from '@/lib/result';
import { navigate } from '@/lib/router';

const field = 'mt-1 block w-full rounded-md border bg-transparent p-2 text-sm';
const maxBytes = 10 * 1024 * 1024;

export function ImportTranscriptDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const fileInput = React.useRef<HTMLInputElement>(null);
  const client = useQueryClient();
  const automatic = useAutoSummarizeSetting();
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState('');
  const [file, setFile] = React.useState<File | null>(null);
  const [text, setText] = React.useState('');
  const [generate, setGenerate] = React.useState<boolean>();
  const shouldGenerate = generate ?? automatic.data ?? false;

  function close() {
    setText('');
    setFile(null);
    setError('');
    setGenerate(undefined);
    onOpenChange(false);
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const extension = file ? file.name.split('.').pop()?.toLowerCase() : 'txt';
    if (
      !extension ||
      !['vtt', 'srt', 'txt', 'md', 'docx'].includes(extension) ||
      (file ? file.size : new Blob([text]).size) > maxBytes
    ) {
      setError(t('importTranscript.invalid'));
      return;
    }
    setBusy(true);
    setError('');
    try {
      const bytes = file ? await file.arrayBuffer() : new TextEncoder().encode(text).buffer;
      const { summaryFile } = unwrap(
        await ipc().meetings.importTranscript({
          extension,
          bytes,
          author: String(form.get('author')).trim(),
          started: String(form.get('started')),
        })
      );
      close();
      navigate('/meetings/' + encodeURIComponent(summaryFile));
      void client.invalidateQueries({ queryKey: meetingsKeys.all });
      if (shouldGenerate) {
        void ipc()
          .meetings.reprocess(summaryFile, true, 'Note')
          .then(unwrap)
          .catch(() => window.alert(t('importTranscript.retry')))
          .finally(() => client.invalidateQueries({ queryKey: meetingsKeys.all }));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('importTranscript.failed'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !busy) close();
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t('importTranscript.title')}</DialogTitle>
          <DialogDescription>{t('importTranscript.description')}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit}>
          <fieldset disabled={busy} className="space-y-4 text-sm">
            <input
              ref={fileInput}
              type="file"
              accept=".vtt,.srt,.docx,.txt,.md"
              className={field}
              aria-label={t('importTranscript.file')}
              disabled={!!text.trim()}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
            {file ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setFile(null);
                  if (fileInput.current) fileInput.current.value = '';
                }}
              >
                {t('importTranscript.paste')}
              </Button>
            ) : (
              <textarea
                rows={5}
                className={field}
                placeholder={t('importTranscript.paste')}
                aria-label={t('importTranscript.paste')}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            )}
            <label className="block">
              {t('importTranscript.date')}
              <input className={field} name="started" type="datetime-local" />
            </label>
            <label className="block">
              {t('importTranscript.author')}
              <input className={field} name="author" maxLength={100} />
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={shouldGenerate}
                onChange={(e) => setGenerate(e.target.checked)}
              />
              {t('importTranscript.generate')}
            </label>
            {error && <p role="alert">{error}</p>}
            <Button
              type="submit"
              className="w-full"
              disabled={busy || automatic.isLoading || (!file && !text.trim())}
            >
              {busy ? t('importTranscript.busy') : t('importTranscript.title')}
            </Button>
          </fieldset>
        </form>
      </DialogContent>
    </Dialog>
  );
}
