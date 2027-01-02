import { useEffect, useMemo, useState } from 'react';
import type { SelectedTask } from '@/types/interface';
import type { LoopTarget } from '@/utils/taskLoop';

type Draft = LoopTarget & { instanceId: string };

export function useTaskLoops(
  instanceId: string, tasks: SelectedTask[], panelOpen: boolean, showPanel: () => void,
) {
  const [pending, setPending] = useState<Draft[]>([]);
  const [destination, setDestination] = useState<{ instanceId: string; id: string } | null>(null);
  const groups = useMemo(() => new Map(tasks.flatMap(task =>
    task.loop ? [[task.loop.id, task.loop] as const] : [])), [tasks]);
  const drafts = useMemo(() => pending.filter(d =>
    d.instanceId === instanceId && !groups.has(d.id)), [pending, instanceId, groups]);

  useEffect(() => {
    if (!panelOpen || destination?.instanceId !== instanceId) setDestination(null);
  }, [panelOpen, instanceId, destination]);
  useEffect(() => {
    setPending(prev => {
      const next = prev.filter(d => d.instanceId !== instanceId || !groups.has(d.id));
      return next.length === prev.length ? prev : next;
    });
  }, [instanceId, groups]);

  function restoreDrafts(saved: LoopTarget[]) {
    setDestination(null);
    setPending(prev => [
      ...prev.filter(d => d.instanceId !== instanceId),
      ...saved.map(loop => ({ ...loop, instanceId })),
    ]);
  }

  function editDraft(loop: LoopTarget) {
    if (!instanceId) return;
    setPending(prev => {
      const index = prev.findIndex(d => d.instanceId === instanceId && d.id === loop.id);
      if (loop.rounds === 1) return prev.filter((_, i) => i !== index);
      const draft = { ...loop, instanceId };
      return index < 0 ? [...prev, draft] : prev.map((d, i) => i === index ? draft : d);
    });
  }

  function openLoop(loop: LoopTarget | null) {
    if (!instanceId) return;
    if (loop && !groups.has(loop.id)) editDraft(loop);
    setDestination(loop && { instanceId, id: loop.id });
    showPanel();
  }

  const target = panelOpen && destination?.instanceId === instanceId
    ? groups.get(destination.id) ?? drafts.find(d => d.id === destination.id) ?? null
    : null;
  return { context: { target, drafts, openLoop, editDraft }, restoreDrafts };
}
