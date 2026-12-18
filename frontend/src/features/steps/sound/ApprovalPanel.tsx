import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BadgeCheck, ClipboardCheck, LockOpen, ShieldAlert } from 'lucide-react'
import { useState } from 'react'
import { soundApi, soundKeys, type PlanDetail } from '../../../api/sound'
import { Badge } from '../../../components/ui/Badge'
import { Button } from '../../../components/ui/Button'
import { ConfirmDialog } from '../../../components/ui/ConfirmDialog'
import { ErrorBox, Notice } from '../../../components/ui/ErrorBox'
import { useToast } from '../../../components/ui/Toast'
import { formatDateTime, plural } from '../../../lib/format'
import { PLAN_STATUS_LABEL, PLAN_STATUS_TONE, approvalState } from './soundLogic'

/**
 * Prüfen und Freigeben: Entwurf → geprüft → freigegeben. Die Produktion verwendet nur den eingefrorenen
 * Stand einer Freigabe; offene optionale Ereignisse werden nur nach ausdrücklicher Bestätigung übersprungen.
 */
export function ApprovalPanel({ projectId, plan }: { projectId: string; plan: PlanDetail }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [askSkip, setAskSkip] = useState(false)
  const problems = useQuery({
    queryKey: soundKeys.problems(projectId, plan.id),
    queryFn: () => soundApi.problems(plan.id),
  })
  const st = approvalState(problems.data, plan.stale)
  const refresh = () => void qc.invalidateQueries({ queryKey: ['p', projectId] })
  const review = useMutation({
    mutationFn: () => soundApi.review(plan.id),
    onSuccess: () => {
      refresh()
      toast.success('Als geprüft markiert')
    },
  })
  const approve = useMutation({
    mutationFn: (skip: boolean) => soundApi.approve(plan.id, skip),
    onSuccess: () => {
      refresh()
      toast.success('Vertonungsplan freigegeben – die Produktion verwendet jetzt diesen Stand')
    },
  })
  const reopen = useMutation({ mutationFn: () => soundApi.reopen(plan.id), onSuccess: refresh })
  // „Vor Übernahme bestätigen“: automatisch übernommene Geräusche gesammelt bestätigen (nach dem Anhören)
  const unconfirmed = (problems.data?.blocking ?? []).filter((p) => p.kind === 'unconfirmed').map((p) => p.event_id)
  const confirmAuto = useMutation({
    mutationFn: () => soundApi.bulk(plan.id, unconfirmed, 'confirm'),
    onSuccess: () => {
      refresh()
      toast.success('Automatisch übernommene Geräusche bestätigt')
    },
  })
  const doApprove = () => (st.needsSkipConfirm ? setAskSkip(true) : approve.mutate(false))
  const approved = plan.status === 'approved'

  return (
    <section className="hw-card space-y-3 p-4 md:p-5" aria-labelledby="sound-approval" data-testid="sound-approval">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="sound-approval" className="mr-auto font-display text-lg font-semibold">
          Prüfen und freigeben
        </h2>
        <Badge tone={PLAN_STATUS_TONE[plan.status]} className="text-sm">
          <span data-testid="plan-status" data-status={plan.status}>
            {PLAN_STATUS_LABEL[plan.status]}
          </span>
        </Badge>
      </div>
      {problems.error ? <ErrorBox error={problems.error} compact onRetry={() => void problems.refetch()} /> : null}
      {problems.data?.blocking.length ? (
        <Notice tone="danger" icon={<ShieldAlert className="size-4" aria-hidden />} title={`${plural(problems.data.blocking.length, 'Problem verhindert', 'Probleme verhindern')} die Freigabe`}>
          <ul className="mt-1 list-disc space-y-0.5 pl-4" data-testid="blocking-problems">
            {problems.data.blocking.slice(0, 12).map((p) => (
              <li key={`${p.event_id}:${p.kind}`}>{p.message}</li>
            ))}
          </ul>
          {unconfirmed.length && !approved ? (
            <Button
              size="sm"
              className="mt-2"
              icon={<BadgeCheck className="size-3.5" aria-hidden />}
              loading={confirmAuto.isPending}
              onClick={() => confirmAuto.mutate()}
              data-testid="confirm-auto"
            >
              {plural(unconfirmed.length, 'automatisch übernommenes Geräusch', 'automatisch übernommene Geräusche')} bestätigen
            </Button>
          ) : null}
        </Notice>
      ) : null}
      {confirmAuto.error ? <ErrorBox error={confirmAuto.error} compact /> : null}
      {problems.data?.unresolved.length ? (
        <Notice tone="warning" title={`${plural(problems.data.unresolved.length, 'optionales Ereignis', 'optionale Ereignisse')} ohne Geräusch`}>
          Sie werden nur übersprungen, wenn du es bei der Freigabe ausdrücklich bestätigst.
        </Notice>
      ) : null}
      {approved ? (
        <p className="text-sm text-muted">
          Freigegeben {formatDateTime(plan.approved_at)}
          {plan.skip_unresolved ? ' · offene optionale Ereignisse übersprungen' : ''}. Die Produktion verwendet den
          eingefrorenen Stand.
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {!approved ? (
          <>
            <Button
              icon={<ClipboardCheck className="size-4" aria-hidden />}
              disabled={plan.status === 'reviewed'}
              loading={review.isPending}
              onClick={() => review.mutate()}
              data-testid="review-plan"
            >
              Als geprüft markieren
            </Button>
            <Button
              variant="primary"
              icon={<BadgeCheck className="size-4" aria-hidden />}
              disabled={!st.canApprove}
              loading={approve.isPending}
              onClick={doApprove}
              data-testid="approve-plan"
            >
              Vertonung freigeben
            </Button>
          </>
        ) : (
          <Button icon={<LockOpen className="size-4" aria-hidden />} loading={reopen.isPending} onClick={() => reopen.mutate()} data-testid="reopen-plan">
            Wieder bearbeiten
          </Button>
        )}
      </div>
      {review.error ? <ErrorBox error={review.error} compact /> : null}
      {approve.error ? <ErrorBox error={approve.error} compact /> : null}
      {reopen.error ? <ErrorBox error={reopen.error} compact /> : null}
      <ConfirmDialog
        open={askSkip}
        onOpenChange={setAskSkip}
        title="Offene Ereignisse überspringen?"
        confirmLabel="Überspringen und freigeben"
        onConfirm={() => approve.mutateAsync(true)}
        testId="confirm-skip"
      >
        {plural(st.unresolvedCount, 'optionales Ereignis hat', 'optionale Ereignisse haben')} noch kein Geräusch. Sie
        werden in der Produktion ausgelassen. Erforderliche Ereignisse sind davon nie betroffen.
      </ConfirmDialog>
    </section>
  )
}
