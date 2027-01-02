import { motion, useReducedMotion } from 'framer-motion'
import { AssessmentCard } from './AssessmentPages.jsx'

function DashboardOverview({
  firstName,
  dashboardError,
  dashboardLoading,
  dashboardMetrics,
  onReview,
  todayRevisions,
  onAiHint,
}) {
  const reduceMotion = useReducedMotion()
  const nextReviewDate = dashboardMetrics?.next_review_date
    ? new Date(dashboardMetrics.next_review_date).toLocaleDateString(undefined, { month: 'long', day: 'numeric' })
    : null

  return (
    <motion.div
      animate={{ opacity: 1, y: 0 }}
      initial={reduceMotion ? false : { opacity: 0, y: 10 }}
      transition={{ duration: reduceMotion ? 0 : 0.32, ease: 'easeOut' }}
    >
      <section className="dashboard-hero">
        <div>
          <p className="eyebrow">{dashboardMetrics?.onboarding_status === 'new' ? 'YOUR PRACTICE STARTS HERE' : 'YOUR NEXT REP'}</p>
          <h1>{dashboardMetrics?.onboarding_status === 'new' ? `Welcome to RecallDSA, ${firstName}.` : `Ready when you are, ${firstName}.`}</h1>
          <p className="dashboard-quote">“Every review is one more pattern your future self will not have to relearn.”</p>
        </div>
        <div className="streak-badge dashboard-streak"><span aria-hidden="true">🔥</span><div><strong>{dashboardMetrics ? dashboardMetrics.current_streak : '—'} day{dashboardMetrics?.current_streak === 1 ? '' : 's'}</strong><small>current streak</small></div></div>
      </section>

      {dashboardError && <div className="empty-state error-state" role="alert">{dashboardError}</div>}
      {dashboardMetrics?.onboarding_status === 'new' && (
        <div className="journey-banner"><span aria-hidden="true">✦</span><div><strong>Welcome! Start by connecting LeetCode or exploring famous sheets.</strong><p>Build your personal revision queue with problems you have already solved.</p></div></div>
      )}
      {dashboardMetrics && dashboardMetrics.total_problems_tracked > 0 && dashboardMetrics.problems_due_today === 0 && (
        <div className="journey-banner caught-up-banner"><span aria-hidden="true">✓</span><div><strong>Nothing due today.{nextReviewDate ? ` Next review on ${nextReviewDate}.` : ''}</strong><p>{nextReviewDate ? 'Enjoy the breathing room, or add another problem to your revision queue.' : 'Add another problem or explore a new pattern to keep building your queue.'}</p></div></div>
      )}

      <section className="dashboard-quick-actions" aria-labelledby="quick-actions-title">
        <div className="dashboard-section-heading"><div><p className="eyebrow">A GOOD NEXT STEP</p><h2 id="quick-actions-title">Quick actions</h2></div></div>
        <div className="quick-action-grid">
          <a className="quick-action-card quick-action-primary" href={dashboardMetrics?.problems_due_today > 0 ? '#today-revisions' : '/revisions'}><span aria-hidden="true">◷</span><div><strong>Start Today's Review</strong><small>{dashboardMetrics?.problems_due_today ? `${dashboardMetrics.problems_due_today} problem${dashboardMetrics.problems_due_today === 1 ? '' : 's'} ready to revisit` : 'Check your revision queue'}</small></div><b aria-hidden="true">Start ↗</b></a>
          <a className="quick-action-card" href="/problems"><span aria-hidden="true">⌕</span><div><strong>Explore Problems</strong><small>Find a problem in your personal tracker.</small></div><b aria-hidden="true">↗</b></a>
          <a className="quick-action-card" href="/sheets"><span aria-hidden="true">▤</span><div><strong>Practice a Sheet</strong><small>Follow a curated interview roadmap.</small></div><b aria-hidden="true">↗</b></a>
          <a className="quick-action-card" href="/assessments"><span aria-hidden="true">◇</span><div><strong>Take Assessment</strong><small>Check your recall across patterns.</small></div><b aria-hidden="true">↗</b></a>
        </div>
      </section>

      <section className="revision-section dashboard-revision-section" id="today-revisions">
        <div className="section-heading"><div><p className="eyebrow">TODAY'S REVISION</p><h2>{dashboardLoading ? "Loading today's revisions…" : todayRevisions.length === 0 ? 'Nothing due today' : `You have ${todayRevisions.length} problem${todayRevisions.length === 1 ? '' : 's'} to revise.`}</h2></div><span className="result-count">{dashboardLoading ? '—' : `${todayRevisions.length} due`}</span></div>
        {dashboardLoading && <div className="revision-skeletons" aria-label="Loading today's revisions"><i /><i /><i /></div>}
        {!dashboardLoading && todayRevisions.length === 0 && <div className="empty-state">{dashboardMetrics?.total_problems_tracked ? `No revisions are scheduled for today.${nextReviewDate ? ` Next review on ${nextReviewDate}.` : ' Add another problem or explore a new pattern to keep building your queue.'}` : 'Your review queue is empty. Explore a sheet or add a problem to begin.'}</div>}
        {!dashboardLoading && todayRevisions.length > 0 && (
          <div className="revision-list">
            {todayRevisions.map((progress) => (
              <article className="revision-card" key={progress.id}>
                <div className="revision-card-header"><span className={`difficulty-dot ${progress.problem.difficulty.toLowerCase()}`} /><span className="difficulty-label">{progress.problem.difficulty}</span><span className="revision-due-label">Due today</span></div>
                <h3>{progress.problem.title}</h3>
                <p className="pattern-label">{progress.problem.pattern?.p_name || 'Uncategorized pattern'}</p>
                <div className="revision-card-footer dashboard-revision-actions">
                  <button className="primary-button" onClick={() => onReview(progress.problem)} type="button">Start Revision</button>
                  <button className="secondary-button" onClick={() => onAiHint(progress.problem)} type="button">AI Hint</button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <div className="dashboard-weekly-assessment"><AssessmentCard /></div>
    </motion.div>
  )
}

export default DashboardOverview
