import { useCallback, useEffect, useMemo, useState } from 'react'
import toast from 'react-hot-toast'
import { useAuth } from './context/useAuth.js'

const difficultyStyles = { Easy: 'easy', Medium: 'medium', Hard: 'hard' }

function SheetProgress({ tracked, total }) {
  const percent = total ? Math.round((tracked / total) * 100) : 0
  return (
    <div className="sheet-progress">
      <div className="sheet-progress-label"><span>{tracked}/{total} tracked</span><span>{percent}%</span></div>
      <div className="progress-track"><span style={{ width: `${percent}%` }} /></div>
    </div>
  )
}

function isValidImportedProblemUrl(value, leetcodeId) {
  try {
    const parsedUrl = new URL(value || '')
    const leetcodeHost = ['leetcode.com', 'www.leetcode.com', 'leetcode.cn', 'www.leetcode.cn'].includes(parsedUrl.hostname)
    const problemPath = /^\/problems\/[a-z0-9-]+(?:\/description)?\/?$/i.test(parsedUrl.pathname)
    const searchId = parsedUrl.searchParams.getAll('search')
    const searchPath = parsedUrl.pathname.replace(/\/+$/, '') === '/problemset'
      && searchId.length === 1
      && /^\d+$/.test(searchId[0])
      && Number(searchId[0]) === Number(leetcodeId)
    return ['http:', 'https:'].includes(parsedUrl.protocol) && leetcodeHost && (problemPath || searchPath)
  } catch {
    return false
  }
}

function getImportRowIssues(row) {
  const issues = []
  if (!row.title?.trim() || row.title.length > 255) issues.push('Enter a problem title under 256 characters.')
  if (!/^\d+$/.test(String(row.leetcode_id || '')) || Number(row.leetcode_id) < 1) issues.push('Enter a positive whole-number LeetCode ID.')
  if (!isValidImportedProblemUrl(row.url, row.leetcode_id)) issues.push('Enter a LeetCode problem URL that matches this ID.')
  if (row.difficulty && !['Easy', 'Medium', 'Hard'].includes(row.difficulty)) issues.push('Choose Easy, Medium, or Hard difficulty.')
  if (row.status === 'duplicate') issues.push('This problem duplicates another selected row.')
  if (row.status === 'possible_match' && !(row.matched_problem_id && row.confirmed_match)) {
    issues.push('Choose and confirm the suggested catalog match.')
  }
  return issues
}

function isImportRowReady(row) {
  return getImportRowIssues(row).length === 0
}

