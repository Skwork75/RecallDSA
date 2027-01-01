import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import toast from 'react-hot-toast'
import Editor from '@monaco-editor/react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { useAuth } from './context/useAuth.js'
import { formatTime } from './assessmentUtils.js'
import './CodeEditorPage.css'

const difficultyStyles = { Easy: 'easy', Medium: 'medium', Hard: 'hard' }

function readableProblemDescription(description) {
  if (!description) return 'No problem statement has been added yet.'
  const withParagraphBreaks = description.replace(
    /<\/(p|div|li|h[1-6]|pre|blockquote)>/gi,
    '\n',
  )
  const parsed = new DOMParser().parseFromString(withParagraphBreaks, 'text/html')
  return parsed.body.textContent?.replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim()
    || 'No problem statement has been added yet.'
}

function AssessmentCodeEditor({ entry, onChange }) {
  const [code, setCode] = useState(
    () => entry.draft_code || entry.problem.starter_code || '# Write your Python solution here\n',
  )

  const updateCode = (value) => {
    const nextCode = value ?? ''
    setCode(nextCode)
    onChange(nextCode)
  }

  return (
    <Editor
      height="100%"
      language="python"
      onChange={updateCode}
      theme="vs-dark"
      value={code}
    />
  )
}

function AssessmentEditorLink({ assessmentId, problem, activeIndex, children }) {
  const label = children || (problem.assessment_code_ready ? 'Open in RecallDSA editor' : 'Open problem on LeetCode')
  if (!problem.assessment_code_ready) {
    return <a className="assessment-problem-link" href={problem.link} rel="noreferrer" target="_blank">{label}</a>
  }

  return (
    <Link
      className="assessment-problem-link"
      state={{
        returnTo: `/assessments/${assessmentId}`,
        returnState: { activeIndex },
      }}
      to={`/problems/${problem.id}/code`}
    >
      {label}
    </Link>
  )
}

export function AssessmentResults({ assessment }) {
  const missed = assessment.problems.filter((entry) => entry.status !== 'accepted' && entry.status !== 'solved')
  const accepted = assessment.accepted_count ?? assessment.problems.filter((entry) => entry.status === 'accepted' || entry.status === 'solved').length
  const incorrect = assessment.incorrect_count ?? assessment.problems.filter((entry) => entry.status === 'missed' || (entry.submission_count > 0 && entry.status !== 'accepted' && entry.status !== 'solved')).length
  const unattempted = assessment.unattempted_count ?? assessment.problems.filter((entry) => ['not_visited', 'visited', 'unanswered', 'unattempted'].includes(entry.status)).length

  return (
    <section className="assessment-results">
      <p className="eyebrow">ASSESSMENT COMPLETE</p>
      <h2>{assessment.score_percentage}% <span>score</span></h2>
      <p>{accepted} of {assessment.total_problems} problems accepted.</p>
      <div className="assessment-summary-cards">
        <article><span>Total questions</span><strong>{assessment.total_problems}</strong></article>
        <article><span>Accepted</span><strong>{accepted}</strong></article>
        <article><span>Incorrect</span><strong>{incorrect}</strong></article>
        <article><span>Unattempted</span><strong>{unattempted}</strong></article>
        <article><span>Accuracy</span><strong>{assessment.accuracy_percentage ?? 0}%</strong></article>
        <article><span>Average time</span><strong>{assessment.average_time_per_question ?? 0}s</strong></article>
      </div>
      <div className="assessment-breakdown">
        <h3>Pattern breakdown</h3>
        {assessment.pattern_breakdown.map((pattern) => (
          <div className="assessment-breakdown-row" key={pattern.name}>
            <span>{pattern.name}</span>
            <strong>{pattern.accepted}/{pattern.total}</strong>
          </div>
        ))}
      </div>
      {assessment.difficulty_breakdown?.length > 0 && (
        <div className="assessment-breakdown">
          <h3>Difficulty breakdown</h3>
          {assessment.difficulty_breakdown.map((difficulty) => (
            <div className="assessment-breakdown-row" key={difficulty.difficulty}>
              <span>{difficulty.difficulty}</span>
              <strong>{difficulty.accepted}/{difficulty.total}</strong>
            </div>
          ))}
        </div>
      )}
      <div className="assessment-question-review">
        <h3>Question review</h3>
        {assessment.problems.map((entry, index) => (
          <article key={entry.id}>
            <div><strong>{index + 1}. {entry.problem.title}</strong><span>{entry.problem.difficulty}</span></div>
            <p>{entry.status.replace('_', ' ')} · {entry.time_spent_seconds}s · {entry.submission_count} submission{entry.submission_count === 1 ? '' : 's'}</p>
            <AssessmentEditorLink assessmentId={assessment.id} activeIndex={index} problem={entry.problem} />
            {entry.submissions?.length > 0 && (
              <details>
                <summary>Review submitted code</summary>
                {entry.submissions.map((submission) => (
                  <div className="assessment-code-review" key={submission.id}>
                    <strong>{submission.status.replace('_', ' ')} · {submission.runtime_ms ?? 0} ms</strong>
                    <pre>{submission.source_code}</pre>
                  </div>
                ))}
              </details>
            )}
          </article>
        ))}
      </div>
      <div className="assessment-missed">
        <h3>Problems to revisit</h3>
        {missed.length === 0
          ? <p>Excellent work—you solved every problem.</p>
          : missed.map(({ id, problem }) => (
            <article key={id}>
              <strong>{problem.title}</strong>
              <span>{problem.pattern?.p_name || 'Uncategorized'} · {problem.difficulty}</span>
              <AssessmentEditorLink
                assessmentId={assessment.id}
                activeIndex={assessment.problems.findIndex((entry) => entry.id === id)}
                problem={problem}
              />
            </article>
          ))}
      </div>
    </section>
  )
}

