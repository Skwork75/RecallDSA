import { useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useAuth } from './context/useAuth.js'
import './Patterns.css'

function useRequest(path) {
  const { authenticatedRequest } = useAuth()
  const [state, setState] = useState({ data: null, loading: true, error: '' })

  useEffect(() => {
    let active = true
    authenticatedRequest(path)
      .then((data) => active && setState({ data, loading: false, error: '' }))
      .catch((error) => active && setState({ data: null, loading: false, error: error.message }))
    return () => { active = false }
  }, [authenticatedRequest, path])

  return state
}

export function PatternsPage() {
  const [search, setSearch] = useState('')
  const { data: patterns, loading, error } = useRequest(`/api/patterns/${search.trim() ? `?search=${encodeURIComponent(search.trim())}` : ''}`)
  const { data: progress } = useRequest('/api/patterns/progress/')

  const grouped = useMemo(() => {
    const groups = {}
    ;(Array.isArray(patterns) ? patterns : []).forEach((pattern) => {
      const category = pattern.category || 'Other Important Patterns'
      groups[category] ||= []
      groups[category].push(pattern)
    })
    return groups
  }, [patterns])

  return (
    <main className="route-page patterns-page">
      <section className="patterns-heading">
        <div>
          <p className="eyebrow">PATTERN LIBRARY</p>
          <h1>Master DSA Patterns</h1>
          <p>Learn problem-solving techniques and strengthen your DSA foundation.</p>
        </div>
        <label className="patterns-search">
          <span aria-hidden="true">⌕</span>
          <input aria-label="Search patterns" onChange={(event) => setSearch(event.target.value)} placeholder="Search patterns" value={search} />
        </label>
      </section>

      <section className="pattern-summary-grid" aria-label="Pattern progress summary">
        <article><span>Total patterns</span><strong>{progress?.total_patterns ?? 0}</strong></article>
        <article><span>Available questions</span><strong>{progress?.total_questions ?? 0}</strong></article>
        <article><span>Problems completed</span><strong>{progress?.problems_completed ?? 0}</strong></article>
        <article className="pattern-overall"><span>Overall progress</span><strong>{progress?.overall_progress_percentage ?? 0}%</strong><div><i style={{ width: `${progress?.overall_progress_percentage ?? 0}%` }} /></div></article>
      </section>

      {loading && <div className="pattern-loading-grid">{[1, 2, 3].map((item) => <div className="pattern-card-skeleton" key={item} />)}</div>}
      {error && <div className="empty-state error-state" role="alert">{error}</div>}
      {!loading && !error && Array.isArray(patterns) && patterns.length === 0 && <div className="empty-state">No patterns match your search.</div>}
      {!loading && !error && Object.entries(grouped).map(([category, categoryPatterns]) => (
        <section className="pattern-category" key={category}>
          <div className="pattern-category-heading"><h2>{category}</h2><span>{categoryPatterns.length} patterns</span></div>
          <div className="pattern-card-grid">
            {categoryPatterns.map((pattern) => (
              <article className="pattern-card" key={pattern.id}>
                <div className="pattern-card-top"><span>{pattern.category || 'DSA'}</span><strong>{pattern.progress_percentage ?? 0}%</strong></div>
                <h3>{pattern.name || pattern.p_name}</h3>
                <p>{pattern.description}</p>
                <div className="pattern-progress-meta"><span>{pattern.solved_questions ?? 0} solved</span><span>{pattern.total_questions ?? 0} total</span></div>
                <div className="pattern-progress-track"><i style={{ width: `${pattern.progress_percentage ?? 0}%` }} /></div>
                <div className="pattern-card-actions">
                  <Link className="secondary-button" to={`/patterns/${pattern.slug}`}>View questions</Link>
                  <Link className="primary-button" to={`/patterns/${pattern.slug}?practice=1`}>Start practice</Link>
                </div>
              </article>
            ))}
          </div>
        </section>
      ))}
    </main>
  )
}