export function SheetExplorer() {
  const { authenticatedRequest } = useAuth()
  const [sheets, setSheets] = useState([])
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [visibility, setVisibility] = useState('private')
  const [busy, setBusy] = useState(false)
  const [importRows, setImportRows] = useState(null)
  const [importTitle, setImportTitle] = useState('')
  const [importDescription, setImportDescription] = useState('')
  const [importVisibility, setImportVisibility] = useState('private')
  const [importError, setImportError] = useState('')

  useEffect(() => {
    let active = true
    authenticatedRequest('/api/sheets/')
      .then((data) => {
        if (!active) return
        setSheets(Array.isArray(data) ? data : [])
        setError(Array.isArray(data) ? '' : 'The sheet list response was invalid.')
      })
      .catch((requestError) => { if (active) setError(requestError.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [authenticatedRequest])

  const visibleSheets = useMemo(() => sheets.filter((sheet) => {
    const matchesFilter = filter === 'all'
      || (filter === 'featured' && sheet.is_featured)
      || (filter === 'mine' && sheet.is_owner)
      || (filter === 'curated' && sheet.source_type === 'curated')
      || (filter === 'public' && sheet.visibility === 'public')
    return matchesFilter && `${sheet.title} ${sheet.description}`.toLowerCase().includes(search.toLowerCase())
  }), [filter, search, sheets])

  const createSheet = async (event) => {
    event.preventDefault()
    setBusy(true)
    try {
      const sheet = await authenticatedRequest('/api/sheets/create/', {
        method: 'POST',
        body: JSON.stringify({ title, description, visibility }),
      })
      window.location.href = `/sheets/${sheet.slug}`
    } catch (requestError) {
      toast.error(requestError.message)
      setBusy(false)
    }
  }

  const previewImport = async (event) => {
    const file = event.target.files?.[0]
    if (!file) return
    setBusy(true)
    setImportError('')
    setImportRows(null)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const result = await authenticatedRequest('/api/sheets/import/preview/', { method: 'POST', body: formData })
      setImportRows(result.rows.map((row) => ({ ...row, matched_problem_id: row.existing_problem?.id || null })))
      setImportTitle(result.title)
      setImportDescription(result.description)
    } catch (requestError) {
      setImportError(requestError.message)
    } finally {
      setBusy(false)
      event.target.value = ''
    }
  }

  const updateImportRow = (index, updates) => {
    setImportRows((current) => current.map((row, rowIndex) => {
      if (rowIndex !== index) return row
      const updated = { ...row, ...updates }
      if (updated.selected && !isImportRowReady(updated)) updated.selected = false
      return updated
    }))
  }

  const selectReadyImportRows = () => {
    setImportRows((current) => current.map((row) => ({ ...row, selected: isImportRowReady(row) })))
  }

  const deselectImportRows = () => {
    setImportRows((current) => current.map((row) => ({ ...row, selected: false })))
  }

  const confirmImport = async () => {
    setBusy(true)
    try {
      const result = await authenticatedRequest('/api/sheets/import/confirm/', {
        method: 'POST',
        body: JSON.stringify({
          title: importTitle,
          description: importDescription,
          visibility: importVisibility,
          rows: importRows,
        }),
      })
      const sourceRows = result.summary.source_rows_imported || result.summary.imported_rows
      toast.success(`Imported ${result.summary.imported_rows} unique problems from ${sourceRows} rows.`)
      window.location.href = `/sheets/${result.sheet.slug}`
    } catch (requestError) {
      setImportError(requestError.message)
      setBusy(false)
    }
  }

  return (
    <main className="sheets-page">
      <div className="sheets-content">
        <section className="sheets-intro">
          <p className="eyebrow">YOUR DSA LIBRARY</p>
          <h1>Choose a path.<br />Build your own.</h1>
          <p>Explore curated practice or create a private sheet from your own problem list and imports.</p>
        </section>
        <div className="section-heading sheets-section-heading">
          <div><p className="eyebrow">THE LIBRARY</p><h2>Explore DSA sheets</h2></div>
          <div className="sheet-library-actions">
            <button className="secondary-button" onClick={() => { setShowCreate((current) => !current); setImportRows(null) }} type="button">Create sheet</button>
            <label className="secondary-button sheet-upload-button">Import CSV / JSON / PDF / DOCX<input accept=".csv,.json,.pdf,.docx" disabled={busy} onChange={previewImport} type="file" /></label>
          </div>
        </div>
        {showCreate && (
          <form className="sheet-create-form" onSubmit={createSheet}>
            <label>Sheet title<input maxLength={255} onChange={(event) => setTitle(event.target.value)} required value={title} /></label>
            <label>Description<textarea onChange={(event) => setDescription(event.target.value)} rows={3} value={description} /></label>
            <label>Visibility<select onChange={(event) => setVisibility(event.target.value)} value={visibility}><option value="private">Private</option><option value="public">Public</option></select></label>
            <button className="primary-button" disabled={busy} type="submit">{busy ? 'Creating...' : 'Create sheet'}</button>
          </form>
        )}
        {importError && <p className="empty-state error-state" role="alert">{importError}</p>}
        {importRows && (
          <section className="sheet-import-panel">
            <div className="section-heading"><div><p className="eyebrow">IMPORT PREVIEW</p><h2>Review extracted problems</h2></div><button className="secondary-button" onClick={() => setImportRows(null)} type="button">Cancel</button></div>
            <div className="sheet-create-form">
              <label>Sheet title<input maxLength={255} onChange={(event) => setImportTitle(event.target.value)} value={importTitle} /></label>
              <label>Description<textarea onChange={(event) => setImportDescription(event.target.value)} rows={2} value={importDescription} /></label>
              <label>Visibility<select onChange={(event) => setImportVisibility(event.target.value)} value={importVisibility}><option value="private">Private</option><option value="public">Public</option></select></label>
            </div>
            <p>{importRows.filter((row) => row.selected).length} selected · {importRows.length} extracted. Check possible matches before importing.</p>
            <div className="sheet-import-selection-actions">
              <button className="secondary-button" onClick={selectReadyImportRows} type="button">Select all ready rows</button>
              <button className="secondary-button" onClick={deselectImportRows} type="button">Deselect all</button>
            </div>
            <div className="sheet-import-rows">
              {importRows.map((row, index) => (
                <article className="sheet-import-row" key={`${row.row_number}-${index}`}>
                  <label><input checked={row.selected} disabled={!isImportRowReady(row)} onChange={(event) => updateImportRow(index, { selected: event.target.checked })} type="checkbox" /> Row {row.row_number} · {isImportRowReady(row) && ['invalid', 'missing_metadata'].includes(row.status) ? 'ready to import' : row.status.replaceAll('_', ' ')}</label>
                  {getImportRowIssues(row).length > 0 && <p className="sheet-import-row-issues">{getImportRowIssues(row).join(' ')}</p>}
                  <div className="sheet-import-fields">
                    <label>Title<input onChange={(event) => updateImportRow(index, { title: event.target.value })} value={row.title} /></label>
                    <label>LeetCode ID<input inputMode="numeric" onChange={(event) => updateImportRow(index, { leetcode_id: event.target.value })} value={row.leetcode_id} /></label>
                    <label>URL<input onChange={(event) => updateImportRow(index, { url: event.target.value })} value={row.url} /></label>
                    <label>Difficulty<select onChange={(event) => updateImportRow(index, { difficulty: event.target.value })} value={row.difficulty}><option value="">Select</option><option>Easy</option><option>Medium</option><option>Hard</option></select></label>
                    <label>Patterns<input onChange={(event) => updateImportRow(index, { patterns: event.target.value.split(',').map((name) => name.trim()).filter(Boolean) })} value={(row.patterns || []).join(', ')} /></label>
                    <label className="sheet-import-description">Problem description<textarea onChange={(event) => updateImportRow(index, { description: event.target.value })} rows={5} value={row.description || ''} /></label>
                  </div>
                  {(row.existing_problem || row.suggestions?.length > 0) && (
                    <div className="sheet-import-match">
                      <label>Match<select onChange={(event) => {
                        const selectedMatchId = event.target.value ? Number(event.target.value) : null
                        const candidate = [row.existing_problem, ...(row.suggestions || [])].find((item) => item?.id === selectedMatchId)
                        const existingId = String(row.leetcode_id || '').trim()
                        const existingUrlIsValid = /^https?:\/\/(?:www\.)?leetcode\.com\/problems\/[a-z0-9-]+\/?(?:[?#].*)?$/i.test(row.url || '')
                        updateImportRow(index, {
                          matched_problem_id: selectedMatchId,
                          confirmed_match: false,
                          leetcode_id: candidate?.leetcode_id || (/^\d+$/.test(existingId) && Number(existingId) > 0 ? existingId : ''),
                          url: candidate?.url || (existingUrlIsValid ? row.url : ''),
                          difficulty: candidate?.difficulty || (['Easy', 'Medium', 'Hard'].includes(row.difficulty) ? row.difficulty : ''),
                        })
                      }} value={row.matched_problem_id || ''}>
                        <option value="">Choose existing problem</option>
                        {row.existing_problem && <option value={row.existing_problem.id}>{row.existing_problem.title} (#{row.existing_problem.leetcode_id})</option>}
                        {(row.suggestions || []).map((candidate) => <option key={candidate.id} value={candidate.id}>{candidate.title} (#{candidate.leetcode_id})</option>)}
                      </select></label>
                      <label><input checked={Boolean(row.confirmed_match)} onChange={(event) => updateImportRow(index, { confirmed_match: event.target.checked })} type="checkbox" /> Confirm using this existing problem</label>
                    </div>
                  )}
                </article>
              ))}
            </div>
            {importError && <p className="empty-state error-state" role="alert">{importError}</p>}
            <button className="primary-button" disabled={busy || !importRows.some((row) => row.selected)} onClick={confirmImport} type="button">{busy ? 'Importing...' : 'Create sheet from selected problems'}</button>
          </section>
        )}
        <div className="sheet-library-tools">
          <label className="search-field"><span aria-hidden="true">⌕</span><input aria-label="Search sheets" onChange={(event) => setSearch(event.target.value)} placeholder="Search sheets" value={search} /></label>
          <div className="sheet-filter" aria-label="Filter sheets">
            {[['all', 'All sheets'], ['featured', 'Featured'], ['mine', 'My sheets'], ['curated', 'Curated'], ['public', 'Public']].map(([value, label]) => (
              <button className={filter === value ? 'active' : ''} key={value} onClick={() => setFilter(value)} type="button">{label}</button>
            ))}
          </div>
        </div>
        {loading && <div className="empty-state">Loading curated sheets...</div>}
        {error && <div className="empty-state error-state">{error}</div>}
        {!loading && !error && visibleSheets.length === 0 && (
          <div className="empty-state">
            <strong>No sheets found.</strong>
            <p>Try another filter or create a new sheet to get started.</p>
          </div>
        )}
        {!loading && !error && visibleSheets.length > 0 && (
          <div className="sheet-card-grid">
            {visibleSheets.map((sheet) => (
              <article className="sheet-card" key={sheet.id}>
                {sheet.cover_image_url
                  ? <img alt="" className="sheet-cover" src={sheet.cover_image_url} />
                  : <div className="sheet-cover sheet-cover-placeholder" aria-hidden="true"><span>{sheet.title.slice(0, 1)}</span></div>}
                <div className="sheet-card-body">
                  <div className="sheet-card-title"><div><p className="eyebrow">{sheet.is_owner ? 'MY SHEET' : sheet.author || 'CURATED SHEET'}</p><h3>{sheet.title}</h3></div>{sheet.is_featured && <span className="featured-badge">FEATURED</span>}</div>
                  <p className="sheet-card-description">{sheet.description}</p>
                  <SheetProgress tracked={sheet.tracked_count} total={sheet.total_problems} />
                  <div className="sheet-card-footer"><span>{sheet.total_problems} problems</span><a className="primary-button" href={`/sheets/${sheet.slug}`}>Explore <span>↗</span></a></div>
                </div>
              </article>
            ))}
          </div>
        )}
      </div>
    </main>
  )
}

export function SheetDetail({ slug }) {
  const { authenticatedRequest } = useAuth()
  const [sheet, setSheet] = useState(null)
  const [selected, setSelected] = useState(new Set())
  const [editing, setEditing] = useState(false)
  const [editTitle, setEditTitle] = useState('')
  const [editDescription, setEditDescription] = useState('')
  const [editVisibility, setEditVisibility] = useState('private')
  const [problemSearch, setProblemSearch] = useState('')
  const [problemResults, setProblemResults] = useState([])
  const [selectedAdditions, setSelectedAdditions] = useState(new Set())
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const loadSheet = useCallback(async () => {
    const data = await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/`)
    setSheet(data)
  }, [authenticatedRequest, slug])

  useEffect(() => {
    let active = true
    authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/`)
      .then((data) => {
        if (active) setSheet(data)
      })
      .catch((requestError) => {
        if (active) setError(requestError.message)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [authenticatedRequest, slug])

  const toggleSelected = (problemId) => {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(problemId)) next.delete(problemId)
      else next.add(problemId)
      return next
    })
  }

  const trackProblems = async (path, payload) => {
    setSubmitting(true)
    try {
      const result = await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/${path}/`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      toast.success(`Added ${result.added_count} ${result.added_count === 1 ? 'problem' : 'problems'} to your revision queue`)
      setSelected(new Set())
      await loadSheet()
    } catch (requestError) {
      toast.error(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  useEffect(() => {
    if (!sheet?.is_owner || problemSearch.trim().length < 2) {
      return undefined
    }
    let active = true
    const timeout = window.setTimeout(() => {
      authenticatedRequest(`/api/problems/?search=${encodeURIComponent(problemSearch.trim())}&page=1&page_size=30`)
        .then((data) => { if (active) setProblemResults(data.results || []) })
        .catch((requestError) => { if (active) toast.error(requestError.message) })
    }, 250)
    return () => {
      active = false
      window.clearTimeout(timeout)
    }
  }, [authenticatedRequest, problemSearch, sheet?.is_owner])

  const allProblems = sheet?.categories?.flatMap((category) => category.problems).sort((a, b) => a.order - b.order) ?? []
  const trackedCount = sheet?.tracked_count ?? 0
  const totalProblems = sheet?.total_problems ?? allProblems.length

  const saveSheet = async (event) => {
    event.preventDefault()
    setSubmitting(true)
    try {
      const updated = await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/edit/`, {
        method: 'PATCH',
        body: JSON.stringify({ title: editTitle, description: editDescription, visibility: editVisibility }),
      })
      setSheet((current) => ({ ...current, ...updated }))
      setEditing(false)
      toast.success('Sheet details updated.')
    } catch (requestError) {
      toast.error(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  const deleteSheet = async () => {
    if (!window.confirm(`Delete "${sheet.title}"? This will not delete the problems from your catalog.`)) return
    setSubmitting(true)
    try {
      await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/delete/`, { method: 'DELETE' })
      window.location.href = '/sheets'
    } catch (requestError) {
      toast.error(requestError.message)
      setSubmitting(false)
    }
  }

  const duplicateSheet = async () => {
    setSubmitting(true)
    try {
      const duplicate = await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/duplicate/`, { method: 'POST', body: JSON.stringify({}) })
      window.location.href = `/sheets/${duplicate.slug}`
    } catch (requestError) {
      toast.error(requestError.message)
      setSubmitting(false)
    }
  }

  const addProblems = async () => {
    setSubmitting(true)
    try {
      const result = await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/problems/add/`, {
        method: 'POST',
        body: JSON.stringify({ problem_ids: [...selectedAdditions] }),
      })
      toast.success(`Added ${result.added_count} problems.`)
      setSelectedAdditions(new Set())
      setProblemSearch('')
      await loadSheet()
    } catch (requestError) {
      toast.error(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  const removeProblem = async (problemId) => {
    setSubmitting(true)
    try {
      await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/problems/remove/`, {
        method: 'POST',
        body: JSON.stringify({ problem_ids: [problemId] }),
      })
      await loadSheet()
    } catch (requestError) {
      toast.error(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  const moveProblem = async (problemId, offset) => {
    const ids = allProblems.map((item) => item.problem.id)
    const currentIndex = ids.indexOf(problemId)
    const nextIndex = currentIndex + offset
    if (nextIndex < 0 || nextIndex >= ids.length) return
    ;[ids[currentIndex], ids[nextIndex]] = [ids[nextIndex], ids[currentIndex]]
    setSubmitting(true)
    try {
      await authenticatedRequest(`/api/sheets/${encodeURIComponent(slug)}/problems/reorder/`, {
        method: 'PATCH',
        body: JSON.stringify({ problem_ids: ids }),
      })
      await loadSheet()
    } catch (requestError) {
      toast.error(requestError.message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="sheets-page sheet-detail-page">
      <div className="sheets-content">
        <a className="back-link" href="/sheets">← All sheets</a>
        {loading && <div className="empty-state">Loading sheet...</div>}
        {error && <div className="empty-state error-state">{error}</div>}
        {!loading && !error && sheet && (
          <>
            <section className="sheet-detail-hero">
              <div className="sheet-detail-copy">
                <p className="eyebrow">{sheet.author || 'CURATED PRACTICE'}</p>
                <h1>{sheet.title}</h1>
                <p>{sheet.description}</p>
                <SheetProgress tracked={trackedCount} total={totalProblems} />
                <div className="sheet-detail-actions">
                  <button className="primary-button" disabled={submitting || trackedCount === totalProblems} onClick={() => trackProblems('track-all', {})} type="button">
                    {submitting ? 'Adding...' : trackedCount === totalProblems ? 'All problems tracked' : 'Track All Problems'}
                  </button>
                  <span>{totalProblems} problems · {sheet.categories.length} patterns</span>
                  <a className="secondary-button" href={`/assessments?source=sheet&sheet=${encodeURIComponent(sheet.slug)}`}>Create assessment</a>
                  <button className="secondary-button" disabled={submitting} onClick={duplicateSheet} type="button">Duplicate sheet</button>
                  {sheet.is_owner && <button className="secondary-button" onClick={() => { setEditTitle(sheet.title); setEditDescription(sheet.description); setEditVisibility(sheet.visibility); setEditing((current) => !current) }} type="button">{editing ? 'Cancel editing' : 'Edit sheet'}</button>}
                  {sheet.is_owner && <button className="secondary-button" disabled={submitting} onClick={deleteSheet} type="button">Delete sheet</button>}
                </div>
              </div>
              {sheet.cover_image_url && <img className="sheet-detail-cover" alt="" src={sheet.cover_image_url} />}
            </section>
            {editing && sheet.is_owner && <form className="sheet-create-form" onSubmit={saveSheet}>
              <label>Title<input maxLength={255} onChange={(event) => setEditTitle(event.target.value)} value={editTitle} /></label>
              <label>Description<textarea onChange={(event) => setEditDescription(event.target.value)} rows={3} value={editDescription} /></label>
              <label>Visibility<select onChange={(event) => setEditVisibility(event.target.value)} value={editVisibility}><option value="private">Private</option><option value="public">Public</option></select></label>
              <button className="primary-button" disabled={submitting} type="submit">Save changes</button>
            </form>}
            {sheet.is_owner && <section className="sheet-manage-problems">
              <h2>Manage sheet problems</h2>
              <label>Search catalog<input onChange={(event) => setProblemSearch(event.target.value)} placeholder="Search at least two characters" value={problemSearch} /></label>
              <div className="sheet-add-results">
                {problemSearch.trim().length >= 2 && problemResults.map((problem) => <label key={problem.id}><input checked={selectedAdditions.has(problem.id)} onChange={() => setSelectedAdditions((current) => { const next = new Set(current); if (next.has(problem.id)) next.delete(problem.id); else next.add(problem.id); return next })} type="checkbox" /> {problem.title} · {problem.difficulty}</label>)}
              </div>
              <button className="secondary-button" disabled={submitting || selectedAdditions.size === 0} onClick={addProblems} type="button">Add selected catalog problems</button>
            </section>}
            <div className="sheet-problem-heading"><div><p className="eyebrow">BY PATTERN</p><h2>Problems in this sheet</h2></div><span className="result-count">{trackedCount}/{totalProblems} tracked</span></div>
            <div className="sheet-category-list">
              {sheet.categories.map((category) => (
                <details className="sheet-category" key={category.name} open>
                  <summary><span>{category.name}</span><span className="category-count">{category.problems.length} problems</span></summary>
                  <div className="sheet-problem-list">
                    {category.problems.map(({ problem, is_tracked_by_user: isTracked, order }) => (
                      <article className={`sheet-problem-row ${isTracked ? 'is-tracked' : ''}`} key={problem.id}>
                        <label className="sheet-problem-select">
                          <input
                            aria-label={`${isTracked ? 'Tracked' : 'Select'} ${problem.title}`}
                            checked={isTracked || selected.has(problem.id)}
                            disabled={isTracked || submitting}
                            onChange={() => toggleSelected(problem.id)}
                            type="checkbox"
                          />
                          <span className="custom-checkbox" aria-hidden="true">{isTracked ? '✓' : selected.has(problem.id) ? '✓' : ''}</span>
                        </label>
                        <div className="sheet-problem-main"><span className="sheet-problem-order">{String(problem.leetcode_id).padStart(3, '0')}</span><a href={problem.link} rel="noreferrer" target="_blank">{problem.title} <span aria-hidden="true">↗</span></a></div>
                        <span className={`difficulty-label ${difficultyStyles[problem.difficulty]}`}>{problem.difficulty}</span>
                        <span className="sheet-tracked-label">{isTracked ? 'In your queue' : 'Not tracked'}</span>
                        {sheet.is_owner && <div className="sheet-owner-row-actions"><button aria-label={`Move ${problem.title} up`} disabled={submitting || order === allProblems[0]?.order} onClick={() => moveProblem(problem.id, -1)} type="button">↑</button><button aria-label={`Move ${problem.title} down`} disabled={submitting || order === allProblems[allProblems.length - 1]?.order} onClick={() => moveProblem(problem.id, 1)} type="button">↓</button><button disabled={submitting} onClick={() => removeProblem(problem.id)} type="button">Remove</button></div>}
                      </article>
                    ))}
                  </div>
                </details>
              ))}
            </div>
          </>
        )}
      </div>
      {selected.size > 0 && (
        <div className="sheet-bulk-bar">
          <span>{selected.size} problem{selected.size === 1 ? '' : 's'} selected</span>
          <button className="primary-button" disabled={submitting} onClick={() => trackProblems('track-selected', { problem_ids: [...selected] })} type="button">
            {submitting ? 'Adding...' : 'Track Selected'}
          </button>
        </div>
      )}
    </main>
  )
}