export function AssessmentCreator({ onCreated }) {
  const { authenticatedRequest } = useAuth()
  const [searchParams] = useSearchParams()
  const [sourceType, setSourceType] = useState(() => searchParams.get('source') === 'sheet' ? 'sheet' : 'all')
  const [patterns, setPatterns] = useState([])
  const [patternsError, setPatternsError] = useState('')
  const [selected, setSelected] = useState([])
  const [sheets, setSheets] = useState([])
  const [sheetSlug, setSheetSlug] = useState(() => searchParams.get('sheet') || '')
  const [sheetProblems, setSheetProblems] = useState([])
  const [sheetDataSlug, setSheetDataSlug] = useState('')
  const [selectedSheetProblems, setSelectedSheetProblems] = useState([])
  const [problemSearch, setProblemSearch] = useState('')
  const [problemResults, setProblemResults] = useState([])
  const [selectedCustomProblems, setSelectedCustomProblems] = useState([])
  const [sourceError, setSourceError] = useState('')
  const [difficulty, setDifficulty] = useState('Mixed')
  const [questionCount, setQuestionCount] = useState(5)
  const [duration, setDuration] = useState(60)
  const [includeSolved, setIncludeSolved] = useState(false)
  const [avoidAttempted, setAvoidAttempted] = useState(true)
  const [randomize, setRandomize] = useState(true)
  const [preview, setPreview] = useState(null)
  const [previewKey, setPreviewKey] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    authenticatedRequest('/api/patterns/')
      .then((data) => {
        setPatterns(Array.isArray(data) ? data : [])
        setPatternsError(Array.isArray(data) ? '' : 'Pattern response was invalid.')
      })
      .catch((error) => setPatternsError(error.message))
  }, [authenticatedRequest])

  useEffect(() => {
    authenticatedRequest('/api/sheets/')
      .then((data) => setSheets(Array.isArray(data) ? data : []))
      .catch((error) => setSourceError(error.message))
  }, [authenticatedRequest])

  useEffect(() => {
    if (sourceType !== 'sheet' || !sheetSlug) {
      return undefined
    }
    let active = true
    authenticatedRequest(`/api/sheets/${encodeURIComponent(sheetSlug)}/`)
      .then((sheet) => {
        if (!active) return
        const problems = sheet.categories.flatMap((category) => category.problems.map((item) => item.problem))
        setSheetProblems(problems)
        setSelectedSheetProblems([])
        setSheetDataSlug(sheetSlug)
      })
      .catch((error) => { if (active) setSourceError(error.message) })
    return () => { active = false }
  }, [authenticatedRequest, sheetSlug, sourceType])

  useEffect(() => {
    if (sourceType !== 'custom' || problemSearch.trim().length < 2) {
      return undefined
    }
    let active = true
    const timeout = window.setTimeout(() => {
      authenticatedRequest(`/api/problems/?search=${encodeURIComponent(problemSearch.trim())}&page=1&page_size=30`)
        .then((data) => { if (active) setProblemResults(data.results || []) })
        .catch((error) => { if (active) setSourceError(error.message) })
    }, 250)
    return () => {
      active = false
      window.clearTimeout(timeout)
    }
  }, [authenticatedRequest, problemSearch, sourceType])

  const sourcePayload = useMemo(() => ({
    source_type: sourceType,
    pattern_ids: sourceType === 'patterns' ? selected : [],
    sheet_slug: sourceType === 'sheet' ? sheetSlug : '',
    selected_problem_ids: sourceType === 'sheet' ? selectedSheetProblems : sourceType === 'custom' ? selectedCustomProblems.map((problem) => problem.id) : [],
  }), [sourceType, selected, sheetSlug, selectedSheetProblems, selectedCustomProblems])
  const sourceReady = sourceType === 'all'
    || (sourceType === 'patterns' && selected.length > 0)
    || (sourceType === 'sheet' && Boolean(sheetSlug) && sheetDataSlug === sheetSlug && selectedSheetProblems.length > 0)
    || (sourceType === 'problem_set')
    || (sourceType === 'custom' && selectedCustomProblems.length > 0)
  const currentPreviewKey = JSON.stringify({
    sourcePayload,
    difficulty,
    includeSolved,
    avoidAttempted,
  })

  useEffect(() => {
    if (!sourceReady) {
      return undefined
    }
    const timeout = window.setTimeout(() => {
      authenticatedRequest('/api/assessments/preview/', {
        method: 'POST',
        body: JSON.stringify({
          ...sourcePayload,
          difficulty,
          include_solved: includeSolved,
          avoid_attempted: avoidAttempted,
        }),
      }).then((data) => {
        setPreview(data)
        setPreviewKey(currentPreviewKey)
      }).catch((error) => { setSourceError(error.message); toast.error(error.message) })
    }, 250)
    return () => window.clearTimeout(timeout)
  }, [authenticatedRequest, sourcePayload, sourceReady, difficulty, includeSolved, avoidAttempted, currentPreviewKey])

  const togglePattern = (id) => setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id])
  const patternsByCategory = patterns.reduce((groups, pattern) => {
    const category = pattern.category || 'Other Important Patterns'
    groups[category] ||= []
    groups[category].push(pattern)
    return groups
  }, {})

  const create = async () => {
    setLoading(true)
    try {
      const assessment = await authenticatedRequest('/api/assessments/create/', {
        method: 'POST',
        body: JSON.stringify({
          ...sourcePayload,
          difficulty,
          question_count: questionCount,
          duration_minutes: duration,
          include_solved: includeSolved,
          avoid_attempted: avoidAttempted,
          randomize: randomize,
        }),
      })
      onCreated?.(assessment)
    } catch (error) {
      toast.error(error.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="pattern-assessment-builder">
      <div className="section-heading"><div><p className="eyebrow">CUSTOM ASSESSMENT</p><h2>Build an assessment</h2></div></div>
      <label className="assessment-source-select">Question source
        <select onChange={(event) => { setSourceType(event.target.value); setSourceError('') }} value={sourceType}>
          <option value="all">All available problems</option>
          <option value="patterns">Choose patterns</option>
          <option value="sheet">Choose a sheet</option>
          <option value="problem_set">My revision queue</option>
          <option value="custom">Custom problem selection</option>
        </select>
      </label>
      {sourceType === 'patterns' && <fieldset className="assessment-pattern-fieldset">
        <legend>Choose patterns</legend>
        {patternsError && <p className="empty-state error-state" role="alert">{patternsError}</p>}
        {!patternsError && patterns.length === 0 && <p className="empty-state">No patterns are available.</p>}
        {Object.entries(patternsByCategory).map(([category, categoryPatterns]) => (
          <div className="assessment-pattern-category" key={category}>
            <h3>{category}</h3>
            <div className="add-problem-pattern-grid">
              {categoryPatterns.map((pattern) => (
                <label className="add-problem-pattern-option" key={pattern.id}>
                  <input
                    checked={selected.includes(pattern.id)}
                    onChange={() => togglePattern(pattern.id)}
                    type="checkbox"
                  />
                  <span>{pattern.p_name}</span>
                </label>
              ))}
            </div>
          </div>
        ))}
      </fieldset>}
      {sourceType === 'sheet' && (
        <div className="assessment-source-panel">
          <label>Sheet<select onChange={(event) => { setSheetSlug(event.target.value); setSheetDataSlug(''); setSelectedSheetProblems([]); setSourceError('') }} value={sheetSlug}>
            <option value="">Choose a sheet</option>
            {sheets.map((sheet) => <option key={sheet.id} value={sheet.slug}>{sheet.title}</option>)}
          </select></label>
          {sheetDataSlug === sheetSlug && sheetProblems.length > 0 && (
            <div className="assessment-source-problems">
              <p>{selectedSheetProblems.length} of {sheetProblems.length} problems selected</p>
              <label><input checked={selectedSheetProblems.length === sheetProblems.length} onChange={(event) => setSelectedSheetProblems(event.target.checked ? sheetProblems.map((problem) => problem.id) : [])} type="checkbox" /> Select entire sheet ({sheetProblems.length})</label>
              {sheetProblems.map((problem) => <label key={problem.id}><input checked={selectedSheetProblems.includes(problem.id)} onChange={() => setSelectedSheetProblems((current) => current.includes(problem.id) ? current.filter((id) => id !== problem.id) : [...current, problem.id])} type="checkbox" /> {problem.title} · {problem.difficulty}</label>)}
            </div>
          )}
        </div>
      )}
      {sourceType === 'problem_set' && <p className="assessment-source-panel">Questions are selected from problems in your active revision queue.</p>}
      {sourceType === 'custom' && (
        <div className="assessment-source-panel">
          <label>Search problems<input onChange={(event) => setProblemSearch(event.target.value)} placeholder="Type at least two characters" value={problemSearch} /></label>
          <div className="assessment-source-problems">
            {problemSearch.trim().length >= 2 && problemResults.map((problem) => <label key={problem.id}><input checked={selectedCustomProblems.some((selectedProblem) => selectedProblem.id === problem.id)} onChange={() => setSelectedCustomProblems((current) => current.some((selectedProblem) => selectedProblem.id === problem.id) ? current.filter((selectedProblem) => selectedProblem.id !== problem.id) : [...current, problem])} type="checkbox" /> {problem.title} · {problem.difficulty}</label>)}
          </div>
          <p>{selectedCustomProblems.length} problems selected</p>
          {selectedCustomProblems.length > 0 && <div className="assessment-source-problems">
            {selectedCustomProblems.map((problem) => <label key={problem.id}>{problem.title}<button className="secondary-button" onClick={() => setSelectedCustomProblems((current) => current.filter((selectedProblem) => selectedProblem.id !== problem.id))} type="button">Remove</button></label>)}
          </div>}
        </div>
      )}
      {sourceError && <p className="empty-state error-state" role="alert">{sourceError}</p>}
      <div className="assessment-config-grid">
        <label>Difficulty<select value={difficulty} onChange={(event) => setDifficulty(event.target.value)}><option>Easy</option><option>Medium</option><option>Hard</option><option>Mixed</option></select></label>
        <label>Questions<select value={questionCount} onChange={(event) => setQuestionCount(Number(event.target.value))}>{[5, 10, 15, 20].map((count) => <option key={count} value={count}>{count}</option>)}</select></label>
        <label>Duration<select value={duration} onChange={(event) => setDuration(event.target.value === 'none' ? null : Number(event.target.value))}><option value="30">30 minutes</option><option value="45">45 minutes</option><option value="60">60 minutes</option><option value="90">90 minutes</option><option value="none">No time limit</option></select></label>
      </div>
      <div className="assessment-toggle-grid">
        <label><input checked={includeSolved} onChange={(event) => setIncludeSolved(event.target.checked)} type="checkbox" />Include previously solved</label>
        <label><input checked={avoidAttempted} onChange={(event) => setAvoidAttempted(event.target.checked)} type="checkbox" />Avoid previously attempted</label>
        <label><input checked={randomize} onChange={(event) => setRandomize(event.target.checked)} type="checkbox" />Randomize questions</label>
      </div>
      {preview && sourceReady && previewKey === currentPreviewKey && <p className="assessment-availability">{preview.available} questions available{preview.sheet ? ` · ${preview.sheet.tracked_count} tracked and ${preview.sheet.untracked_count} untracked in this sheet` : ''}</p>}
      <button className="primary-button" disabled={!sourceReady || loading || previewKey !== currentPreviewKey || (preview?.available ?? 0) < questionCount} onClick={create} type="button">{loading ? 'Creating...' : 'Create assessment'}</button>
    </section>
  )
}

export function AssessmentCard() {
  const { authenticatedRequest } = useAuth()
  const [assessment, setAssessment] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [retryCount, setRetryCount] = useState(0)

  useEffect(() => {
    let active = true
    authenticatedRequest('/api/assessments/current/')
      .then((data) => { if (active) setAssessment(data) })
      .catch((requestError) => { if (active) setError(requestError.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [authenticatedRequest, retryCount])

  const retryAssessment = () => {
    setAssessment(null)
    setError('')
    setLoading(true)
    setRetryCount((count) => count + 1)
  }

  return (
    <section className="assessment-section">
      <div className="section-heading">
        <div>
          <p className="eyebrow">{assessment?.trigger_problem_count ? 'PROBLEM MILESTONE' : 'WEEKLY ASSESSMENT'}</p>
          <h2>Check your recall</h2>
        </div>
        <a className="assessment-history-link" href="/assessments/history">View history ↗</a>
      </div>
      {loading && <div className="empty-state">Loading your assessment...</div>}
      {error && <div className="empty-state error-state assessment-error" role="alert"><p>{error}</p><button className="secondary-button" disabled={loading} onClick={retryAssessment} type="button">{loading ? 'Retrying...' : 'Try again'}</button></div>}
      {!loading && !error && !assessment && (
        <div className="empty-state">There are no tracked problems to include yet. Add problems to your revision queue to get started.</div>
      )}
      {!loading && assessment && (
        <article className="assessment-card assessment-card-feature">
          <div>
            <p className="eyebrow">{assessment.status === 'completed' ? 'READY TO REVIEW' : 'PERSONALIZED FOR YOUR REVISION QUEUE'}</p>
            <h3>
              {assessment.trigger_problem_count
                ? `Your ${assessment.trigger_problem_count}-problem milestone test ${assessment.status === 'completed' ? 'is complete' : 'is ready'}`
                : assessment.status === 'completed'
                  ? 'This week’s assessment is complete'
                  : 'Your weekly assessment is ready'}
            </h3>
            {assessment.trigger_problem_count && <p>Five questions selected for low confidence and pattern variety.</p>}
            <p>{assessment.total_problems} problems · {assessment.time_limit_minutes} minutes</p>
            {assessment.status === 'completed' && <strong className="assessment-card-score">{assessment.score_percentage}% score</strong>}
          </div>
          <a className="primary-button" href="/assessments/current">
            {assessment.status === 'completed' ? 'View Results' : assessment.status === 'in_progress' ? 'Continue Assessment' : 'Start Assessment'}
          </a>
        </article>
      )}
    </section>
  )
}

function PatternAssessmentWorkspace({ assessment, setAssessment, authenticatedRequest }) {
  const [activeIndex, setActiveIndex] = useState(0)
  const [secondsLeft, setSecondsLeft] = useState(0)
  const [busy, setBusy] = useState('')
  const [result, setResult] = useState(null)
  const [submissionError, setSubmissionError] = useState('')
  const [activeTab, setActiveTab] = useState('cases')
  const [customInput, setCustomInput] = useState('')
  const [draftSaveError, setDraftSaveError] = useState('')
  const [draftSaved, setDraftSaved] = useState(false)
  const finishing = useRef(false)
  const draftSaveTimer = useRef(null)
  const pendingDraft = useRef(null)

  const entry = assessment?.problems?.[activeIndex]
  const activeProblemId = entry?.problem.id
  const persistDraft = useCallback(async (draft, updateUi = true) => {
    try {
      await authenticatedRequest(`/api/assessments/${draft.assessmentId}/draft/`, {
        method: 'POST',
        body: JSON.stringify({ problem_id: draft.problemId, code: draft.code }),
      })
      if (pendingDraft.current && pendingDraft.current !== draft) return
      if (updateUi) {
        setDraftSaveError('')
        setDraftSaved(true)
      }
    } catch (error) {
      if (updateUi) {
        setDraftSaved(false)
        setDraftSaveError(error.message)
      } else {
        toast.error(`Could not save assessment draft: ${error.message}`)
      }
    }
  }, [authenticatedRequest])

  const saveCode = (code) => {
    if (!entry) return
    setDraftSaved(false)
    setDraftSaveError('')
    setAssessment((current) => ({
      ...current,
      problems: current.problems.map((item) => item.id === entry.id ? { ...item, draft_code: code } : item),
    }))
    const draft = { assessmentId: assessment.id, problemId: entry.problem.id, code }
    pendingDraft.current = draft
    window.clearTimeout(draftSaveTimer.current)
    draftSaveTimer.current = window.setTimeout(() => {
      pendingDraft.current = null
      persistDraft(draft)
    }, 500)
  }

  useEffect(() => {
    return () => {
      window.clearTimeout(draftSaveTimer.current)
      if (pendingDraft.current) {
        const draft = pendingDraft.current
        pendingDraft.current = null
        persistDraft(draft, false)
      }
    }
  }, [persistDraft])

  const start = async () => {
    const started = await authenticatedRequest(`/api/assessments/${assessment.id}/start/`, { method: 'POST' })
    setAssessment(started)
  }

  const finish = useCallback(async () => {
    if (finishing.current) return
    finishing.current = true
    setBusy('finish')
    setSubmissionError('')
    try {
      const completed = await authenticatedRequest(`/api/assessments/${assessment.id}/complete/`, { method: 'POST' })
      setAssessment(completed)
    } catch (error) {
      setSubmissionError(error.message)
      toast.error(error.message)
    } finally {
      finishing.current = false
      setBusy('')
    }
  }, [assessment.id, authenticatedRequest, setAssessment])

  useEffect(() => {
    if (assessment.status !== 'in_progress') return undefined
    if (assessment.deadline) {
      const update = () => {
        const remaining = Math.max(0, Math.ceil((new Date(assessment.deadline).getTime() - Date.now()) / 1000))
        setSecondsLeft(remaining)
        if (remaining === 0) finish()
      }
      update()
      const timer = window.setInterval(update, 1000)
      return () => window.clearInterval(timer)
    }
    return undefined
  }, [assessment.status, assessment.deadline, finish])

  useEffect(() => {
    if (!activeProblemId || assessment.status !== 'in_progress') return undefined
    let elapsed = 0
    let sent = 0
    const problemId = activeProblemId
    authenticatedRequest(`/api/assessments/${assessment.id}/visit/`, {
      method: 'POST',
      body: JSON.stringify({ problem_id: problemId, seconds: 0 }),
    }).catch(() => {})
    const timer = window.setInterval(() => {
      elapsed += 1
      if (elapsed - sent >= 10) {
        const seconds = elapsed - sent
        sent = elapsed
        authenticatedRequest(`/api/assessments/${assessment.id}/visit/`, {
          method: 'POST',
          body: JSON.stringify({ problem_id: problemId, seconds }),
        }).catch(() => {})
      }
    }, 1000)
    return () => {
      window.clearInterval(timer)
      const remaining = elapsed - sent
      if (remaining > 0) {
        authenticatedRequest(`/api/assessments/${assessment.id}/visit/`, {
          method: 'POST',
          body: JSON.stringify({ problem_id: problemId, seconds: remaining }),
        }).catch(() => {})
      }
    }
  }, [activeIndex, activeProblemId, assessment.id, assessment.status, authenticatedRequest])

  const run = async (endpoint, mode) => {
    setBusy(mode)
    setSubmissionError('')
    setResult(null)
    try {
      const response = await authenticatedRequest(endpoint, {
        method: 'POST',
        body: JSON.stringify({ code: entry.draft_code }),
      })
      setResult(response)
      setActiveTab('results')
    } catch (error) {
      setSubmissionError(error.message)
    } finally {
      setBusy('')
    }
  }

  const runCustom = async () => {
    if (!entry) return
    setBusy('custom')
    setSubmissionError('')
    setResult(null)
    try {
      let inputData = customInput
      if (entry.problem.execution_config?.mode !== 'stdio') {
        try {
          inputData = JSON.parse(customInput)
        } catch {
          throw new Error('Custom function input must be valid JSON.')
        }
      }
      const response = await authenticatedRequest(`/api/problems/${entry.problem.id}/custom-run/`, {
        method: 'POST',
        body: JSON.stringify({ code: entry.draft_code, input_data: inputData }),
      })
      setResult(response)
      setActiveTab('results')
    } catch (error) {
      setSubmissionError(error.message)
      setActiveTab('results')
    } finally {
      setBusy('')
    }
  }

  const submit = async () => {
    setBusy('submit')
    setSubmissionError('')
    try {
      const response = await authenticatedRequest(`/api/assessments/${assessment.id}/submit-question/`, {
        method: 'POST',
        body: JSON.stringify({ problem_id: entry.problem.id, code: entry.draft_code }),
      })
      setResult(response)
      setAssessment((current) => ({
        ...current,
        problems: current.problems.map((item) => item.id === response.entry.id ? response.entry : item),
      }))
      toast.success(response.all_passed ? 'Accepted' : 'Not all test cases passed')
    } catch (error) {
      setSubmissionError(error.message)
    } finally {
      setBusy('')
    }
  }

  const answerManually = async (status) => {
    if (!entry || busy) return
    setBusy('answer')
    setSubmissionError('')
    try {
      await authenticatedRequest(`/api/assessments/${assessment.id}/draft/`, {
        method: 'POST',
        body: JSON.stringify({ problem_id: entry.problem.id, code: entry.draft_code }),
      })
      const updated = await authenticatedRequest(`/api/assessments/${assessment.id}/submit-answer/`, {
        method: 'POST',
        body: JSON.stringify({ problem_id: entry.problem.id, status }),
      })
      setAssessment((current) => ({
        ...current,
        problems: current.problems.map((item) => item.id === updated.id ? updated : item),
      }))
      toast.success('Answer submitted. This question is not auto-graded.')
    } catch (error) {
      setSubmissionError(error.message)
      toast.error(error.message)
    } finally {
      setBusy('')
    }
  }

  if (assessment.status === 'scheduled') {
    return (
      <section className="assessment-start-panel">
        <p className="eyebrow">PATTERN ASSESSMENT</p>
        <h1>Ready to test your DSA patterns?</h1>
        <p>{assessment.total_problems} questions · {assessment.time_limit_minutes ? `${assessment.time_limit_minutes} minutes` : 'No time limit'}</p>
        <button className="primary-button" onClick={start} type="button">Start assessment</button>
      </section>
    )
  }

  if (assessment.status === 'completed') return <AssessmentResults assessment={assessment} />
  if (!entry) return <div className="empty-state">No questions are available.</div>

  return (
    <section className="pattern-assessment-workspace">
      <header className="assessment-test-heading">
        <div><p className="eyebrow">QUESTION {activeIndex + 1} OF {assessment.total_problems}</p></div>
        {assessment.deadline && <strong className={secondsLeft <= 300 ? 'time-warning' : ''}>{formatTime(secondsLeft)}</strong>}
      </header>
      <nav className="assessment-problem-nav" aria-label="Assessment question navigation">
        {assessment.problems.map((item, index) => <button className={`${index === activeIndex ? 'active' : ''} ${item.status}`} key={item.id} onClick={() => setActiveIndex(index)} type="button">{index + 1}</button>)}
      </nav>
      {entry.problem.assessment_code_ready ? (
        <div className="pattern-assessment-columns">
          <article className="assessment-question">
            <div className="assessment-problem-meta">
              <span className={`assessment-difficulty-badge ${entry.problem.difficulty?.toLowerCase() || 'unspecified'}`}>{entry.problem.difficulty || 'Difficulty not set'}</span>
              <span>LeetCode #{entry.problem.leetcode_id}</span>
              <a href={entry.problem.link} rel="noreferrer" target="_blank">Open on LeetCode ↗</a>
            </div>
            <h2>{entry.problem.title}</h2>
            <p className="assessment-problem-description">{readableProblemDescription(entry.problem.description)}</p>
            {entry.problem.patterns?.length > 0 && <p className="assessment-problem-patterns">{entry.problem.patterns.map((pattern) => pattern.p_name).join(' · ')}</p>}
          </article>
          <section className="code-editor-panel assessment-code-editor-panel" aria-label="Python code editor">
            <div className="code-editor-toolbar"><span className="code-language">Python 3</span><div className="code-editor-actions">
              <button className="code-run-button" disabled={Boolean(busy)} onClick={() => run(`/api/problems/${entry.problem.id}/run/`, 'run')} type="button">Run samples</button>
              <button className="code-submit-button" disabled={Boolean(busy)} onClick={submit} type="button">{busy === 'submit' ? 'Submitting...' : 'Submit solution'}</button>
            </div></div>
            <div className="code-monaco-container"><AssessmentCodeEditor entry={entry} key={entry.id} onChange={saveCode} /></div>
            <div className="assessment-editor-save-status" aria-live="polite">
              {draftSaveError ? <span role="alert">Draft save failed: {draftSaveError}</span> : draftSaved ? <span>Draft saved</span> : <span>Changes save automatically</span>}
            </div>
            <section className="code-bottom-panel">
              <div className="code-tabs" role="tablist" aria-label="Assessment execution panels">
                <button aria-selected={activeTab === 'cases'} onClick={() => setActiveTab('cases')} role="tab" type="button">Test cases</button>
                <button aria-selected={activeTab === 'custom'} onClick={() => setActiveTab('custom')} role="tab" type="button">Custom input</button>
                <button aria-selected={activeTab === 'results'} onClick={() => setActiveTab('results')} role="tab" type="button">Results</button>
              </div>
              <div className="code-tab-content">
                {activeTab === 'cases' && <p>Visible sample cases are evaluated when you run samples. Submission evaluates all configured cases.</p>}
                {activeTab === 'custom' && (
                  <div className="code-custom-input">
                    <textarea aria-label="Custom input" onChange={(event) => setCustomInput(event.target.value)} placeholder={entry.problem.execution_config?.mode === 'stdio' ? 'Enter standard input' : 'Enter JSON arguments'} value={customInput} />
                    <button className="code-run-button" disabled={Boolean(busy)} onClick={runCustom} type="button">{busy === 'custom' ? 'Running...' : 'Run custom input'}</button>
                  </div>
                )}
                {activeTab === 'results' && (
                  <div className="code-results">
                    {submissionError && <p className="code-execution-error" role="alert">{submissionError}</p>}
                    {!submissionError && !result && <p>Run samples or submit your solution to see results.</p>}
                    {result && (
                      <>
                        <div className={`code-overall-result ${result.status || ''}`}><strong>{result.status || (result.all_passed ? 'Accepted' : 'Attempted')}</strong></div>
                        {(result.results || []).map((item) => (
                          <article className={`code-case-result ${item.status}`} key={`${item.case}-${item.name}`}>
                            <strong>{item.name}</strong>
                            {item.message && <p>{item.message}</p>}
                            {item.error && <p>{item.error.type}: {item.error.message}</p>}
                            {!item.is_hidden && item.your_output !== undefined && <pre>{typeof item.your_output === 'string' ? item.your_output : JSON.stringify(item.your_output, null, 2)}</pre>}
                          </article>
                        ))}
                      </>
                    )}
                  </div>
                )}
              </div>
            </section>
          </section>
        </div>
      ) : (
        <div className="pattern-assessment-columns">
          <article className="assessment-question">
            <div className="assessment-problem-meta">
              <span className={`assessment-difficulty-badge ${entry.problem.difficulty?.toLowerCase() || 'unspecified'}`}>{entry.problem.difficulty || 'Difficulty not set'}</span>
              <span>LeetCode #{entry.problem.leetcode_id}</span>
              <a href={entry.problem.link} rel="noreferrer" target="_blank">Open on LeetCode ↗</a>
            </div>
            <h2>{entry.problem.title}</h2>
            {entry.problem.description
              ? <p className="assessment-problem-description">{readableProblemDescription(entry.problem.description)}</p>
              : <p className="assessment-problem-description">Problem statement is not available here. Open the LeetCode link to read it.</p>}
            {entry.problem.patterns?.length > 0 && <p className="assessment-problem-patterns">{entry.problem.patterns.map((pattern) => pattern.p_name).join(' · ')}</p>}
          </article>
          <section className="code-editor-panel assessment-code-editor-panel" aria-label="Code editor">
            <div className="code-editor-toolbar">
              <span className="code-language">Python 3</span>
              <span className="assessment-manual-note">Manual result check</span>
            </div>
            <div className="code-monaco-container">
              <AssessmentCodeEditor entry={entry} key={entry.id} onChange={saveCode} />
            </div>
            <div className="assessment-editor-save-status" aria-live="polite">
              {draftSaveError ? <span role="alert">Draft save failed: {draftSaveError}</span> : draftSaved ? <span>Draft saved</span> : <span>Changes save automatically</span>}
            </div>
            {submissionError && <p className="code-execution-error" role="alert">{submissionError}</p>}
            <button
              className="code-submit-button assessment-manual-submit"
              disabled={Boolean(busy)}
              onClick={() => answerManually('attempted')}
              type="button"
            >
              {busy === 'answer' ? 'Submitting...' : 'Submit'}
            </button>
          </section>
        </div>
      )}
      <div className="assessment-test-footer">
        <button className="secondary-button" disabled={activeIndex === 0} onClick={() => setActiveIndex(activeIndex - 1)} type="button">Previous</button>
        <button className="secondary-button" disabled={activeIndex === assessment.problems.length - 1} onClick={() => setActiveIndex(activeIndex + 1)} type="button">Next</button>
        <button className="primary-button" disabled={Boolean(busy)} onClick={finish} type="button">{busy === 'finish' ? 'Submitting...' : 'Submit assessment'}</button>
      </div>
    </section>
  )
}

export function AssessmentView() {
  const { authenticatedRequest } = useAuth()
  const { id } = useParams()
  const location = useLocation()
  const [assessment, setAssessment] = useState(null)
  const [activeIndex, setActiveIndex] = useState(() => (
    Number.isInteger(location.state?.activeIndex) && location.state.activeIndex >= 0
      ? location.state.activeIndex
      : 0
  ))
  const [secondsLeft, setSecondsLeft] = useState(0)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [retryCount, setRetryCount] = useState(0)
  const finishing = useRef(false)

  const finish = useCallback(async () => {
    if (!assessment || assessment.status !== 'in_progress' || finishing.current) return
    finishing.current = true
    setSubmitting(true)
    try {
      const result = await authenticatedRequest(`/api/assessments/${assessment.id}/complete/`, { method: 'POST' })
      setAssessment(result)
    } catch (requestError) {
      finishing.current = false
      setError(requestError.message)
      toast.error(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }, [assessment, authenticatedRequest])

  useEffect(() => {
    let active = true
    authenticatedRequest(id ? `/api/assessments/${id}/` : '/api/assessments/current/')
      .then((data) => { if (active) setAssessment(data) })
      .catch((requestError) => { if (active) setError(requestError.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [authenticatedRequest, retryCount, id])

  const retryAssessment = () => {
    setAssessment(null)
    setActiveIndex(0)
    setError('')
    setLoading(true)
    setRetryCount((count) => count + 1)
  }

  useEffect(() => {
    if (!assessment?.started_at || assessment.status !== 'in_progress') return undefined
    const updateTimer = () => {
      const deadline = new Date(assessment.started_at).getTime() + assessment.time_limit_minutes * 60_000
      const remaining = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
      setSecondsLeft(remaining)
      if (remaining === 0) finish()
    }
    updateTimer()
    const timer = window.setInterval(updateTimer, 1000)
    return () => window.clearInterval(timer)
  }, [assessment?.id, assessment?.started_at, assessment?.status, assessment?.time_limit_minutes, finish])

  const start = async () => {
    if (!assessment) return
    setSubmitting(true)
    setError('')
    try {
      const started = await authenticatedRequest(`/api/assessments/${assessment.id}/start/`, { method: 'POST' })
      setAssessment(started)
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  const answer = async (status) => {
    const entry = assessment?.problems[activeIndex]
    if (!entry || submitting) return
    setSubmitting(true)
    try {
      const updated = await authenticatedRequest(`/api/assessments/${assessment.id}/submit-answer/`, {
        method: 'POST',
        body: JSON.stringify({ problem_id: entry.problem.id, status }),
      })
      setAssessment((current) => ({
        ...current,
        problems: current.problems.map((item) => item.id === updated.id ? updated : item),
      }))
      if (activeIndex < assessment.problems.length - 1) setActiveIndex(activeIndex + 1)
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  const activeEntry = assessment?.problems[activeIndex]

  return (
    <main className="assessment-page">
      <div className={`assessment-page-content ${assessment?.selected_patterns?.length ? 'assessment-contest-content' : ''}`}>
        {assessment?.selected_patterns?.length > 0 && (
          <PatternAssessmentWorkspace assessment={assessment} authenticatedRequest={authenticatedRequest} setAssessment={setAssessment} />
        )}
        {(!assessment?.selected_patterns?.length) && <>
        {loading && <div className="empty-state">Loading assessment...</div>}
        {error && <div className="empty-state error-state assessment-error" role="alert"><p>{error}</p><button className="secondary-button" disabled={loading} onClick={retryAssessment} type="button">{loading ? 'Retrying...' : 'Try again'}</button></div>}
        {!loading && !error && !assessment && <div className="empty-state">No assessment is available this week. <a href="/">Return to your dashboard</a>.</div>}
        {assessment?.status === 'scheduled' && (
          <section className="assessment-start-panel">
            <p className="eyebrow">
              {assessment.trigger_problem_count
                ? `${assessment.trigger_problem_count} PROBLEM MILESTONE`
                : 'YOUR WEEKLY CHECK-IN'}
            </p>
            <h1>{assessment.trigger_problem_count ? 'Your five-question recall test is ready.' : 'Ready to test your recall?'}</h1>
            <p>{assessment.total_problems} problems · {assessment.time_limit_minutes} minutes. Your timer starts when you begin.</p>
            <button className="primary-button" disabled={submitting} onClick={start} type="button">{submitting ? 'Starting...' : 'Start Assessment'}</button>
          </section>
        )}
        {assessment?.status === 'in_progress' && (
          <section className="assessment-test">
            <div className="assessment-test-heading">
              <div>
                <p className="eyebrow">PROBLEM {activeIndex + 1} OF {assessment.total_problems}</p>
                <h1>{assessment.trigger_problem_count ? 'Milestone assessment' : 'Weekly assessment'}</h1>
              </div>
              <strong className={`assessment-countdown ${secondsLeft < 60 ? 'time-warning' : ''}`} aria-live="polite">{formatTime(secondsLeft)}</strong>
            </div>
            <nav className="assessment-problem-nav" aria-label="Assessment problem navigation">
              {assessment.problems.map((entry, index) => (
                <button className={`${index === activeIndex ? 'active' : ''} ${entry.status !== 'unanswered' ? 'answered' : ''}`} key={entry.id} onClick={() => setActiveIndex(index)} type="button" aria-label={`Problem ${index + 1}, ${entry.status}`}>
                  {index + 1}
                </button>
              ))}
            </nav>
            {activeEntry && (
              <article className="assessment-question">
                <div className="assessment-card-header"><span className={`difficulty-dot ${difficultyStyles[activeEntry.problem.difficulty]}`} /><span className="difficulty-label">{activeEntry.problem.difficulty}</span><span className="question-number">{activeEntry.problem.pattern?.p_name || 'Uncategorized'}</span></div>
                <h2>{activeEntry.problem.title}</h2>
                <p>Open the problem in your editor, then return here to record your result.</p>
                <AssessmentEditorLink assessmentId={assessment.id} activeIndex={activeIndex} problem={activeEntry.problem} />
                <div className="assessment-answer-actions">
                  <button className={`assessment-answer solved ${activeEntry.status === 'solved' ? 'selected' : ''}`} disabled={submitting} onClick={() => answer('solved')} type="button"><span aria-hidden="true">✓</span><span>Solved</span></button>
                  <button className={`assessment-answer missed ${activeEntry.status === 'missed' ? 'selected' : ''}`} disabled={submitting} onClick={() => answer('missed')} type="button"><span aria-hidden="true">✗</span><span>Missed</span></button>
                </div>
              </article>
            )}
            <div className="assessment-test-footer">
              <button className="secondary-button" disabled={activeIndex === 0} onClick={() => setActiveIndex(activeIndex - 1)} type="button">Previous</button>
              <button className="secondary-button" disabled={activeIndex >= assessment.total_problems - 1} onClick={() => setActiveIndex(activeIndex + 1)} type="button">Next</button>
              <button className="primary-button" disabled={submitting} onClick={finish} type="button">{submitting ? 'Submitting...' : 'Complete Assessment'}</button>
            </div>
          </section>
        )}
        {assessment?.status === 'completed' && <AssessmentResults assessment={assessment} />}
        </>}
      </div>
    </main>
  )
}

export function AssessmentHistory() {
  const { authenticatedRequest } = useAuth()
  const [assessments, setAssessments] = useState([])
  const [selected, setSelected] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [retryCount, setRetryCount] = useState(0)

  useEffect(() => {
    let active = true
    authenticatedRequest('/api/assessments/history/')
      .then((data) => { if (active) setAssessments(data) })
      .catch((requestError) => { if (active) setError(requestError.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [authenticatedRequest, retryCount])

  const retryHistory = () => {
    setAssessments([])
    setError('')
    setLoading(true)
    setRetryCount((count) => count + 1)
  }

  return (
    <main className="assessment-page">
      <div className="assessment-page-content">
        <div className="section-heading"><div><p className="eyebrow">YOUR PROGRESS</p><h1>Assessment history</h1></div><a className="back-link" href="/">← Dashboard</a></div>
        {loading && <div className="empty-state">Loading assessment history...</div>}
        {error && <div className="empty-state error-state assessment-error" role="alert"><p>{error}</p><button className="secondary-button" disabled={loading} onClick={retryHistory} type="button">{loading ? 'Retrying...' : 'Try again'}</button></div>}
        {!loading && !error && assessments.length === 0 && <div className="empty-state">Your completed assessments will appear here.</div>}
        <div className="assessment-history-list">
          {assessments.map((assessment) => (
            <button className={`assessment-history-item ${selected?.id === assessment.id ? 'selected' : ''}`} key={assessment.id} onClick={() => setSelected(assessment)} type="button">
              <span>
                {assessment.trigger_problem_count
                  ? `${assessment.trigger_problem_count} tracked problems`
                  : new Date(assessment.created_at).toLocaleDateString()}
              </span>
              <strong>{assessment.status === 'completed' ? `${assessment.score_percentage}%` : assessment.status.replace('_', ' ')}</strong>
              <small>{assessment.total_problems} problems</small>
            </button>
          ))}
        </div>
        {selected?.status === 'completed' && <AssessmentResults assessment={selected} />}
      </div>
    </main>
  )
}