export function PatternDetailPage() {
  const { slug } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const [difficulty, setDifficulty] = useState(searchParams.get('difficulty') || 'all')
  const [status, setStatus] = useState(searchParams.get('status') || 'all')
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const { data: pattern, loading: patternLoading, error: patternError } = useRequest(`/api/patterns/${slug}/`)
  const query = new URLSearchParams()
  if (difficulty !== 'all') query.set('difficulty', difficulty)
  if (status !== 'all') query.set('status', status)
  if (search.trim()) query.set('search', search.trim())
  const problemPath = `/api/patterns/${slug}/problems/${query.toString() ? `?${query}` : ''}`
  const { data: problemsResponse, loading: problemsLoading, error: problemsError } = useRequest(problemPath)
  const problems = Array.isArray(problemsResponse?.results) ? problemsResponse.results : []

  useEffect(() => {
    const params = {}
    if (difficulty !== 'all') params.difficulty = difficulty
    if (status !== 'all') params.status = status
    if (search.trim()) params.search = search.trim()
    setSearchParams(params, { replace: true })
  }, [difficulty, status, search, setSearchParams])

  const clearFilters = () => {
    setDifficulty('all')
    setStatus('all')
    setSearch('')
  }

  return (
    <main className="route-page patterns-detail-page">
      <Link className="back-link" to="/patterns">← All patterns</Link>
      {patternLoading && <div className="empty-state">Loading pattern...</div>}
      {patternError && <div className="empty-state error-state" role="alert">{patternError}</div>}
      {pattern && (
        <>
          <section className="pattern-detail-hero">
            <div>
              <p className="eyebrow">{pattern.category}</p>
              <h1>{pattern.name || pattern.p_name}</h1>
              <p>{pattern.description}</p>
              <div className="pattern-detail-progress"><span>{pattern.solved_questions} of {pattern.total_questions} solved</span><strong>{pattern.progress_percentage}%</strong><div><i style={{ width: `${pattern.progress_percentage}%` }} /></div></div>
            </div>
            <aside><span>KEY TECHNIQUES</span><ul>{(pattern.key_techniques || []).map((technique) => <li key={technique}>{technique}</li>)}</ul></aside>
          </section>
          <section className="pattern-explanation">
            <div><h2>What it is</h2><p>{pattern.explanation}</p></div>
            <div><h2>When to use it</h2><p>{pattern.when_to_use}</p></div>
          </section>
        </>
      )}

      <section className="pattern-problem-section">
        <div className="pattern-problem-heading"><div><p className="eyebrow">ASSOCIATED PROBLEMS</p><h2>Practice this pattern</h2></div><span>{problemsResponse?.count ?? 0} matching</span></div>
        <div className="pattern-filter-bar">
          <label className="patterns-search"><span aria-hidden="true">⌕</span><input aria-label="Search pattern problems" onChange={(event) => setSearch(event.target.value)} placeholder="Search problem title" value={search} /></label>
          <select aria-label="Filter by difficulty" onChange={(event) => setDifficulty(event.target.value)} value={difficulty}><option value="all">All difficulties</option><option>Easy</option><option>Medium</option><option>Hard</option></select>
          <select aria-label="Filter by solved status" onChange={(event) => setStatus(event.target.value)} value={status}><option value="all">All statuses</option><option value="solved">Solved</option><option value="unsolved">Unsolved</option></select>
          <button className="secondary-button" onClick={clearFilters} type="button">Clear filters</button>
        </div>
        {problemsLoading && <div className="empty-state">Loading problems...</div>}
        {problemsError && <div className="empty-state error-state" role="alert">{problemsError}</div>}
        {!problemsLoading && !problemsError && problems.length === 0 && <div className="empty-state">No problems match these filters.</div>}
        {!problemsLoading && !problemsError && problems.length > 0 && (
          <div className="problem-grid pattern-problem-grid">
            {problems.map((problem) => (
              <article className="problem-card" key={problem.id}>
                <div className="card-topline"><span className={`difficulty-label ${problem.difficulty.toLowerCase()}`}>{problem.difficulty}</span><span className="question-number">#{problem.leetcode_id}</span></div>
                <h3>{problem.title}</h3>
                <p className="pattern-label">{problem.patterns?.length ? problem.patterns.map((item) => item.p_name).join(' · ') : 'Uncategorized pattern'}</p>
                <div className="pattern-solved-status">{problem.is_solved ? 'Solved' : 'Unsolved'}{problem.link?.includes('leetcode') ? ' · LeetCode' : ''}</div>
                <div className="card-footer"><Link to={`/problems/${problem.id}`}>Open Problem <span>↗</span></Link>{problem.link && <a href={problem.link} rel="noreferrer" target="_blank">LeetCode ↗</a>}</div>
              </article>
            ))}
          </div>
        )}
      </section>
    </main>
  )
}
